"""Path-rich native PDFs keep native text and expose full-page review only."""
import hashlib,json
from types import SimpleNamespace
from unittest.mock import patch
import fitz
from src.engine.extractors import local_ocr,independent_ocr
from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
from src.tests.test_real_legacy_office import run_ingest
from src.application.services.mounted_chat_runtime import run_mounted_chat_query


def _fixture(path):
    with fitz.open() as d:
        page=d.new_page(width=300,height=220)
        page.insert_text((15,30),"Native engineering note")
        page=d.new_page(width=300,height=220)
        page.insert_text((15,30),"Native drawing title only")
        for i in range(430):
            x=12+i%36*7;y=55+i//36*9
            page.draw_rect(fitz.Rect(x,y,x+4,y+4),width=.25)
        d.save(path)


def _pages(result):
    assert result.success,result.diagnostics
    return [r["data"] for r in result.records if r["type"]=="pdf_page"]


def test_vector_page_review_and_no_native_pollution(tmp_path,monkeypatch):
    p=tmp_path/"mixed.pdf";_fixture(p);calls=[]
    def review(im,lang):
        calls.append(im.size)
        return "REVIEW ONLY 182",{"status":"OCR_UNVERIFIED","words":[{"text":"REVIEW ONLY 182","bbox_px":[10,20,200,40],"line":1,"block":1,"paragraph":1,"word":1}]}
    monkeypatch.setattr(local_ocr,"recognize_evidence",review)
    monkeypatch.setattr(independent_ocr,"source_candidate_enabled",lambda:False)
    result=UniversalPdfExtractor(page_backend="pdfium").extract(str(p));rows=_pages(result)
    assert len(calls)==1
    assert rows[0]["text_content"]=="Native engineering note"
    assert "ocr_candidates" not in json.loads(rows[0]["metadata"])
    assert rows[1]["text_content"]=="Native drawing title only"
    m=json.loads(rows[1]["metadata"]);assert m["text_layer_evidence"]["native"]["status"]=="RAW_NATIVE_TEXT"
    assert m["text_layer_evidence"]["ocr"]["status"]=="NOT_REQUESTED"
    frame=m["pdf_independent_ocr_render"];lane=m["ocr_candidates"]["passes"][0]
    assert lane["rgb_pixel_sha256"]==frame["rgb_pixel_sha256"] and frame["physical_page_no"]==2
    assert frame["source_sha256"]==hashlib.sha256(p.read_bytes()).hexdigest()
    assert lane["authority"]=="OCR_REVIEW_ONLY" and lane["status"]=="UNVERIFIED"
    assert result.metadata["partial"] and result.metadata["pdf_vector_text_review_holds"][0]["page"]==2


def test_vector_review_retrievable_current_pdf_only_and_fails_closed(tmp_path,monkeypatch):
    p=tmp_path/"mixed.pdf";_fixture(p)
    def candidate(im,lang):
        return "REVIEW ONLY 182",{"status":"OCR_UNVERIFIED","words":[{"text":"REVIEW ONLY 182","bbox_px":[10,20,200,40],"block":1,"paragraph":1,"line":1,"word":1}]}
    monkeypatch.setattr(local_ocr,"recognize_evidence",candidate)
    monkeypatch.setattr(independent_ocr,"source_candidate_enabled",lambda:False)
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"), patch("src.infra.services.document_reader_process.should_use_worker",return_value=False):
        db=run_ingest(tmp_path,[p],deferred_count=1)
    try:
        ctl=SimpleNamespace(active_project_id="offline",db=db,orchestrator=None,job_manager=None,project_root=tmp_path)
        response=run_mounted_chat_query(ctl,'Review OCR "REVIEW ONLY 182" in "mixed.pdf"')
        assert response["mode"]=="answered" and response["supporting_only"],response
        assert response["citations"][0]["authority"]=="support_only"
        hit=response["raster_observation_review"]["hits"][0]
        assert hit["page_no"]==2 and hit["coordinate_space"]=="rendered_page_pixels_top_left"
        assert not response["raster_observation_review"]["can_govern_truth"]
        ordinary=run_mounted_chat_query(ctl,'What are the quantities in mixed.pdf?')
        assert ordinary["mode"]=="refused" and ordinary["compliance_status"]=="PROJECT_SOURCE_NOT_READY"
        assert all("REVIEW ONLY 182" not in r[0] for r in db.execute("SELECT text FROM doc_blocks"))
        original=p.read_bytes();p.write_bytes(original+b" ")
        assert run_mounted_chat_query(ctl,'Review OCR "REVIEW ONLY 182" in "mixed.pdf"')["mode"]=="refused"
        p.write_bytes(original)
        row=db.execute("SELECT page_id,metadata_json FROM pdf_pages WHERE page_no=2").fetchone()
        m=json.loads(row[1]);m["pdf_independent_ocr_render"]["physical_page_no"]=1
        db.execute("UPDATE pdf_pages SET metadata_json=? WHERE page_id=?",(json.dumps(m),row[0]))
        assert run_mounted_chat_query(ctl,'Review OCR "REVIEW ONLY 182" in "mixed.pdf"')["mode"]=="refused"
    finally:db.close_all_connections()


def test_vector_ocr_failure_keeps_native_and_explicit_hold(tmp_path,monkeypatch):
    p=tmp_path/"mixed.pdf";_fixture(p)
    def fail(*a):raise RuntimeError("OCR unavailable")
    monkeypatch.setattr(local_ocr,"recognize_evidence",fail)
    monkeypatch.setattr(independent_ocr,"source_candidate_enabled",lambda:False)
    r=UniversalPdfExtractor(page_backend="pdfium").extract(str(p));rows=_pages(r)
    assert rows[1]["text_content"]=="Native drawing title only"
    assert r.metadata["pdf_vector_text_review_holds"][0]["status"]=="OCR_REVIEW_HELD"
    assert json.loads(rows[1]["metadata"])["ocr_candidates"]["passes"][0]["status"]=="UNAVAILABLE"
