import json
import pytest
from reportlab.pdfgen import canvas
from unittest.mock import patch
from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
from src.engine.extractors.pdfium_text_evidence import mode_evidence,mode_scope
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_real_legacy_office import run_ingest
from src.application.services.pdf_render_command_review import read_current
from src.application.services.document_statement_observations import native_groups
from src.application.services.source_quantity_observations import native_occurrences

def test_hidden_native_text_not_trusted_through_real_intake(tmp_path):
    path=tmp_path/"hidden.pdf";c=canvas.Canvas(str(path))
    c.drawString(30,700,"Visible clearance 900 mm")
    t=c.beginText(30,650);t.setTextRenderMode(3);t.textOut("Hidden requirement shall be 500 mm");c.drawText(t)
    # Clip-only text (7) has no painted glyph and must never become visible truth.
    c.saveState();t=c.beginText(30,600);t.setTextRenderMode(7);t.textOut("Clip only 700 mm");c.drawText(t);c.restoreState()
    c.showPage();c.save()
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        db=run_ingest(tmp_path,[path],deferred_count=1)
    try:
        vid=sha256_file(path);r=read_page(db,vid,1)
        assert r["status"]=="NATIVE_TEXT_CAPTURED"
        m=r["manifest"];mode=mode_evidence(m,r["characters"])
        assert mode["counts"]["3"]==len("Hidden requirement shall be 500 mm")
        assert mode["counts"]["7"]==len("Clip only 700 mm")
        assert mode["review_required"]
        pm=json.loads(db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(vid,)).fetchone()[0])
        assert pm["evidence_quality"]=="NATIVE_RENDER_MODE_UNVERIFIED" and pm["composition"]=="vector"
        assert not native_groups(r,pm["evidence_quality"])[0]
        obs,rep=native_occurrences(r,pm["evidence_quality"])
        assert not any("500" in x["literal"] or "700" in x["literal"] for x in obs)
        assert rep["held_lines"]>=2
        overview=read_current(db,vid,1,allow_reinspection=False)
        assert "Hidden requirement" in "".join(x["literal"] for x in overview["nonpainted_or_unknown"])
        assert not overview["can_govern_truth"] and not overview["visible_text_complete"]
        q=locate_native_quote(r,"Hidden requirement shall be 500 mm")
        assert q["status"]=="EXACT_NATIVE_QUOTE" and q["render_command_review"]["status"]=="NONPAINTED_OR_UNKNOWN_SOURCE_REVIEW" and not q["render_command_review"]["visible_text_verified"]
        assert not db.search_current_evidence("Hidden requirement",native_only=True)
        assert any(x["source_type"]=="pdf_native_render_unverified" for x in db.search_current_evidence("Hidden requirement",native_only=False))
        assert mode_scope({})
        # Alter a mode span without its digest; current raw review fails closed.
        pm["pdfium_raw_text_manifest"]["render_command_spans"]["spans"][0][2]=3
        db.execute("UPDATE pdf_pages SET metadata_json=? WHERE file_version_id=? AND page_no=1",(json.dumps(pm),vid));db.commit()
        assert read_page(db,vid,1)["status"]=="HOLD"
    finally:db.close_all_connections()

def test_mode_generated_and_unknown_not_paint_authority():
    from src.engine.extractors.pdfium_vector_evidence import digest
    from src.engine.extractors.pdfium_text_evidence import MODE_SCHEMA
    m={"characters":3,"generated_characters":1};b={"schema":MODE_SCHEMA,"status":"RENDER_COMMAND_SCOPE_CAPTURED","spans":[[0,1,0,0],[1,2,-2,None],[2,3,-1,None]],"counts":{"0":1,"-2":1,"-1":1}}
    m["render_command_spans"]={**b,"sha256":digest(b)}
    assert mode_evidence(m,[{"pdfium_generated_flag":0},{"pdfium_generated_flag":1},{"pdfium_generated_flag":0}])["review_required"]
    with pytest.raises(ValueError):mode_evidence(m,[{"pdfium_generated_flag":0},{"pdfium_generated_flag":0},{"pdfium_generated_flag":0}])
