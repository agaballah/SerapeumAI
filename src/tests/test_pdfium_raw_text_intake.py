import json
from unittest.mock import patch
from reportlab.pdfgen import canvas
from src.tests.test_real_legacy_office import run_ingest
from src.application.services.pdfium_raw_text_review import read_page
from src.infra.persistence.original_archive import sha256_file

def test_native_text_locations_and_integrity(tmp_path):
    p=tmp_path/"drawing.pdf";c=canvas.Canvas(str(p));c.drawString(20,700,"WIDTH 900 mm");c.drawString(30,650,"DETAIL B");c.showPage();c.save()
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        db=run_ingest(tmp_path,[p],deferred_count=1)
    try:
        vid=sha256_file(p);r=read_page(db,vid,1)
        assert r["status"]=="NATIVE_TEXT_CAPTURED"
        rows=r["characters"]
        assert "WIDTH 900 mm" in "".join(x["text"] or "" for x in rows)
        assert any(x["text"]=="W" and abs(x["origin_user_points"][0]-20)<.01 for x in rows)
        assert [x["char_index"] for x in rows]==list(range(len(rows)))
        assert all("pdfium_generated_flag" in x and "unicode_map_error_flag" in x for x in rows)
        assert db.execute("SELECT COUNT(*) FROM native_reader_records WHERE record_type='pdf_raw_vector_chunk'").fetchone()[0]>=1
        db.execute("UPDATE native_reader_records SET derivative_sha256='invalid' WHERE record_type='pdf_raw_text_chunk'")
        db.commit();assert read_page(db,vid,1)["status"]=="HOLD"
    finally:db.close_all_connections()
