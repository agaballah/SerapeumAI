"""Exercise the real persistent worker and queue; no local AI is installed."""
import hashlib
import json
import time
from unittest.mock import patch

import fitz
import pytest

from src.application.api.fact_api import FactQueryAPI
from src.application.jobs.analyze_doc_job import AnalyzeDocJob
from src.application.jobs.build_facts_job import BuildFactsJob
from src.application.jobs.extract_job import ExtractJob
from src.application.jobs.file_linker_job import FileLinkerJob
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.manager import JobManager, SmartScheduler
from src.infra.adapters.cancellation import CancellationError
from src.infra.persistence.database_manager import DatabaseManager


def make_pdf(path, area):
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((72,72), f"Scope includes generator room. Area is {area} square meters approx.", fontsize=11)
        page.insert_text((72,100), "Contractor shall consider approved vendor requirements as per Vendor Manual.", fontsize=10)
        doc.save(path)


def until(predicate, timeout=40):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        result=predicate()
        if result:
            return result
        time.sleep(0.1)
    pytest.fail("Worker did not reach the required persisted state")


def create_manager(db):
    manager=JobManager(db,"offline")
    manager.poll_interval=0.1
    for cls in (IngestFileJob, ExtractJob, FileLinkerJob, BuildFactsJob, AnalyzeDocJob):
        manager.register_handler(cls)
    return manager


def statuses(db):
    return [tuple(r) for r in db.execute("SELECT type_name,status,error_text,payload_json FROM job_queue").fetchall()]


def completed(db, deferred_count):
    rows=statuses(db)
    return rows if (sum(r[0]=="ANALYZE_DOC" and r[1]=="DEFERRED" for r in rows)==deferred_count
                    and not any(r[1] in ("PENDING","RUNNING") for r in rows)) else None


def test_real_worker_persists_and_searches_without_model(tmp_path):
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(tmp_path))
    file=tmp_path/"Scope.pdf"
    make_pdf(file,45)
    digest=hashlib.sha256(file.read_bytes()).hexdigest()
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), \
             patch("socket.socket.connect",side_effect=AssertionError("Network is forbidden")), \
             patch.object(AnalyzeDocJob,"run",side_effect=AssertionError("Model analysis must stay deferred")) as ai:
            manager.start()
            manager.submit(IngestFileJob("first","offline",str(file)))
            rows=until(lambda: completed(db,1))
            assert not any(r[1]=="FAILED" for r in rows),rows
            assert sum(r[0]=="BUILD_FACTS" for r in rows)==1
            ai.assert_not_called()
            pending=[r for r in rows if r[0]=="ANALYZE_DOC"][0]
            assert "Awaiting verified local model" in pending[2]
            assert json.loads(pending[3])["file_version_id"]==digest
            assert any("45 square meters" in r["text"] for r in db.search_doc_blocks("generator"))
            # EV540 retired regex semantic auto-validation; retain exact
            # raw source retrieval and structural facts, and hold an
            # unqualified written quantity rather than asserting its area.
            facts=FactQueryAPI(db).fact_list("document.area_approx","offline",digest)["facts"]
            assert facts==[]
            result=json.loads(db.execute("SELECT result_json FROM job_queue WHERE type_name='BUILD_FACTS' AND status='COMPLETED'").fetchone()[0])
            assert result["source_written_quantity_coverage"]["pages"][0]["status"]=="HOLD"
            assert result["document_statement_coverage"]["pages"][0]["status"]=="HOLD"
            assert result["fact_stage_binding"]["file_version_id"]==digest
            assert file.read_bytes()==(tmp_path/".serapeum"/db.execute("SELECT archive_relpath FROM file_versions").fetchone()[0]).read_bytes()
            manager.stop()
            assert completed(db,1)
            manager=create_manager(db)
            manager.start()
            manager.submit(IngestFileJob("again","offline",str(file)))
            rows=until(lambda: completed(db,1) if any(r[0]=="INGEST_FILE" and r[1]=="COMPLETED" and json.loads(r[3])["job_id"]=="again" for r in statuses(db)) else None)
            assert sum(r[0]=="EXTRACT" for r in rows)==1
            ai.assert_not_called()
            file.unlink()
            make_pdf(file,125)
            manager.submit(IngestFileJob("revision","offline",str(file)))
            rows=until(lambda: completed(db,2))
            assert not any(r[1]=="FAILED" for r in rows),rows
            assert any("125 square meters" in r["text"] for r in db.search_doc_blocks("generator"))
            assert not any("45 square meters" in r["text"] for r in db.search_doc_blocks("generator"))
            ai.assert_not_called()
            manager.stop()
        # Resume-selection eligibility, not model-output qualification.
        job=manager.queue.pick_next("offline",model_ready=True)
        assert isinstance(job,AnalyzeDocJob) and job.file_version_id==digest
        with patch("src.application.jobs.analyze_doc_job.LocalRuntimeSetupService") as runtime:
            with pytest.raises(CancellationError,match="superseded"):
                job.run({"db":db})
            runtime.assert_not_called()
        manager.queue.mark_cancelled(job.job_id,"superseded")
        next_job=manager.queue.pick_next("offline",model_ready=True)
        assert isinstance(next_job,AnalyzeDocJob) and next_job.file_version_id!=digest
        # A readiness loss is recoverable and does not require reimport.
        manager.queue.mark_deferred(next_job.job_id,"runtime unavailable")
        assert manager.queue.pick_next("offline",model_ready=False) is None
        assert manager.queue.pick_next("offline",model_ready=True).job_id==next_job.job_id
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        print("Verified real worker: native PDF -> archive -> text -> FTS -> facts, revision and deferred job persistence")
    finally:
        manager.stop()
        db.close_all_connections()


def test_cpu_extraction_is_not_blocked_by_missing_gpu():
    with patch("src.utils.hardware_utils.check_resource_availability",return_value=False) as resources:
        assert SmartScheduler().check_and_wait("EXTRACT")
        resources.assert_not_called()


def test_text_metadata_and_native_text_persist_in_worker(tmp_path):
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(tmp_path))
    file=tmp_path/"note.txt"
    content="Synthetic project note. Native plain text requires no model.\n"
    file.write_bytes(content.encode("utf-8"))
    digest=hashlib.sha256(file.read_bytes()).hexdigest()
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), \
             patch("socket.socket.connect",side_effect=AssertionError("Network is forbidden")):
            manager.start()
            manager.submit(IngestFileJob("text","offline",str(file)))
            rows=until(lambda: completed(db,0) if db.execute(
                "SELECT 1 FROM pdf_pages WHERE file_version_id=?", (digest,)).fetchone() else None)
            assert not any(r[1] in ("FAILED","CANCELLED") for r in rows), rows
            page=db.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?", (digest,)).fetchone()
            assert page[0]==content
            assert json.loads(page[1])["source_type"]=="text"
            assert file.read_bytes()==content.encode("utf-8")
    finally:
        manager.stop()
        db.close_all_connections()
