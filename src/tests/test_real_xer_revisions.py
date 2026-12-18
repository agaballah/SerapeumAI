"""Actual XER file ingestion, source-revision isolation and raw retrieval."""
import hashlib
from pathlib import Path
from unittest.mock import patch
from src.application.jobs.ingest_file_job import IngestFileJob
from src.tests.test_p6_relation_fidelity import XER_WITH_PARALLEL_RELATIONS
from src.tests.test_model_independent_sync import create_manager,until,completed
from src.infra.persistence.database_manager import DatabaseManager
from src.engine.builders.schedule_builder import ScheduleBuilder
from src.tools.schedule_query_tool import ScheduleQueryTool


def test_xer_revisions_preserve_raw_records_relations_and_facts(tmp_path):
    path=tmp_path/"schedule.xer"
    content=XER_WITH_PARALLEL_RELATIONS
    path.write_text(content,encoding="latin-1")
    old=hashlib.sha256(path.read_bytes()).hexdigest()
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(tmp_path))
    manager=create_manager(db)
    def done(n):
        return completed(db,0) if db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status='SUCCESS'").fetchone()[0]==n else None
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            manager.submit(IngestFileJob("old","offline",str(path)))
            until(lambda:done(1))
            revised=content.replace("Successor","Revised successor").replace("2026-01-10","2026-01-20").replace("TK_Active\t8","TK_Active\t")
            path.write_text(revised,encoding="latin-1")
            new=hashlib.sha256(path.read_bytes()).hexdigest()
            assert new!=old
            manager.submit(IngestFileJob("new","offline",str(path)))
            until(lambda:done(2))
            manager.stop()
        old_rows=db.query_p6_evidence(old)
        new_rows=db.query_p6_evidence(new)
        assert len(old_rows)==len(new_rows)==2
        assert {r["file_version_id"] for r in db.query_p6_evidence()}=={new}
        assert old_rows[1]["name"]=="Successor" and new_rows[1]["name"]=="Revised successor"
        assert new_rows[1]["total_float"] is None
        assert db.query_p6_evidence(new,is_critical=False)==[]
        assert db.query_p6_evidence("unknown")==[]
        builder=ScheduleBuilder(db)
        before=builder.build("offline",old)
        after=builder.build("offline",new)
        assert not {f.fact_id for f in before}&{f.fact_id for f in after}
        assert len([f for f in before if f.fact_type=="schedule.logic"])==2
        assert len([f for f in after if f.fact_type=="schedule.logic"])==2
        assert not [f for f in after if f.fact_type.startswith("schedule.critical_path")]
        assert {r["file_version_id"] for r in db.query_p6_evidence(count_only=True)}=={new}
        response=ScheduleQueryTool(db).execute(count_only=True)
        assert new in response and old not in response and "2 |" in response
        for digest in (old,new):
            rel=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(digest,)).fetchone()[0]
            assert hashlib.sha256((Path(db.root_dir)/rel).read_bytes()).hexdigest()==digest
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert db.execute("PRAGMA foreign_key_check").fetchall()==[]
        print("XER actual versions: 2 activities and parallel links per revision, current-only retrieval, unknown float not classified, original hashes verified")
    finally:
        manager.stop()
        db.close_all_connections()
