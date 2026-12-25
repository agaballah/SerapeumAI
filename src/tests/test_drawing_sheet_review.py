import pytest
from unittest.mock import patch
from reportlab.pdfgen import canvas
from src.application.services.drawing_sheet_review import classify_literal,save_review
from src.application.tools.drawing_inspection_tool import inspect_sheet_captions
from src.application.services.fact_source_review import fact_source_review
from src.domain.facts.repository import FactRepository
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_engineering_document_workflow import run_ingest

def test_caption_scope_not_notes_or_levels():
    assert classify_literal("FIRST FLOOR")=="floor_label"
    assert classify_literal("SECTION A-A")=="section"
    assert classify_literal("RISER DIAGRAM")=="riser_diagram"
    assert classify_literal("SEE DETAIL A") is None
    assert classify_literal("DETAIL NUMBER") is None
    assert classify_literal("1:2") is None
    assert classify_literal("FLOOR PLAN NOTES:") is None

def test_sheet_candidate_currentness_and_noncertification(tmp_path):
    p=tmp_path/"drawing.pdf";c=canvas.Canvas(str(p),pagesize=(350,350))
    for i,line in enumerate(["FLOOR PLAN","SCALE: 1/4\" = 1'-0\"","SECTION A-A","SCALE: N.T.S.","SEE DETAIL A","FIRST FLOOR"]):
        c.drawString(30,320-i*35,line)
    c.save()
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        db=run_ingest(tmp_path,[p])
    try:
        r=inspect_sheet_captions(db,sha256_file(p),1)
        assert r["supporting_only"] and not r["can_govern_truth"]
        receipt=r["findings"][0]
        assert receipt["scale_associations"]=="NOT_ESTABLISHED"
        assert receipt["view_boundaries"]=="NOT_ESTABLISHED"
        assert sorted(a["kind"] for a in receipt["candidate_labels"])==["floor_label","floor_plan","scale_label","scale_label","section"]
        # Exercise the existing Inspector command with recording widgets;
        # no graphical Windows acceptance is implied.
        from types import SimpleNamespace
        from src.ui.panels.file_detail_panel import FileDetailPanel
        displayed=[];tabs=[]
        panel=SimpleNamespace(db=db,file_version_id=sha256_file(p),_preview_page=1,
            txt_review=object(),_set_text=lambda w,t:displayed.append(t),
            tabview=SimpleNamespace(set=tabs.append),
            original_status=SimpleNamespace(configure=lambda **kw:pytest.fail(str(kw))))
        FileDetailPanel._review_sheet_captions(panel)
        assert tabs==["Consolidated Review"] and "Saved review:" in displayed[0] and "SECTION A-A" in displayed[0]
        fid=save_review(db,receipt)
        assert fact_source_review(db,fid)["status"]=="REVIEW_ONLY"
        assert not FactRepository(db).certify_fact(fid)
        receipt["quantity_approved"]=True
        with pytest.raises(ValueError):save_review(db,receipt)
        p.write_bytes(p.read_bytes()+b" ")
        assert fact_source_review(db,fid)["status"]=="HOLD"
    finally:db.close_all_connections()
