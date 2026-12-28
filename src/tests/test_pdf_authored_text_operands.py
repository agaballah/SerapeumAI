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

def test_missing_unicode_map_keeps_embedded_candidates_untrusted():
    import hashlib
    from src.application.services.pdf_authored_text_review import embedded_cmap_candidates
    r={"status":"PARTIAL_SOURCE_HOLD","records":[
        {"kind":"font","font_id":0,"missing_unicode_map":True,
         "embedded_cmap_candidate":{"basis":"MISSING_CID_TO_GID_MAP_CANDIDATE_IDENTITY_ONLY",
           "font_file":{"decoded_sha256":hashlib.sha256(b"font").hexdigest()},
           "normalization":"NONE","authority":"SOURCE_REVIEW_ONLY",
           "glyph_unicode_options":[[16,["-","\u00ad"]],[19,["0"]],[240,["²"]]]}},
        {"kind":"text_show","record_index":2,"scope":[],"operation_index":10,"operator":"Tj","font":{"font_id":0},
         "operands":[{"kind":"encoded_string","hex":"0010001300f0ffff"}]}]}
    v=embedded_cmap_candidates(r)
    assert v["status"]=="EMBEDDED_FONT_CANDIDATE_REVIEW_ONLY" and not v["can_govern_truth"]
    assert v["rows"][0]["glyph_unicode_options"]==[["-","\u00ad"],["0"],["²"],[]]
    assert (v["codes"],v["unique_candidate_codes"],v["ambiguous_codes"],v["unmapped_codes"])==(4,2,1,1)
    assert v["rows"][0]["operand_hex"]=="0010001300f0ffff"
    r["records"][0]["embedded_cmap_candidate"]["glyph_unicode_options"].append([16,["-"]])
    assert embedded_cmap_candidates(r)["status"]=="HOLD"

def test_source_font_map_is_captured_only_as_review_candidate(tmp_path):
    from pypdf.generic import DictionaryObject,ArrayObject
    from src.tests.test_pdf_font_mapping_evidence import sfnt
    from src.application.services.pdf_authored_text_review import embedded_cmap_candidates
    w=PdfWriter();page=w.add_blank_page(100,100)
    def name(v):return NameObject(v)
    fontfile=DecodedStreamObject();fontfile.set_data(sfnt())
    desc=DictionaryObject({name("/FontFile2"):w._add_object(fontfile)})
    cid=DictionaryObject({name("/Subtype"):name("/CIDFontType2"),name("/FontDescriptor"):w._add_object(desc)})
    font=DictionaryObject({name("/Subtype"):name("/Type0"),name("/Encoding"):name("/Identity-H"),
       name("/DescendantFonts"):ArrayObject([w._add_object(cid)])})
    page[name("/Resources")]=DictionaryObject({name("/Font"):DictionaryObject({name("/F3"):w._add_object(font)})})
    content=DecodedStreamObject();content.set_data(b"BT /F3 10 Tf <00010002000affff> Tj ET")
    page[name("/Contents")]=w._add_object(content)
    p=tmp_path/"identity_missing.pdf";w.write(p)
    source=PdfReader(p).pages[0]
    def review():
        m,chunks,_=capture_page_operands(source,sha256_file(p),1,"r",0,1000000)
        assert m["status"]=="PARTIAL_SOURCE_HOLD" and "MISSING_TOUNICODE_REVIEW_REQUIRED" in m["holds"]
        return embedded_cmap_candidates({"status":m["status"],"records":[q for c in chunks for q in c["data"]["raw"]["records"]]})
    a=review()
    assert a["rows"][0]["mapping_basis"]=="MISSING_CID_TO_GID_MAP_CANDIDATE_IDENTITY_ONLY"
    assert a["rows"][0]["glyph_unicode_options"]==[["٠"],["١"],["٩"],[]]
    assert not a["can_govern_truth"]
    source["/Resources"]["/Font"]["/F3"]["/DescendantFonts"][0].get_object()[name("/CIDToGIDMap")]=name("/Identity")
    assert review()["rows"][0]["mapping_basis"]=="EXPLICIT_IDENTITY_CID_TO_GID"
    source["/Resources"]["/Font"]["/F3"]["/DescendantFonts"][0].get_object()[name("/CIDToGIDMap")]=name("/Other")
    bad=review();assert not bad["rows"] and bad["holds"][0]["reason"]=="CID_TO_GID_MAP_NOT_IDENTITY"


def test_authored_clip_rules_path_and_form_bounds(tmp_path):
    from pypdf.generic import DictionaryObject,ArrayObject,NumberObject
    w=PdfWriter();page=w.add_blank_page(100,100)
    form=DecodedStreamObject();form.set_data(b"0 0 2 3 re W n 0 0 m 3 3 l S")
    form.update({NameObject("/Subtype"):NameObject("/Form"),NameObject("/BBox"):ArrayObject([NumberObject(i) for i in (0,0,10,20)]),
      NameObject("/Matrix"):ArrayObject([NumberObject(i) for i in (1,0,0,1,2,3)])})
    page[NameObject("/Resources")]=DictionaryObject({NameObject("/XObject"):DictionaryObject({NameObject("/F"):w._add_object(form)})})
    stream=DecodedStreamObject();stream.set_data(b"q 1 0 0 1 10 11 cm 1 2 m 11 2 l 11 12 l h W* n /F Do Q")
    page[NameObject("/Contents")]=w._add_object(stream);p=tmp_path/"clip.pdf";w.write(p)
    m,chunks,_=capture_page_operands(PdfReader(p).pages[0],sha256_file(p),1,"r",0,1000000)
    assert m["authored_clip_status"]=="CAPTURED"
    assert m["authored_clip_count"]==2 and m["authored_form_bbox_count"]==1
    recovered=[q for c in chunks for q in c["data"]["raw"]["records"] if q["kind"] in ("authored_clip","authored_form_bbox")]
    assert recovered[0]["rule"]=="W*" and recovered[0]["end_operator"]=="n"
    assert [r["operator"] for r in recovered[0]["path"]]==["m","l","l","h"]
    assert recovered[1]["bbox"]==[0.,0.,10.,20.] and recovered[1]["matrix"]==[1.,0.,0.,1.,2.,3.]
    assert recovered[2]["rule"]=="W" and recovered[2]["scope"]!=[]


def test_clip_budget_does_not_erase_text(tmp_path,monkeypatch):
    import src.engine.extractors.pdf_source_text_operands as lane
    p=tmp_path/"clip.pdf";c=canvas.Canvas(str(p));c.drawString(10,20,"Native text")
    path=c.beginPath();path.rect(1,2,50,30);c.clipPath(path,stroke=0,fill=0);c.save()
    monkeypatch.setattr(lane,"MAX_CLIP_EVIDENCE_BYTES",1)
    m,chunks,_=capture_page_operands(PdfReader(p).pages[0],sha256_file(p),1,"r",0,1000000)
    assert m["status"]=="AUTHORED_TEXT_SOURCE_CAPTURED"
    assert m["authored_clip_status"]=="PARTIAL_SOURCE_HOLD" and "AUTHORED_CLIP_EVIDENCE_BUDGET" in m["authored_clip_holds"]
    assert any(q["kind"]=="text_show" for chunk in chunks for q in chunk["data"]["raw"]["records"])
