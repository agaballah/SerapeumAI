"""Mounted request, metrics, feedback and privacy-safe export with actual SQLite."""
import json
import zipfile
from types import SimpleNamespace

import pytest
from src.infra.persistence.database_manager import DatabaseManager
from src.infra.telemetry.metrics_collector import MetricsCollector
from src.infra.telemetry.trial_events import record_event
from src.application.services.project_readiness import ProjectIntakeReadiness,SourceIntakeState
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.trial_diagnostics import export_report,build_report


def test_actual_mounted_greeting_feedback_and_metrics_survive_reopen(tmp_path):
    root=tmp_path/"PRIVATE_CLIENT"
    root.mkdir()
    db=DatabaseManager(str(root),project_id="secret-project")
    ctl=SimpleNamespace(active_project_id="secret-project",db=db,orchestrator=None)
    try:
        res=run_mounted_chat_query(ctl,"Hi")
        assert res["mode"]=="informational"
        rid=res["trial_request_id"]
        assert record_event(db,"secret-project","feedback","needs_work",request_id=rid)
        assert not record_event(db,"secret-project","feedback","helpful",request_id=rid)
        metric=MetricsCollector(db)
        metric.record_latency("agent_layout",1.25,{"private":"secret-token"})
        assert not metric.metrics_buffer
        with pytest.raises(ValueError):
            record_event(db,"foreign-project","feedback","helpful",request_id=rid)
    finally:
        db.close_all_connections()
    db=DatabaseManager(str(root),project_id="secret-project")
    try:
        readiness=ProjectIntakeReadiness(True,(SourceIntakeState(str(root/"secret-drawing.dwg"),"partial"),
                       SourceIntakeState(str(root/"secret-scope.pdf"),"extracted",1,2)))
        dst=tmp_path/"report.zip"
        report=export_report(db,"secret-project",readiness,dst)
        assert report["intake"]["counts"]=={"partial":1,"extracted":1}
        assert report["intake"]["coverage_accuracy"].startswith("unknown")
        assert report["event_count"]==4
        assert report["database_quick_check"]=="ok"
        with zipfile.ZipFile(dst) as z:
            raw=z.read("diagnostics.json").decode()+z.read("summary.txt").decode()
            assert set(z.namelist())=={"diagnostics.json","summary.txt"}
            for secret in ("PRIVATE_CLIENT","secret-project","secret-drawing","secret-scope","secret-token",rid):
                assert secret not in raw
            assert json.loads(z.read("diagnostics.json"))==report
        before=dst.read_bytes()
        with pytest.raises(FileExistsError):
            export_report(db,"secret-project",readiness,dst)
        assert dst.read_bytes()==before
        with pytest.raises(ValueError):
            build_report(db,"foreign-project",None)
    finally:
        db.close_all_connections()


def test_failed_metrics_write_does_not_clear_buffer(tmp_path):
    root=tmp_path/"project"
    root.mkdir()
    db=DatabaseManager(str(root),project_id="p")
    try:
        collector=MetricsCollector(db)
        # Simulate a failed persistence operation, then restore the table.
        db.execute("ALTER TABLE trial_diagnostic_events RENAME TO dropped_temporarily")
        db.commit()
        collector.record_latency("agent_layout",2)
        assert len(collector.metrics_buffer)==1
        db.execute("ALTER TABLE dropped_temporarily RENAME TO trial_diagnostic_events")
        db.commit()
        assert collector.flush()==1
        assert not collector.metrics_buffer
        assert build_report(db,"p",None)["event_count"]==1
    finally:
        db.close_all_connections()


def test_resource_snapshot_uses_only_safe_metrics(tmp_path):
    from src.infra.telemetry.trial_events import sample_resources
    root=tmp_path/"project"
    root.mkdir()
    db=DatabaseManager(str(root),project_id="p")
    try:
        sample_resources(db,"p")
        report=build_report(db,"p",None)
        assert report["sampled_resource_maxima"]["app_tree_rss_bytes"]>0
        assert report["sampled_resource_maxima"]["app_tree_process_count"]>=1
        assert 0<=report["sampled_resource_maxima"]["system_memory_percent"]<=100
    finally:
        db.close_all_connections()


def test_intake_report_uses_current_extraction_not_raw_source(tmp_path):
    from src.tests.test_real_legacy_office import run_ingest
    source=tmp_path/"CONFIDENTIAL_SCOPE.txt"
    source.write_text("PRIVATE_CLIENT_MARKER",encoding="utf-8")
    db=run_ingest(tmp_path,[source])
    try:
        readiness=ProjectIntakeReadiness(True,(SourceIntakeState(str(source),"extracted"),))
        report=build_report(db,"offline",readiness)
        row=report["intake"]["files"][0]
        assert row["format"]==".txt"
        assert row["state"]=="extracted"
        assert row["record_count"]>0 and row["reader"]=="text"
        assert "CONFIDENTIAL_SCOPE" not in json.dumps(report)
        assert "PRIVATE_CLIENT_MARKER" not in json.dumps(report)
    finally:
        db.close_all_connections()


def test_export_distinguishes_fact_progress_and_document_holds(tmp_path,monkeypatch):
    from src.tests.test_real_legacy_office import run_ingest
    from src.application.services.project_readiness import read_intake_readiness
    from src.infra.persistence.original_archive import sha256_file
    # These are deliberate hold controls, not a native DOC accuracy benchmark.
    root=tmp_path/"PRIVATE_PROJECT"
    root.mkdir()
    source=root/"SECRET_DOCUMENT.txt";source.write_text("PRIVATE_SCOPE 42 m",encoding="utf-8")
    legacy=root/"SECRET_BINARY.doc";legacy.write_bytes(b"private legacy document hold control")
    monkeypatch.setattr("src.engine.extractors.legacy_office.executable",lambda:None)
    db=run_ingest(root,[source,legacy])
    try:
        inventory={str(f):sha256_file(f) for f in (source,legacy)}
        actual=read_intake_readiness(db,"offline",inventory,enumerated=True)
        assert actual.chat_ready
        report=build_report(db,"offline",actual,assistant_status="RUNTIME_UNREACHABLE")
        assert report["project_chat_mode"]=="READY" and report["local_assistant_status"]=="RUNTIME_UNREACHABLE"
        rows={r["format"]:r for r in report["intake"]["files"]}
        assert rows[".doc"]["reader"]=="word" and rows[".doc"]["extraction_status"]=="PARTIAL"
        assert rows[".doc"]["legacy_status"]=="HOLD_UNAVAILABLE" and "legacy_conversion" in rows[".doc"]["hold_categories"]
        assert rows[".txt"]["reader"]=="text"
        assert rows[".txt"]["reader_boundaries"]["document_reader_process_boundary"] in {"DEVELOPMENT_PROCESS_ONLY","WINDOWS_APPCONTAINER"}
        # Reproduce pending and failed downstream fact-build states without
        # pretending the already successful extraction was rerun or failed.
        for state,expected,mode in (("PENDING","building_facts","WAITING"),("FAILED","fact_review_required","REVIEW_ONLY")):
            db.execute("UPDATE job_queue SET status=? WHERE type_name='BUILD_FACTS'",(state,))
            db.commit()
            current=read_intake_readiness(db,"offline",inventory,enumerated=True)
            out=build_report(db,"offline",current,assistant_status="PRIVATE_STATUS")
            assert out["local_assistant_status"]=="other" and out["project_chat_mode"]==mode
            assert out["intake"]["counts"]=={expected:1,"partial":1}
            text=json.dumps(out)
            assert all(secret not in text for secret in ("PRIVATE_PROJECT","SECRET_DOCUMENT","SECRET_BINARY","PRIVATE_SCOPE","PRIVATE_STATUS"))
    finally:
        db.close_all_connections()
