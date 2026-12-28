"""Native viewport source dictionaries; no physical scale authority."""
import json,hashlib
from unittest.mock import patch
from pypdf import PdfReader,PdfWriter
from pypdf.generic import NameObject,NumberObject,FloatObject,ArrayObject,DictionaryObject,TextStringObject
from src.engine.extractors.pdf_viewport_evidence import read_viewport_declarations,source_digest,needs_viewport_backfill
from src.application.services.pdf_viewport_source_review import read_viewport_source
from src.application.services.file_inspector_presentation import build_file_inspector_payload
from src.tests.test_project_intake import mount
from src.tests.test_model_independent_sync import until
from src.tests.test_pdf_viewport_evidence import _view
N=NameObject
def nums(*x):return ArrayObject([FloatObject(str(i)) for i in x])
def dic(**kw):return DictionaryObject({N("/"+k):v for k,v in kw.items()})
def make(path,n=1,bad=False,geo=False):
    import fitz
    orig=path.with_name("base.pdf")
    with fitz.open() as d:
        p=d.new_page(width=500,height=300);p.insert_text((40,40),"Written 1000 mm");p.draw_line((40,60),(140,60));d.save(orig)
    w=PdfWriter(clone_from=str(orig))
    rows=[]
    for i in range(n):
        v=_view("Plan", (0,0,250,300)," 1 in = 20 ft ")
        m=v[N("/Measure")]
        m[N("/X")]=ArrayObject([dic(C=FloatObject("0.27777778"),U=TextStringObject("ft"),D=NumberObject(100))])
        m[N("/D")]=ArrayObject([dic(C=NumberObject(1),U=TextStringObject("ft"),F=N("/D"),D=NumberObject(100),FD=NumberObject(0))])
        m[N("/A")]=ArrayObject([dic(C=NumberObject(1),U=TextStringObject("sq ft"))])
        m[N("/O")]=nums(2,3)
        if bad and i==0:m[N("/Y")]=TextStringObject("not a format array")
        if geo and i==0:m[N("/Subtype")]=N("/GEO")
        v[N("/Measure")]=w._add_object(m)
        rows.append(w._add_object(v))
    w.pages[0][N("/VP")]=ArrayObject(rows);w.write(path);orig.unlink()
def test_exact_authored_conversion_units_and_refs(tmp_path):
    p=tmp_path/"source.pdf";make(p)
    h=hashlib.sha256(p.read_bytes()).hexdigest();v=read_viewport_declarations(PdfReader(p).pages[0],h)
    s=v["authored_viewport_source"];r=s["records"][0];m=r["measure_fields"]
    assert s["status"]=="CAPTURED" and not s["can_govern_measurement"]
    assert r["viewport_object"] and r["measure_object"] and m["/R"]["hex"]==b" 1 in = 20 ft ".hex()
    assert m["/X"]["value"][0]["value"]["/C"]["value"]=="0.27777778"
    assert m["/X"]["value"][0]["value"]["/U"]["hex"]==b"ft".hex()
    assert m["/D"]["value"][0]["value"]["/D"]["value"]=="100"
    assert s["content_sha256"]==source_digest(s["records"])
def test_full_source_count_separate_legacy_preview_and_budget(tmp_path):
    p=tmp_path/"source.pdf";make(p,n=47);v=read_viewport_declarations(PdfReader(p).pages[0])
    assert len(v["viewports"])==32 and v["status"]=="PARTIAL"
    assert v["authored_viewport_source"]["captured_count"]==47 and v["authored_viewport_source"]["status"]=="CAPTURED"
    with patch("src.engine.extractors.pdf_viewport_evidence.MAX_SOURCE_VIEWPORTS",3):
        v=read_viewport_declarations(PdfReader(p).pages[0])
    r=v["authored_viewport_source"]
    assert r["status"]=="PARTIAL_SOURCE_HOLD" and r["declared_count"]==47 and r["captured_count"]==3
    assert "AUTHORED_VIEWPORT_COUNT_LIMIT" in r["holds"]
def test_malformed_and_nonrectilinear_not_promoted(tmp_path):
    p=tmp_path/"source.pdf";make(p,n=2,bad=True)
    v=read_viewport_declarations(PdfReader(p).pages[0]);s=v["authored_viewport_source"]
    assert s["status"]=="PARTIAL_SOURCE_HOLD" and "/Measure/Y" in s["records"][0]["holds"]
    assert "/R" in s["records"][0]["measure_fields"] and not s["records"][1].get("holds")
    make(p,geo=True);s=read_viewport_declarations(PdfReader(p).pages[0])["authored_viewport_source"]
    assert s["status"]=="PARTIAL_SOURCE_HOLD" and s["records"][0]["holds"]["/Measure"]=="NON_RECTILINEAR_MEASURE_SOURCE"
    assert "/X" not in s["records"][0]["measure_fields"]
def test_digest_tamper_and_archive_gate(tmp_path):
    p=tmp_path/"source.pdf";make(p);h=hashlib.sha256(p.read_bytes()).hexdigest();v=read_viewport_declarations(PdfReader(p).pages[0],h)
    assert read_viewport_source(p,h,v)["status"]=="CAPTURED"
    v["authored_viewport_source"]["records"][0]["measure_fields"]["/X"]["value"][0]["value"]["/C"]["value"]="999"
    assert read_viewport_source(p,h,v)["reason"]=="SOURCE_VIEWPORT_RECEIPT_MISMATCH"
    assert read_viewport_source(None,h,v)["reason"]=="EXACT_ARCHIVE_UNAVAILABLE"
def test_prior_receipt_requeues_once_preserving_source(tmp_path):
    root=tmp_path/"project";root.mkdir();p=root/"source.pdf";make(p);h=hashlib.sha256(p.read_bytes()).hexdigest()
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
        db,manager,scanner=mount(root)
        try:
            assert scanner.scan()["queued"]==1
            until(lambda:db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status IN ('SUCCESS','PARTIAL')").fetchone()[0]>=1)
            raw=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=?",(h,)).fetchone()[0]
            m=json.loads(raw);assert m["pdf_viewport_evidence"]["authored_viewport_source"]["captured_count"]==1
            m["pdf_viewport_evidence"].pop("authored_viewport_source")
            db.execute("UPDATE pdf_pages SET metadata_json=? WHERE file_version_id=?",(json.dumps(m),h));db.commit()
            assert needs_viewport_backfill(db,h)
        finally:scanner.close();manager.stop();db.close_all_connections()
        db,manager,scanner=mount(root)
        try:
            assert scanner.scan()["queued"]==1
            until(lambda:db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status IN ('SUCCESS','PARTIAL')").fetchone()[0]>=2)
            assert scanner.scan(manual=True)["queued"]==0 and not needs_viewport_backfill(db,h)
            assert hashlib.sha256(p.read_bytes()).hexdigest()==h
            view=build_file_inspector_payload(db,file_version_id=h,page_no=1)
            assert "Verified authored PDF view declarations: 1/1; CAPTURED" in view["raw_deterministic_extraction"]
        finally:scanner.close();manager.stop();db.close_all_connections()
