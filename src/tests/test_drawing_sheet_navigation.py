import pytest
from reportlab.pdfgen import canvas
from unittest.mock import patch
from pathlib import Path
from src.application.services.drawing_sheet_review import candidate_region,review_sheet_navigation
from src.application.services.pdf_visual_region_review import review_region,save_review
from src.application.services.fact_source_review import fact_source_review
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_engineering_document_workflow import run_ingest
from src.workers.document_review_operations import validate_operation

def test_bounded_sheet_ocr_contract():
    validate_operation("pdf_operation",{"kind":"pdf_sheet_ocr","page":1,"language":"eng"})
    for bad in ({"kind":"pdf_sheet_ocr","page":1,"language":"eng;rm"},
                {"kind":"pdf_sheet_ocr","page":1,"language":"eng","psm":6},
                {"kind":"pdf_sheet_ocr","page":0,"language":"eng"}):
        with pytest.raises(ValueError):validate_operation("pdf_operation",bad)

def test_native_and_visual_navigation_distinct_and_source_current(tmp_path):
    p=tmp_path/"drawing.pdf";c=canvas.Canvas(str(p),pagesize=(350,350))
    c.setFont("Helvetica",18);c.drawString(60,280,"FLOOR PLAN");c.drawString(60,190,"SECTION A-A");c.save()
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        db=run_ingest(tmp_path,[p])
    vid=sha256_file(p)
    try:
        from src.application.tools.drawing_inspection_tool import inspect_sheet_navigation
        r=inspect_sheet_navigation(db,vid,1,'eng')
        report=r["findings"][0]
        assert r["supporting_only"] and not r["can_govern_truth"] and not report["quantity_approved"]
        assert any(x["literal"]=="FLOOR PLAN" for x in report["native"]["candidate_labels"])
        # Source-level test works with or without bundled English OCR.
        assert report["ocr_status"] in ("OCR_REVIEW_ONLY","HOLD")
        if report["ocr_status"]=="OCR_REVIEW_ONLY":
            i=next(i for i,x in enumerate(report["ocr_candidates"]) if x["literal"]=="FLOOR PLAN")
            assert report["ocr_candidates"][i]["native_relation"]=="MATCHING_NATIVE_LOCATION"
            assert db.execute("SELECT count(*) FROM facts WHERE fact_type='project.observation.pdf_visual_region'").fetchone()[0]==0
            from types import SimpleNamespace
            from src.ui.panels.file_detail_panel import FileDetailPanel
            shown=[];options=[];selection=[]
            panel=SimpleNamespace(
                sheet_candidate_menu=SimpleNamespace(configure=lambda **kw:options.append(kw),set=selection.append),
                sheet_candidate_open=SimpleNamespace(configure=lambda **kw:None),
                original_status=SimpleNamespace(configure=lambda **kw:shown.append(kw["text"])),
                txt_review=object(),_set_text=lambda w,t:shown.append(t))
            FileDetailPanel._show_sheet_navigation(panel,report)
            assert any("unverified OCR" in s for s in shown)
            assert options[-1]["state"]=="normal" and selection
            rectangle=candidate_region(report,i)
            image,receipt=review_region(db,vid,1,rectangle,language='eng');image.close()
            fid=save_review(db,receipt,"FLOOR PLAN")
            assert fact_source_review(db,fid)["status"]=="REVIEW_ONLY"
            current=review_sheet_navigation(db,vid,1,'eng')
            assert current["saved_visual_observations"][0]["fact_id"]==fid
            assert current["saved_visual_observations"][0]["authority"]=="ENGINEER_ENTERED_VISUAL_OBSERVATION_REVIEW_ONLY"
        from src.infra.services.document_reader_process import execute_document_review
        from src.application.services.drawing_note_review import _current
        row,_,archive=_current(db,vid,{".pdf"})
        bad,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_sheet_ocr","page":1,"language":"serapeum_not_installed"})
        assert bad["status"]=="HOLD" and not bad["lines"] and not bad["can_govern_truth"]
        with pytest.raises(ValueError):candidate_region(report,-1)
        p.write_bytes(p.read_bytes()+b" ")
        with pytest.raises(ValueError):review_sheet_navigation(db,vid,1,'eng')
    finally:db.close_all_connections()
