import json
from unittest.mock import patch
from reportlab.pdfgen import canvas
from pypdf import PdfReader,PdfWriter
from pypdf.generic import DecodedStreamObject,NameObject
from src.engine.extractors.pdf_source_text_operands import capture_page_operands
from src.application.services.pdf_authored_text_review import read_page
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_real_legacy_office import run_ingest

def test_authored_nested_form_operators_exact_and_retrievable(tmp_path):
    p=tmp_path/"form.pdf";c=canvas.Canvas(str(p))
    c.beginForm("RepeatedLabel");c.drawString(1,5,"source label");c.endForm()
    c.drawString(20,700,"WIDTH 900 mm")
    c.saveState();c.translate(15,15);c.doForm("RepeatedLabel");c.restoreState()
    c.saveState();c.translate(45,15);c.doForm("RepeatedLabel");c.restoreState()
    c.showPage();c.save()
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        db=run_ingest(tmp_path,[p],deferred_count=1)
    try:
        vid=sha256_file(p);r=read_page(db,vid,1)
        assert r["status"]=="AUTHORED_TEXT_SOURCE_CAPTURED"
        shows=[v for v in r["records"] if v["kind"]=="text_show"]
        assert len(shows)==3
        assert shows[0]["operands"][0]["hex"]==b"WIDTH 900 mm".hex()
        assert all(v["operands"][0]["hex"]==b"source label".hex() for v in shows[1:])
        assert shows[1]["scope"]!=shows[2]["scope"] and shows[1]["font"]["font_id"] is not None
        assert len([v for v in r["records"] if v["kind"]=="form_invocation"])==2
        assert any(v["kind"]=="content_scope" and v["streams"][0]["object"] for v in r["records"])
        db.execute("UPDATE native_reader_records SET derivative_sha256='invalid' WHERE record_type='pdf_authored_text_operand_chunk'")
        db.commit();assert read_page(db,vid,1)["status"]=="HOLD"
    finally:db.close_all_connections()

def test_exact_tj_strings_and_adjustments_and_rendering_mode(tmp_path):
    p=tmp_path/"raw.pdf";w=PdfWriter();page=w.add_blank_page(100,100)
    stream=DecodedStreamObject();stream.set_data(b"BT 2 Tr [(abc) -25 <FEDD>] TJ (x) Tj ET")
    page[NameObject("/Contents")]=w._add_object(stream);w.write(p)
    m,rows,_=capture_page_operands(PdfReader(p).pages[0],sha256_file(p),1,"r",0,1000000)
    assert m["status"]=="PARTIAL_SOURCE_HOLD" and "TEXT_SHOW_FONT_NOT_RESOLVED" in m["holds"]
    items=[v for chunk in rows for v in chunk["data"]["raw"]["records"]]
    show=[v for v in items if v["kind"]=="text_show"]
    assert show[0]["operands"][0]["value"]==[{"kind":"encoded_string","hex":"616263"},{"kind":"number","value":-25},{"kind":"encoded_string","hex":"fedd"}]
    assert any(v["kind"]=="state" and v["operator"]=="Tr" and v["operands"][0]["value"]==2 for v in items)

def test_stream_hold_for_unsupported_filter_or_low_budget(tmp_path):
    p=tmp_path/"raw.pdf";c=canvas.Canvas(str(p));c.drawString(20,700,"Native");c.showPage();c.save()
    page=PdfReader(p).pages[0]
    m,rows,_=capture_page_operands(page,sha256_file(p),1,"r",0,0)
    assert m["status"]=="HOLD" and not rows
    stream=page["/Contents"];stream[NameObject("/Filter")]=NameObject("/LZWDecode")
    m,rows,_=capture_page_operands(page,sha256_file(p),1,"r",0,1000000)
    assert m["status"]=="HOLD" and "FILTER" in m["reason"] and not rows

def test_declared_identity_h_mapping_keeps_presentation_form_and_missing_code():
    import hashlib
    from src.application.services.pdf_authored_text_review import declared_identity_h_text
    cmap=b"2 beginbfchar\n<0001> <FE8D>\n<0002> <0644>\nendbfchar"
    r={"status":"AUTHORED_TEXT_SOURCE_CAPTURED","records":[
      {"kind":"font","font_id":0,"encoding_name":"/Identity-H","to_unicode_stream":{"decoded_bytes":len(cmap),"decoded_sha256":hashlib.sha256(cmap).hexdigest()}},
      {"kind":"to_unicode_bytes","font_id":0,"offset":0,"hex":cmap.hex()},
      {"kind":"text_show","record_index":2,"scope":[],"operation_index":10,"operator":"Tj","font":{"font_id":0},
       "operands":[{"kind":"encoded_string","hex":"000100020003"}]}]}
    out=declared_identity_h_text(r)
    assert out["status"]=="DECLARED_SOURCE_MAP_REVIEW_ONLY"
    assert out["identity_h_codes"]==3 and out["mapped_codes"]==2
    assert out["rows"][0]["declared_unicode_values"]==["\ufe8d","ل",None]
    r["records"][1]["offset"]=1
    assert declared_identity_h_text(r)["status"]=="HOLD"
