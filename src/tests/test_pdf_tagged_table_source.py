import json
from unittest.mock import patch
from pypdf import PdfReader,PdfWriter
from pypdf.generic import (DictionaryObject,ArrayObject,NameObject,NumberObject,DecodedStreamObject)
from src.engine.extractors.pdf_tagged_table_source import capture_document,requested_marks
from src.engine.extractors.pdf_source_text_operands import capture_page_operands
from src.application.services.pdf_tagged_table_review import read_page
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_real_legacy_office import run_ingest

N=NameObject
def d(**kw):return DictionaryObject({N('/'+k):v for k,v in kw.items()})
def make(path,missing=False,cycle=False):
    w=PdfWriter();pg=w.add_blank_page(200,100)
    font=w._add_object(d(Type=N('/Font'),Subtype=N('/Type1'),BaseFont=N('/Helvetica')))
    pg[N('/Resources')]=d(Font=d(F=font),Properties=d(CellMark=d(MCID=NumberObject(8))))
    contents=DecodedStreamObject();contents.set_data(
        b'/P <</MCID 7>> BDC BT /F 10 Tf 10 50 Td (Width) Tj ET EMC '
        b'/P /CellMark BDC BT /F 10 Tf 70 50 Td (900 mm) Tj ET EMC')
    pg[N('/Contents')]=w._add_object(contents)
    header=w._add_object(d(S=N('/TH'),K=NumberObject(7),A=d(O=N('/Table'),ColSpan=NumberObject(2),Scope=N('/Column'))))
    span=w._add_object(d(S=N('/Span'),K=NumberObject(99 if missing else 8)))
    body=w._add_object(d(S=N('/MyCell'),K=span))
    row=w._add_object(d(S=N('/TR'),K=ArrayObject([header,body])))
    table=w._add_object(d(S=N('/Table'),Pg=pg.indirect_reference,K=row))
    root=w._add_object(d(Type=N('/StructTreeRoot'),RoleMap=d(MyCell=N('/TD')),K=table))
    if cycle:body.get_object()[N('/K')]=table
    w._root_object[N('/StructTreeRoot')]=root
    w.write(path)

def test_authored_tag_source_exact_roles_attributes_and_links(tmp_path):
    p=tmp_path/'table.pdf';make(p);r=PdfReader(p)
    got=capture_document(r,sha256_file(p),'r')
    assert got["status"]=="CAPTURED"
    assert [t["mapped_role"] for t in got["records"]]==["/Table","/TR","/TH","/TD"]
    assert got["records"][2]["attributes"][0]["fields"]["/ColSpan"]["value"]==2
    assert got["records"][3]["role"]=="/MyCell"
    assert got["records"][3]["content_refs"][0]["page"]==1
    marks=requested_marks(got)
    assert marks=={1:{(None,7),(None,8)}}
    m,chunks,_=capture_page_operands(r.pages[0],sha256_file(p),1,'r',0,1024*1024,marks[1])
    assert m["authored_table_mark_status"]=="CAPTURED"
    rows=[q for c in chunks for q in c["data"]["raw"]["records"]]
    links=[q for q in rows if q["kind"]=="authored_table_mark"]
    assert [x["mcid"] for x in links]==[7,8]
    assert [len(x["text_show_locations"]) for x in links]==[1,1]

def test_mounted_tagged_pdf_review_and_tamper_fail_closed(tmp_path):
    p=tmp_path/'table.pdf';make(p)
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        db=run_ingest(tmp_path,[p],deferred_count=1)
    try:
        vid=sha256_file(p);review=read_page(db,vid,1)
        assert review["status"]=="CAPTURED" and not review["can_govern_truth"]
        assert len(review["records"])==4 and len(review["marks"])==2
        row=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(vid,)).fetchone()
        meta=json.loads(row[0]);meta["pdf_authored_table_source"]["records"][2]["attributes"][0]["fields"]["/ColSpan"]["value"]=100
        db.execute("UPDATE pdf_pages SET metadata_json=? WHERE file_version_id=? AND page_no=1",(json.dumps(meta),vid));db.commit()
        assert read_page(db,vid,1)["reason"]=="AUTHORED_TABLE_SOURCE_INTEGRITY_FAILED"
    finally:db.close_all_connections()

def test_absent_reference_held_preserves_native_text(tmp_path):
    p=tmp_path/'missing.pdf';make(p,missing=True);r=PdfReader(p)
    got=capture_document(r,sha256_file(p),'r')
    m,chunks,_=capture_page_operands(r.pages[0],sha256_file(p),1,'r',0,1024*1024,requested_marks(got)[1])
    assert m["authored_table_mark_status"]=="PARTIAL_SOURCE_HOLD"
    assert "TABLE_REFERENCED_MCID_MISSING" in m["authored_table_mark_holds"]
    assert m["text_show_operations"]==2 and m["authored_table_mark_count"]==1

def test_cycle_and_untagged_separate(tmp_path):
    p=tmp_path/'cycle.pdf';make(p,cycle=True)
    assert capture_document(PdfReader(p),sha256_file(p),'r')["reason"]=="TABLE_STRUCTURE_CYCLE"
    q=tmp_path/'plain.pdf';w=PdfWriter();w.add_blank_page(100,100);w.write(q)
    out=capture_document(PdfReader(q),sha256_file(q),'r')
    assert out["status"]=="NOT_TAGGED" and not out["records"]

def test_targeted_mark_budget_does_not_erase_text(tmp_path,monkeypatch):
    p=tmp_path/'table.pdf';make(p);r=PdfReader(p)
    got=capture_document(r,sha256_file(p),'r')
    import src.engine.extractors.pdf_source_text_operands as lane
    monkeypatch.setattr(lane,"MAX_TABLE_MARK_BYTES",1)
    m,chunks,_=capture_page_operands(r.pages[0],sha256_file(p),1,'r',0,1024*1024,requested_marks(got)[1])
    assert m["authored_table_mark_status"]=="PARTIAL_SOURCE_HOLD"
    assert m["text_show_operations"]==2 and m["authored_table_mark_count"]==0
    assert "TABLE_MARK_STORAGE_BUDGET" in m["authored_table_mark_holds"]

def test_role_alias_cycle_and_source_row_budget_held(tmp_path,monkeypatch):
    p=tmp_path/'table.pdf';make(p);r=PdfReader(p)
    tree=r.trailer["/Root"]["/StructTreeRoot"]
    rm=tree["/RoleMap"];rm[N('/MyCell')]=N('/Alias');rm[N('/Alias')]=N('/MyCell')
    assert capture_document(r,sha256_file(p),'r')["reason"]=="TABLE_ROLE_MAP_CYCLE"
    rm[N('/MyCell')]=N('/TD')
    import src.engine.extractors.pdf_tagged_table_source as lane
    monkeypatch.setattr(lane,"MAX_ROWS",1)
    got=lane.capture_document(r,sha256_file(p),'r')
    assert got["status"]=="HOLD" and got["reason"]=="TABLE_SOURCE_ROW_BUDGET" and not got["records"]

def test_nested_form_mark_occurrence_scopes_do_not_leak(tmp_path):
    p=tmp_path/'form.pdf';w=PdfWriter();pg=w.add_blank_page(100,100)
    font=w._add_object(d(Type=N('/Font'),Subtype=N('/Type1'),BaseFont=N('/Helvetica')))
    resources=d(Font=d(F=font))
    form=DecodedStreamObject();form.set_data(b'/P <</MCID 7>> BDC BT /F 10 Tf (child) Tj ET EMC')
    form.update(d(Subtype=N('/Form'),BBox=ArrayObject([NumberObject(i) for i in (0,0,10,10)]),Resources=resources))
    fref=w._add_object(form)
    pg[N('/Resources')]=d(Font=d(F=font),XObject=d(Fm=fref))
    stream=DecodedStreamObject();stream.set_data(b'/P <</MCID 7>> BDC /Fm Do EMC BT /F 10 Tf (outside) Tj ET /Fm Do')
    pg[N('/Contents')]=w._add_object(stream);w.write(p)
    r=PdfReader(p);f=r.pages[0]["/Resources"]["/XObject"].raw_get("/Fm")
    requests={(None,7),((f.idnum,f.generation),7)}
    m,chunks,_=capture_page_operands(r.pages[0],sha256_file(p),1,'r',0,1024*1024,requests)
    assert m["authored_table_mark_status"]=="CAPTURED"
    rows=[q for c in chunks for q in c["data"]["raw"]["records"]]
    marks=[q for q in rows if q["kind"]=="authored_table_mark"]
    assert len(marks)==3
    outer=next(x for x in marks if not x["scope"])
    child=[x for x in marks if x["scope"]]
    assert len(outer["text_show_locations"])==1 and outer["text_show_locations"]==child[0]["text_show_locations"]
    assert child[0]["scope"]!=child[1]["scope"] and child[0]["text_show_locations"]!=child[1]["text_show_locations"]
