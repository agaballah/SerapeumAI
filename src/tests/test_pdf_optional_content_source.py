import json
from unittest.mock import patch
from pypdf import PdfReader,PdfWriter
from pypdf.generic import (DictionaryObject,ArrayObject,NameObject,NumberObject,TextStringObject,DecodedStreamObject)
from src.engine.extractors.pdf_optional_content_source import capture_document,group_refs
from src.engine.extractors.pdf_source_text_operands import capture_page_operands
from src.application.services.pdf_optional_content_review import reconstruct,read_page
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_real_legacy_office import run_ingest
N=NameObject
def d(**kw):return DictionaryObject({N('/'+k):v for k,v in kw.items()})
def make(path,missing=False,ocmd=False):
    w=PdfWriter();pg=w.add_blank_page(180,90)
    a=w._add_object(d(Type=N('/OCG'),Name=TextStringObject('visible-source')))
    b=w._add_object(d(Type=N('/OCG'),Name=TextStringObject('hidden-source')))
    font=w._add_object(d(Type=N('/Font'),Subtype=N('/Type1'),BaseFont=N('/Helvetica')))
    c=w._add_object(d(Type=N('/OCG'),Name=TextStringObject('undeclared'))) if missing else b
    if ocmd:c=w._add_object(d(Type=N('/OCMD'),OCGs=ArrayObject([a,b]),P=N('/AnyOn')))
    res=d(Font=d(F=font),Properties=d(Child=b))
    form=DecodedStreamObject();form.set_data(b'/OC /Child BDC BT /F 10 Tf (CHILD SOURCE) Tj ET EMC')
    form.update(d(Subtype=N('/Form'),BBox=ArrayObject([NumberObject(i) for i in (0,0,10,10)]),Resources=res,OC=b))
    f=w._add_object(form)
    pg[N('/Resources')]=d(Font=d(F=font),Properties=d(Outer=a,Other=c),XObject=d(Fm=f))
    stream=DecodedStreamObject();stream.set_data(b'/OC /Outer BDC 1 1 m 20 20 l S /Fm Do EMC /OC /Other BDC /Fm Do EMC BT /F 10 Tf (OUTSIDE) Tj ET')
    pg[N('/Contents')]=w._add_object(stream)
    w._root_object[N('/OCProperties')]=d(OCGs=ArrayObject([a,b]),D=d(BaseState=N('/ON'),OFF=ArrayObject([b]),Order=ArrayObject([a,b])),Configs=ArrayObject([d(BaseState=N('/OFF'),ON=ArrayObject([a]))]))
    w.write(path)

def read(p):
    r=PdfReader(p);receipt=capture_document(r,sha256_file(p),'r')
    m,chunks,_=capture_page_operands(r.pages[0],sha256_file(p),1,'r',0,1024*1024,ocg_groups=group_refs(receipt))
    rows=[q for c in chunks for q in c["data"]["raw"]["records"]]
    return receipt,m,rows

def test_hidden_default_and_form_occurrences_source_only(tmp_path):
    p=tmp_path/'layers.pdf';make(p);receipt,m,rows=read(p)
    assert receipt["status"]=="CAPTURED"
    groups=group_refs(receipt);assert len(groups)==2
    assert receipt["default"]["/OFF"]["value"][0]["value"]==receipt["groups"][1]["object"]
    assert receipt["alternates"][0]["/BaseState"]["value"]=="/OFF"
    assert m["authored_ocg_status"]=="CAPTURED"
    marks=reconstruct(rows,m,groups)
    assert len([r for r in marks if r["kind"]=="authored_ocg_mark"])==4
    assert len([r for r in marks if r["kind"]=="authored_ocg_xobject"])==2
    outer=[r for r in marks if r["kind"]=="authored_ocg_mark" and not r["scope"]]
    child=[r for r in marks if r["kind"]=="authored_ocg_mark" and r["scope"]]
    assert child[0]["scope"]!=child[1]["scope"] and outer[0]["group"]!=outer[1]["group"]
    assert any(v["scope"]==child[0]["scope"] for v in outer[0]["paint_locations"])
    assert not any(v["scope"]==child[1]["scope"] for v in outer[0]["paint_locations"])
    assert m["text_show_operations"]==3

def test_unresolved_group_or_ocmd_held_no_native_loss(tmp_path):
    for name,opts in [('missing',{'missing':True}),('ocmd',{'ocmd':True})]:
        p=tmp_path/(name+'.pdf');make(p,**opts);receipt,m,rows=read(p)
        assert m["authored_ocg_status"]=="PARTIAL_SOURCE_HOLD"
        assert "OCG_MEMBERSHIP_UNRESOLVED_OR_OCMD_HELD" in m["authored_ocg_holds"]
        assert m["text_show_operations"]==3 and not any(x["kind"].startswith("authored_ocg_") for x in rows)

def test_optional_layer_budget_never_erases_text_or_prior_clip(tmp_path,monkeypatch):
    p=tmp_path/'layers.pdf';make(p)
    import src.engine.extractors.pdf_source_text_operands as lane
    monkeypatch.setattr(lane,"MAX_OCG_EVIDENCE_BYTES",1)
    receipt,m,rows=read(p)
    assert m["authored_ocg_status"]=="PARTIAL_SOURCE_HOLD"
    assert m["text_show_operations"]==3 and m["authored_clip_status"]=="CAPTURED"
    assert not any(x["kind"].startswith("authored_ocg_") for x in rows)

def test_mounted_group_source_digest_and_nested_links_verified(tmp_path):
    p=tmp_path/'layers.pdf';make(p)
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        db=run_ingest(tmp_path,[p],deferred_count=1)
    try:
        vid=sha256_file(p);out=read_page(db,vid,1)
        assert out["status"]=="CAPTURED" and out["visibility"]=="NOT_EVALUATED" and not out["can_govern_truth"]
        m=json.loads(db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(vid,)).fetchone()[0])
        m['pdf_authored_optional_content']['groups'][0]['name']['hex']='3031'
        db.execute("UPDATE pdf_pages SET metadata_json=? WHERE file_version_id=? AND page_no=1",(json.dumps(m),vid));db.commit()
        assert read_page(db,vid,1)["reason"]=="OCG_SOURCE_CONFIGURATION_INTEGRITY_FAILED"
    finally:db.close_all_connections()
