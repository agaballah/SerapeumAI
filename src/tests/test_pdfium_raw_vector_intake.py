"""Raw PDFium vector paths through real intake and independent project restore."""
import json
import os
import shutil
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas
from pypdf import PdfReader
from src.application.services.pdfium_raw_vector_review import read_page
from src.application.services.project_backup import create_backup, restore_backup
from src.infra.persistence.database_manager import DatabaseManager
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_model_independent_sync import create_manager, until, completed
from src.application.jobs.ingest_file_job import IngestFileJob
from unittest.mock import patch
from src.tests.test_native_reader_integration import status

pytest.importorskip("pypdfium2")


def fixture(path):
    c = canvas.Canvas(str(path), pagesize=(842, 595))
    c.drawString(20, 550, "DRAWING SHEET 1:100")
    c.line(20, 30, 40, 30)
    c.line(20, 30, 40, 30)
    c.beginForm("unit")
    c.line(1, 2, 11, 2)
    c.endForm()
    for x in (100, 200):
        c.saveState()
        c.translate(x, 50)
        c.doForm("unit")
        c.restoreState()
    c.saveState()
    p = c.beginPath()
    p.rect(1, 1, 50, 50)
    c.clipPath(p, stroke=0, fill=0)
    c.line(0, 10, 80, 10)
    c.restoreState()
    for i in range(4500):
        x, y = 300 + i % 100, 50 + i // 100
        c.line(x, y, x+0.5, y)
    c.showPage()
    c.save()


def flatten(result):
    assert result["status"] == "RAW_VECTOR_CAPTURED", result
    return [r for chunk in result["chunks"] for r in chunk["records"]]


def check_generated(result):
    records = flatten(result)
    counts = result["manifest"]["counts"]
    assert counts["paths"] == 4505 and counts["path_segments"] == 9010
    assert counts["forms"] == 2 and counts["clip_segments"] == 5
    paths = [r for r in records if r["kind"] == "path_segments"]
    assert paths[0]["segments"] == paths[1]["segments"]
    assert paths[0]["occurrence"] != paths[1]["occurrence"]
    forms = [r["matrix"] for r in records if r["kind"] == "form"]
    assert [m[4:] for m in forms] == [[100, 50], [200, 50]]
    assert any(r["kind"] == "clip_segments" for r in records)
    assert result["manifest"]["chunks"] > 1
    assert result["use"] == "SOURCE_REVIEW_ONLY"


def test_pdfium_full_raw_vectors_and_restore(tmp_path, monkeypatch):
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend", lambda: "pdfium")
    project = tmp_path / "project"
    project.mkdir()
    source = project / "dense.pdf"
    fixture(source)
    expected = sha256_file(source)
    files = [source]
    if os.environ.get("SERAPEUM_RAW_VECTOR_FIXTURE"):
        f = project / "real.pdf"
        shutil.copy2(os.environ["SERAPEUM_RAW_VECTOR_FIXTURE"], f)
        files.append(f)
    db = DatabaseManager(str(project / ".serapeum"), project_id="offline")
    db.upsert_project(project_id="offline", name="Offline", root=str(project))
    manager = create_manager(db)
    with patch("src.infra.persistence.global_db_initializer.global_db_path", return_value=str(project/"global.sqlite3")), patch("socket.socket.connect", side_effect=AssertionError("Network forbidden")):
        try:
            manager.start()
            for f in files:
                manager.submit(IngestFileJob("vector-"+f.name, "offline", str(f)))
            rows = until(lambda: completed(db, len(files)), timeout=60)
            assert not any(r[1] == "FAILED" for r in rows), rows
        finally:
            manager.stop()
    try:
        row, info = status(db, source)
        assert row["sha256"] == expected == sha256_file(source)
        assert info["pdfium_raw_vector_holds"] == []
        version = row["file_version_id"]
        original = read_page(db, version, 1)
        check_generated(original)
        from src.application.services.file_inspector_presentation import (
            build_versioned_inspector_payload, resolve_inspector_version)
        payload=build_versioned_inspector_payload(db,resolve_inspector_version(db,file_version_id=version),page_no=1)
        assert "4505 path occurrences verified" in payload["raw_deterministic_extraction"]
        assert "SCALE_RATIO: 1:100" in payload["raw_deterministic_extraction"]
        assert db.execute("SELECT text_content FROM pdf_pages WHERE file_version_id=?", (version,)).fetchone()[0].strip() == "DRAWING SHEET 1:100"
        assert not any(r[0] == "pdf_raw_vector_chunk" for r in db.execute("SELECT source_type FROM doc_blocks").fetchall())
        real = None
        if len(files)==2:
            realrow,_ = status(db, files[1])
            real = read_page(db, realrow["file_version_id"], 1)
            assert real["status"] == "RAW_VECTOR_CAPTURED", real
            p = PdfReader(files[1]).pages[0]
            # This released real fixture has no Forms and 12,824 native paints.
            counts = real["manifest"]["counts"]
            paints = [op for _,op in p.get_contents().operations if op in (b"S",b"s",b"f",b"F",b"f*",b"B",b"B*",b"b",b"b*")]
            assert counts["paths"] == len(paints) == 12824
        jobs = db.execute("SELECT count(*) FROM job_queue").fetchone()[0]
        db_path = db.db_path
        db.close_all_connections()
        bp = tmp_path / "backup"
        bp.mkdir()
        backup = create_backup(project, db_path, bp)
        project.rename(tmp_path / "displaced")
        restore_backup(backup, project)
        restored = DatabaseManager(str(project / ".serapeum"), project_id="offline")
        try:
            assert read_page(restored, version, 1) == original
            if real:
                assert read_page(restored, realrow["file_version_id"], 1) == real
            assert restored.execute("SELECT count(*) FROM job_queue").fetchone()[0] == jobs
            assert sha256_file(Path(restored.root_dir)/row["archive_relpath"]) == expected
            # One altered chunk must not be accepted or fall back silently.
            run_id = original["manifest"]["run_id"]
            restored.execute("UPDATE native_reader_records SET raw_json='{}' WHERE run_id=? AND ordinal=0", (run_id,))
            restored.commit()
            assert read_page(restored, version, 1)["reason"] == "VECTOR_CHUNK_INTEGRITY_FAILED"
            payload=build_versioned_inspector_payload(restored,resolve_inspector_version(restored,file_version_id=version),page_no=1)
            assert "VECTOR_CHUNK_INTEGRITY_FAILED" in payload["raw_deterministic_extraction"]
        finally:
            restored.close_all_connections()
    finally:
        db.close_all_connections()


def test_raw_vector_budget_is_explicit_hold(tmp_path, monkeypatch):
    from src.engine.extractors import pdfium_vector_evidence as ve
    from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
    p = tmp_path / "dense.pdf"
    fixture(p)
    monkeypatch.setattr(ve, "MAX_PAGE_BYTES", 1000)
    result = UniversalPdfExtractor(page_backend="pdfium").extract(str(p))
    assert result.success and result.metadata["partial"]
    assert result.metadata["pdfium_raw_vector_holds"]
    assert not [r for r in result.records if r["type"] == "native_reader_record" and r["data"]["record_type"]=="pdf_raw_vector_chunk"]
    # Vector failure does not discard independent native character evidence.
    assert any(r["type"]=="native_reader_record" and r["data"]["record_type"]=="pdf_raw_text_chunk" for r in result.records)
    page = next(r for r in result.records if r["type"]=="pdf_page")
    assert json.loads(page["data"]["metadata"])["pdfium_raw_vector_manifest"]["status"] == "HOLD"
    assert "DRAWING SHEET" in page["data"]["text_content"]

def test_mounted_disk_staging_preserves_pages_beyond_memory_budget(tmp_path, monkeypatch):
    from src.engine.extractors import pdfium_vector_evidence as ve
    from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
    from src.tests.test_real_legacy_office import run_ingest
    source=tmp_path/"three-sheets.pdf"
    c=canvas.Canvas(str(source),pagesize=(842,595))
    for page in range(3):
        c.drawString(20,550,f"SHEET {page+1}")
        for i in range(100):
            c.line(20+i,20,20+i,100)
        c.showPage()
    c.save()
    original=UniversalPdfExtractor(page_backend="pdfium").extract(str(source))
    first=next(json.loads(r["data"]["metadata"])["pdfium_raw_vector_manifest"]["bytes"] for r in original.records if r["type"]=="pdf_page")
    monkeypatch.setattr(ve,"MAX_DOCUMENT_BYTES",first+10)
    limited=UniversalPdfExtractor(page_backend="pdfium").extract(str(source))
    assert limited.metadata["pdfium_raw_vector_holds"]
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    db=run_ingest(tmp_path,[source],deferred_count=1)
    try:
        row,info=status(db,source)
        assert info["pdfium_raw_vector_storage_mode"]=="BOUNDED_DISK_STAGING"
        assert info["pdfium_raw_vector_holds"]==[]
        for i in range(1,4):
            page=read_page(db,row["file_version_id"],i)
            assert page["status"]=="RAW_VECTOR_CAPTURED" and page["manifest"]["counts"]["paths"]==100
        assert sha256_file(source)==row["sha256"]
    finally:
        db.close_all_connections()


def test_pdf_disk_spool_reiterates_and_fails_closed(tmp_path):
    from src.engine.extractors.pdf_record_spool import PdfRecordSpool
    spool=PdfRecordSpool(tmp_path)
    try:
        rows=[{"type":"pdf_page","data":{"text":"α"}},{"type":"native_reader_record","data":{"raw":{"a":[1,2,3]}}}]
        spool.extend(rows)
        assert list(spool)==rows==list(spool)
        assert len(spool)==2
        spool._budget=spool._bytes
        with pytest.raises(ValueError,match="disk budget"):
            spool.append({"extra":1})
        assert list(spool)==rows
    finally:
        spool.close()
    assert not list(tmp_path.iterdir())
