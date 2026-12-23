"""Published Primavera P6 regression fixtures; originals are not vendored."""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.engineering_context import set_engineering_context
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.rag_service import RAGService
from src.tests.test_engineering_document_workflow import run_ingest
from src.tests.test_engineering_schedule_workflow import revise

# MPXJ public test fixtures, pinned upstream revision:
# https://github.com/joniles/mpxj/tree/f94c3de33bcbb7cb69bc3c18b7e93d418cc85c53/junit/data
PINNED = ("c5e982483752413f70960077a88d1cf89fe42220", "cee1d350703c6b825aebf2bee976b32a40adb24a")


def raw_fields(blob, table):
    """Independent tab-delimited oracle; do not reuse Serapeum's P6 parser."""
    current = None
    fields = []
    rows = []
    for line in blob.decode("latin-1").splitlines():
        marker, *data = line.split("\t")
        if marker == "%T":
            current = data[0]
            fields = []
        if current == table and marker == "%F":
            fields = data
        if current == table and marker == "%R":
            rows.append(dict(zip(fields, data)))
    return rows


def test_public_p6_schedule_options_change_is_not_lost(tmp_path):
    keys = ("SERAPEUM_P6_PUBLIC_BEFORE", "SERAPEUM_P6_PUBLIC_AFTER")
    if not all(os.environ.get(k) for k in keys):
        pytest.skip("Require pinned public XER fixture paths")
    versions = [Path(os.environ[k]).read_bytes() for k in keys]
    assert tuple(hashlib.sha1(b"blob "+str(len(v)).encode()+b"\0"+v).hexdigest() for v in versions) == PINNED
    digests = [hashlib.sha256(v).hexdigest() for v in versions]
    basis = "sched_calendar_on_relationship_lag"
    options = [raw_fields(v, "SCHEDOPTIONS")[0][basis] for v in versions]
    assert options == ["rcal_Predecessor", "rcal_Successor"]
    before_task, after_task = (raw_fields(v, "TASK")[0] for v in versions)
    for k in ("task_id","task_code","target_start_date","target_end_date","total_float_hr_cnt","clndr_id"):
        assert before_task[k] == after_task[k]
    assert after_task["task_id"] == "1338401" and after_task["total_float_hr_cnt"] == ""

    path = tmp_path / "Programme.xer"
    path.write_bytes(versions[0])
    # Preserve precise encoding and line endings, including Windows CRLF.
    with patch("socket.socket.connect", side_effect=AssertionError("Network forbidden during local comparison")):
        db = run_ingest(tmp_path, [path])
        try:
            set_engineering_context(db,"offline",role="Contractor",discipline="Arch",
                                    stage="TENDER",substage="Concept estimate",reason="Public P6 review only")
            controller = SimpleNamespace(active_project_id="offline",db=db,
                orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
            current=run_mounted_chat_query(controller,"Check the current programme for issues")["engineering_work_run"]
            assert current["state"]=="PROPOSED",current
            assert current["result"]["comparison_scope"]=="CURRENT_XER"
            assert current["result"]["native_record_counts"]=={"activities":len(raw_fields(versions[0],"TASK")),"relationships":len(raw_fields(versions[0],"TASKPRED")),"calendars":len(raw_fields(versions[0],"CALENDAR"))}
            assert current["inputs"][0]["source_sha256"]==digests[0]
            native_missing={r["task_id"] for r in raw_fields(versions[0],"TASK") if not r["total_float_hr_cnt"]}
            assert {i["location"].removeprefix("TASK ") for i in current["result"]["issues"] if i["kind"]=="FLOAT_UNKNOWN"}==native_missing
            from src.application.services.engineering_review_state import saved_review_currentness
            assert saved_review_currentness(db,None,"offline",current["run_id"])["can_approve"]
            using_bytes = Path.write_text
            def exact_write(self, text, *args, **kwargs):
                if self == path:
                    return self.write_bytes(text.encode("latin-1"))
                return using_bytes(self,text,*args,**kwargs)
            def ingest_exact(data):
                with patch.object(Path,"write_text",exact_write):
                    revise(db,path,data.decode("latin-1"))
                assert path.read_bytes()==data
            ingest_exact(versions[1])
            assert path.read_bytes() == versions[1]
            assert not saved_review_currentness(db,None,"offline",current["run_id"])["can_export"]
            result = run_mounted_chat_query(controller, "Compare latest and prior revisions of Programme.xer.")["engineering_work_run"]
            assert result["state"] == "PROPOSED", result
            assert result["result"]["programme_identity_basis"] == "MATCHING_NATIVE_GUID"
            assert [i["source_sha256"] for i in result["inputs"]] == digests
            issues = result["result"]["issues"]
            assert [i for i in issues if i["kind"] == "RELATION_LAG_CALENDAR_BASIS_CHANGED"] == [
                {"kind":"RELATION_LAG_CALENDAR_BASIS_CHANGED","location":"SCHEDOPTIONS "+basis,
                 "before":options[0],"after":options[1],"classification":"OBSERVED_NATIVE_CHANGE"}]
            assert not [i for i in issues if i["kind"] == "ACTIVITY_CHANGED"]
            assert any(i["kind"] == "FLOAT_UNKNOWN" and i["location"] == "TASK 1338401" for i in issues)
            assert result["result"]["critical_path_computed"] is False and result["can_govern_truth"] is False
            for digest, original in zip(digests,versions):
                row=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(digest,)).fetchone()
                assert (Path(db.root_dir)/row[0]).read_bytes() == original
            # Controlled negatives derived from the public samples: keep
            # the same filename and native numeric ID, change only its GUID.
            query = "Compare latest and prior revisions of Programme.xer."
            project=raw_fields(versions[1],"PROJECT")[0]
            guid=project["guid"].encode("ascii")
            assert raw_fields(versions[0],"PROJECT")[0]["guid"] == project["guid"]
            assert versions[1].count(guid)==1
            for different in (b"OtherProgrammeGUID",b""):
                changed=versions[1].replace(guid,different,1)
                native=raw_fields(changed,"PROJECT")[0]
                assert native["proj_id"]==project["proj_id"]
                ingest_exact(changed)
                refused=run_mounted_chat_query(controller,query)["engineering_work_run"]
                assert refused["state"]=="HOLD" and refused["result"] is None, refused
                assert "project GUID" in refused["reason"] and not refused["can_govern_truth"]
                assert not db.execute("SELECT 1 FROM engineering_work_reviews WHERE run_id=?",(refused["run_id"],)).fetchone()
            assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
        finally:
            db.close_all_connections()
