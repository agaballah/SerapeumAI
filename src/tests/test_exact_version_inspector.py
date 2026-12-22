"""Actual worker source/version inspector acceptance, no model or external data."""
import hashlib
import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest
from openpyxl import Workbook

from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.services.file_inspector_presentation import (
    build_file_inspector_payload,resolve_inspector_version,verified_inspector_archive,
)
from src.infra.persistence.database_manager import DatabaseManager
from src.tests.test_model_independent_sync import create_manager,completed,until,make_pdf


def test_exact_version_inspector_worker(tmp_path):
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(tmp_path))
    path=tmp_path/"Scope.pdf"
    other=tmp_path/"other"/"Scope.pdf"
    other.parent.mkdir()
    make_pdf(path,45)
    make_pdf(other,999)
    workbook=tmp_path/"Cost.xlsx"
    wb=Workbook()
    wb.active.title="BOQ"
    wb.active.append(["Cement",12,3,"=B1*C1"])
    wb.save(workbook)
    old=hashlib.sha256(path.read_bytes()).hexdigest()
    other_id=hashlib.sha256(other.read_bytes()).hexdigest()
    xl=hashlib.sha256(workbook.read_bytes()).hexdigest()
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            for i,f in enumerate((path,other,workbook)):
                manager.submit(IngestFileJob("initial-"+str(i),"offline",str(f)))
            until(lambda:completed(db,2),timeout=120)
            path.unlink()
            make_pdf(path,125)
            new=hashlib.sha256(path.read_bytes()).hexdigest()
            manager.submit(IngestFileJob("revision","offline",str(path)))
            until(lambda:completed(db,3),timeout=90)
            def raw(vid):
                out=build_file_inspector_payload(db,file_version_id=vid)
                assert out["file_version_id"]==vid
                assert "VERIFIED_SHA256" in out["consolidated_review"]
                assert hashlib.sha256(Path(out["archive_path"]).read_bytes()).hexdigest()==vid
                return out
            prior=raw(old)
            current=raw(new)
            sibling=raw(other_id)
            assert "45 square meters" in prior["raw_deterministic_extraction"] and "125 square meters" not in prior["raw_deterministic_extraction"]
            assert "HISTORICAL_OR_NOT_CURRENT" in prior["consolidated_review"] and "no current-document fallback" in prior["ai_output_only"]
            assert "125 square meters" in current["raw_deterministic_extraction"] and "45 square meters" not in current["raw_deterministic_extraction"]
            assert "999 square meters" in sibling["raw_deterministic_extraction"]
            assert "999 square meters" not in current["raw_deterministic_extraction"]
            assert build_file_inspector_payload(db,file_path=str(path))["file_version_id"]==new
            assert "Page 1" in build_file_inspector_payload(db,file_version_id=old,page_no=1)["consolidated_review"]
            with pytest.raises(ValueError,match="Cited page"):
                build_file_inspector_payload(db,file_version_id=old,page_no=3)
            with pytest.raises(ValueError,match="no fallback"):
                build_file_inspector_payload(db,file_version_id=old,file_path=str(other))
            with pytest.raises(ValueError,match="no fallback"):
                build_file_inspector_payload(db,file_path="Scope.pdf")
            out=raw(xl)
            assert "BOQ" in out["raw_deterministic_extraction"] and "=B1*C1" in out["raw_deterministic_extraction"]
            assert "CACHE_UNVERIFIED" in out["raw_deterministic_extraction"]
            # Existing physical DB with another project scope must not return
            # even a known exact version ID from this project.
            with patch.object(db,"project_id","outside"):
                with pytest.raises(ValueError,match="no fallback"):
                    build_file_inspector_payload(db,file_version_id=old)
            # On a synthetic archived source only: missing exact bytes never
            # silently fall back to the live revised original.
            archived=verified_inspector_archive(db,resolve_inspector_version(db,file_version_id=old))
            archived.unlink()
            held=build_file_inspector_payload(db,file_version_id=old)
            assert held["archive_path"] is None and "HOLD:" in held["consolidated_review"]
            assert "45 square meters" in held["raw_deterministic_extraction"]
            print("EXACT_INSPECTOR_VERSION_PASS: old/current/same-name sibling, page location, XML workbook, archive hold")
    finally:
        manager.stop()
        db.close_all_connections()

def test_lineage_clickthrough_has_exact_version_contract():
    from types import SimpleNamespace
    from unittest.mock import MagicMock,patch
    from src.ui.widgets.fact_lineage_popup import FactLineagePopup
    popup=SimpleNamespace(_label=MagicMock(),_open_inspector=MagicMock())
    record={"source_path":"drawing.pdf","page_no":3,"file_version_id":"exact-version"}
    with patch("src.ui.widgets.fact_lineage_popup.ctk.CTkFrame"), patch("src.ui.widgets.fact_lineage_popup.ctk.CTkButton") as button:
        FactLineagePopup._source_card(popup,object(),record,"Source",True)
        button.call_args.kwargs["command"]()
        popup._open_inspector.assert_called_once_with("drawing.pdf",3,"exact-version")
        button.reset_mock()
        FactLineagePopup._source_card(popup,object(),record,"Missing source",False)
        button.assert_not_called()


def test_real_dxf_worker_raw_evidence_no_unregistered_builder(tmp_path):
    import ezdxf,json
    from src.tests.test_real_legacy_office import run_ingest
    p=tmp_path/"Plan.dxf"
    drawing=ezdxf.new("R2010")
    drawing.layers.new("WALLS")
    drawing.modelspace().add_line((0,0),(20,10),dxfattribs={"layer":"WALLS"})
    drawing.saveas(p)
    db=run_ingest(tmp_path,[p])
    try:
        digest=hashlib.sha256(p.read_bytes()).hexdigest()
        assert db.execute("SELECT COUNT(*) FROM cad_entities WHERE file_version_id=?",(digest,)).fetchone()[0]==1
        status,raw=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()
        assert status in ("SUCCESS","PARTIAL")
        assert json.loads(raw)["drawing_fact_status"]=="RAW_CAD_ONLY_NO_AUTOMATIC_FACT_BUILDER"
        assert not db.execute("SELECT 1 FROM job_queue WHERE type_name='BUILD_FACTS'").fetchone()
        raw=build_file_inspector_payload(db,file_version_id=digest)["raw_deterministic_extraction"]
        assert "WALLS" in raw and "Source record index" in raw
        assert raw.index("WALLS")<raw.index("Full source records:")
        print("DXF_REAL_WORKER_RAW_ONLY_PASS")
    finally:
        db.close_all_connections()


@pytest.mark.skipif(not os.environ.get("SERAPEUM_FHWA_DRAWING"), reason="Public FHWA engineering drawing not provided")
def test_fhwa_real_dual_unit_pdf_keeps_sheet_evidence_separate(tmp_path):
    """Visual reference: FHWA FLH Standard 601-5/M601-5, two sheets, approved 2/2024.

    Page 1 shows customary units (concrete CUYD). Page 2 states
    millimeters, with 1050/2100 in the metric diameter header.
    This test qualifies source text and sheet attribution only, not table cells.
    """
    upstream=Path(os.environ["SERAPEUM_FHWA_DRAWING"])
    data=upstream.read_bytes()
    assert data.startswith(b"%PDF-")
    archive_only=os.environ.get("SERAPEUM_FHWA_DRAWING_VARIANT")=="ARCHIVE_2005_US"
    page_count=1 if archive_only else 2
    path=tmp_path/"FHWA-Standard-601-5.pdf"
    path.write_bytes(data)
    digest=hashlib.sha256(data).hexdigest()
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Public drawing sample",root=str(tmp_path))
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            manager.submit(IngestFileJob("fhwa-public","offline",str(path)))
            until(lambda: completed(db,1) if db.execute("SELECT COUNT(*) FROM pdf_pages WHERE file_version_id=?",(digest,)).fetchone()[0]>=page_count else None,timeout=120)
            manager.stop()
        def inspect(database):
            pages=database.execute("SELECT page_no,text_content FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(digest,)).fetchall()
            assert [row[0] for row in pages]==list(range(1,page_count+1))
            def compact(text):
                return re.sub(r"[^a-z0-9]","",text.lower())
            customary=compact(pages[0][1] or "")
            assert "cuyd" in customary and "millimeters" not in customary
            if archive_only:
                assert "uscustomarystandard" in customary and "62005" in customary
            else:
                metric=compact(pages[1][1] or "")
                assert "cuyd" not in metric and "millimeters" in metric
                assert "1050" in metric and "2100" in metric
            for page_no in range(1,page_count+1):
                info=build_file_inspector_payload(database,file_version_id=digest,page_no=page_no)
                assert info["file_version_id"]==digest
                assert f"Page {page_no}" in info["consolidated_review"]
                assert "VERIFIED_SHA256" in info["consolidated_review"]
                assert Path(info["archive_path"]).read_bytes()==data
            assert path.read_bytes()==data
            assert database.execute("SELECT COUNT(*) FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]==1
            assert database.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        inspect(db)
        db.close_all_connections()
        db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
        inspect(db)
        coverage="FHWA_ARCHIVE_US_ONLY page1=CUYD" if archive_only else "FHWA_DUAL_UNIT_SHEETS page1=CUYD page2=millimeters"
        print(coverage+" reopen=no_reimport SHA256="+digest,flush=True)
    finally:
        manager.stop()
        db.close_all_connections()
