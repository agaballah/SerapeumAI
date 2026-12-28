from src.application.services.engineering_review_state import saved_review_currentness
"""Mounted XER schedule review of actual native archive revisions."""
import hashlib
import csv
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import pytest
from src.tests.test_engineering_document_workflow import run_ingest
from src.tests.test_p6_relation_fidelity import XER_WITH_PARALLEL_RELATIONS
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.extract_job import ExtractJob
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService
from src.application.services.engineering_context import set_engineering_context
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.engineering_schedule_workflow import review_schedule_workflow

def revise(db,path,text):
    path.write_text(text,encoding="latin-1")
    jobs=[];manager=SimpleNamespace(submit=jobs.append)
    IngestFileJob(uuid4().hex,"offline",str(path)).run({"db":db,"manager":manager})
    for job in list(jobs):
        if isinstance(job,ExtractJob):job.run({"db":db,"manager":manager})

def test_schedule_issue_register_and_stale_review(tmp_path):
    path=tmp_path/"Programme.xer"
    calendar="%T\tCALENDAR\n%F\tclndr_id\tclndr_name\n%R\tCAL1\tFive day\n"
    initial=XER_WITH_PARALLEL_RELATIONS+calendar
    path.write_text(initial,encoding="latin-1")
    old=hashlib.sha256(path.read_bytes()).hexdigest()
    db=run_ingest(tmp_path,[path])
    try:
        ctx=set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic fixture")
        c=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
        q="Compare latest and prior revisions of Programme.xer."
        held=run_mounted_chat_query(c,q)["engineering_work_run"]
        assert held["state"]=="HOLD" and "Prior revision unavailable" in held["reason"],held
        changes=initial.replace("2026-01-10","2026-01-20").replace("TK_Active\t8","TK_Active\t").replace("\tA1\tSS\t16","\tUNKNOWN\tSS\t16").replace("Five day","Six day")
        revise(db,path,changes)
        new=hashlib.sha256(path.read_bytes()).hexdigest()
        ar="قارن البرنامج الزمني مع الإصدار السابق"
        ordinary=run_mounted_chat_query(c,ar)
        assert ordinary["engineering_work_run"]["state"]=="PROPOSED",ordinary
        assert ordinary["task_interpretation"]["route"]=="U05"
        w=run_mounted_chat_query(c,q)["engineering_work_run"]
        assert w["state"]=="PROPOSED" and w["request_envelope"]["journey"]=="U05",w
        assert ordinary["engineering_work_run"]["result"]==w["result"]
        assert [r["source_sha256"] for r in w["inputs"]]==[old,new]
        issues=w["result"]["issues"]
        update=next(i for i in issues if i["kind"]=="ACTIVITY_CHANGED")
        assert update["location"]=="TASK A2" and update["after"]["target_end_date"]=="2026-01-20"
        assert update["before"]["total_float_hr_cnt"]=="8" and update["after"]["total_float_hr_cnt"] is None
        assert {"FLOAT_UNKNOWN","CALENDAR_UNRESOLVED","RELATION_COUNT_CHANGED","RELATION_UNRESOLVED","CALENDAR_RECORD_CHANGED"}<={i["kind"] for i in issues}
        assert not w["result"]["critical_path_computed"] and not w["can_govern_truth"] and not w["tool_results"]
        from src.application.services.engineering_dossier import export_engineering_dossier
        proposed=export_engineering_dossier(db,None,"offline",w["run_id"])
        assert proposed["status"]=="PROPOSED_REVIEW_ONLY"
        assert proposed==export_engineering_dossier(db,None,"offline",w["run_id"])
        with pytest.raises(ValueError,match="Review status changed"):
            export_engineering_dossier(db,None,"offline",w["run_id"],project_output="Deliverables")
        draft=export_engineering_dossier(db,None,"offline",w["run_id"],project_output="Working")
        assert draft["relative_path"].startswith("Working/")
        from_chat=run_mounted_chat_query(c,"Export latest engineering review as Word and Excel.")
        assert from_chat["artifact_receipt"]==draft
        draft_file=tmp_path/draft["relative_path"]/"dossier.json"
        draft_bytes=draft_file.read_bytes()

        assert saved_review_currentness(db,None,"offline",w["run_id"])["can_approve"]
        assert review_schedule_workflow(db,"offline",w["run_id"],"APPROVE","=Comparison only")["decision"]=="APPROVE"
        assert saved_review_currentness(db,None,"offline",w["run_id"])["can_save_deliverables"]
        with pytest.raises(ValueError,match="already recorded"):
            review_schedule_workflow(db,"offline",w["run_id"],"APPROVE","Duplicate review")
        reviewed=export_engineering_dossier(db,None,"offline",w["run_id"])
        with pytest.raises(ValueError,match="Review status changed"):
            export_engineering_dossier(db,None,"offline",w["run_id"],project_output="Working")
        delivery=export_engineering_dossier(db,None,"offline",w["run_id"],project_output="Deliverables")
        assert delivery["relative_path"].startswith("Deliverables/")
        assert delivery["sha256"]==reviewed["sha256"]
        from docx import Document
        from openpyxl import load_workbook
        deliver_folder=tmp_path/delivery["relative_path"]
        review_doc=Document(deliver_folder/"review.docx")
        assert "not certified" in review_doc.paragraphs[0].text.lower()
        assert any("2026-01-20" in cell.text for table in review_doc.tables for row in table.rows for cell in row.cells)
        review_book=load_workbook(deliver_folder/"review.xlsx")
        try:
            assert "Source evidence" in review_book.sheetnames
            assert any(c.value=="=Comparison only" and c.data_type=="s" for row in review_book["Review and lineage"] for c in row)
            assert not any(c.data_type=="f" for ws in review_book for row in ws for c in row)
        finally:review_book.close()
        x=deliver_folder/"review.xlsx";saved=x.read_bytes()
        x.write_bytes(b"deliberate corruption")
        with pytest.raises(ValueError,match="Office review document differs"):
            export_engineering_dossier(db,None,"offline",w["run_id"],project_output="Deliverables")
        x.write_bytes(saved)
        assert export_engineering_dossier(db,None,"offline",w["run_id"],project_output="Deliverables")==delivery
        assert draft_file.read_bytes()==draft_bytes
        assert path.read_bytes().decode("latin-1").splitlines()==changes.splitlines()

        assert reviewed["status"]=="STAGE_REVIEW_RECORDED_NOT_CERTIFIED" and reviewed["relative_path"]!=proposed["relative_path"]
        folder=Path(db.root_dir)/reviewed["relative_path"]
        raw=(folder/"dossier.json").read_bytes()
        packet=json.loads(raw)
        assert hashlib.sha256(raw).hexdigest()==reviewed["sha256"]["dossier.json"]
        assert packet["result"]==w["result"] and packet["sources"]==w["inputs"] and not packet["can_govern_truth"]
        with (folder/"dossier.csv").open(encoding="utf-8-sig",newline="") as f:
            assert ["review","reason","'=Comparison only"] in list(csv.reader(f))

        # Rejection and revision are explicit human outcomes; neither can be
        # exported as a current result. Fresh proposals are separate attempts.
        for decision in ("REJECT","REVISE"):
            denied=run_mounted_chat_query(c,q)["engineering_work_run"]
            assert denied["state"]=="PROPOSED" and denied["run_id"]!=w["run_id"]
            preliminary=export_engineering_dossier(db,None,"offline",denied["run_id"])
            historical=Path(db.root_dir)/preliminary["relative_path"]/"dossier.json"
            unchanged=historical.read_bytes()
            reason="Check the unverified native calendar"
            with pytest.raises(ValueError,match="decision and reason"):
                review_schedule_workflow(db,"offline",denied["run_id"],decision," ")
            review_schedule_workflow(db,"offline",denied["run_id"],decision,reason)
            state=saved_review_currentness(db,None,"offline",denied["run_id"])
            assert state["state"]=="HISTORICAL" and state["historical_decision"]==decision and not state["can_approve"]
            with pytest.raises(ValueError,match="new engineering request"):
                review_schedule_workflow(db,"offline",denied["run_id"],"APPROVE","Do not revive a rejected review")
            with pytest.raises(ValueError,match="Rejected or revision-requested"):
                export_engineering_dossier(db,None,"offline",denied["run_id"])
            assert historical.read_bytes()==unchanged
            assert tuple(db.execute("SELECT decision,note FROM engineering_work_reviews WHERE run_id=?",(denied["run_id"],)).fetchone())==(decision,reason)
            assert not json.loads(unchanged)["can_govern_truth"]

        pending=run_mounted_chat_query(c,q)["engineering_work_run"]
        assert pending["run_id"] not in (w["run_id"],denied["run_id"])
        assert export_engineering_dossier(db,None,"offline",pending["run_id"])["status"]=="PROPOSED_REVIEW_ONLY"
        with pytest.raises(ValueError,match="Exact mounted project"):
            export_engineering_dossier(db,None,"unrelated",pending["run_id"])
        revise(db,path,changes.replace("2026-01-20","2026-01-21"))
        old_state=saved_review_currentness(db,None,"offline",w["run_id"])
        assert old_state["state"]=="REVIEW_REQUIRED" and old_state["historical_decision"]=="APPROVE" and not old_state["can_export"]
        assert saved_review_currentness(db,None,"other",w["run_id"])["state"]=="REVIEW_REQUIRED"
        with pytest.raises(ValueError,match="revision changed"):
            review_schedule_workflow(db,"offline",pending["run_id"],"APPROVE","Stale")
        with pytest.raises(ValueError,match="Revision|revision"):
            export_engineering_dossier(db,None,"offline",w["run_id"])
        from src.application.services.engineering_schedule_workflow import revise_saved_schedule
        for invalid in (w["run_id"],pending["run_id"]):
            with pytest.raises(ValueError,match="saved request for revision"):
                revise_saved_schedule(db,None,"offline",invalid)
        with pytest.raises(ValueError,match="original project"):
            revise_saved_schedule(db,None,"other",denied["run_id"])
        parent_before=db.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(denied["run_id"],)).fetchone()[0]
        revised=revise_saved_schedule(db,None,"offline",denied["run_id"])["engineering_work_run"]
        assert revised["state"]=="PROPOSED" and revised["run_id"]!=denied["run_id"]
        link=revised["request_envelope"]["revision_of"]
        assert link["run_id"]==denied["run_id"] and link["reason"]=="Check the unverified native calendar"
        issue=next(i for i in revised["result"]["issues"] if i["kind"]=="ACTIVITY_CHANGED")
        assert issue["before"]["target_end_date"]=="2026-01-20" and issue["after"]["target_end_date"]=="2026-01-21"
        assert db.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(denied["run_id"],)).fetchone()[0]==parent_before
        child=export_engineering_dossier(db,None,"offline",revised["run_id"])
        assert json.loads((Path(db.root_dir)/child["relative_path"]/"dossier.json").read_bytes())["revision_of"]==link
        assert path.read_text(encoding="latin-1")==changes.replace("2026-01-20","2026-01-21")
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:db.close_all_connections()

def test_native_mspdi_revision_and_record_lineage(tmp_path):
    path=tmp_path/"Programme.xml"
    original='<Project xmlns="http://schemas.microsoft.com/project"><Name>Example</Name><Tasks><Task><UID>10</UID><Name>Demo</Name><Finish>2026-01-10T16:00:00</Finish><Duration>PT8H0M0S</Duration><TotalSlack>1200</TotalSlack><PredecessorLink><PredecessorUID>7</PredecessorUID><Type>1</Type></PredecessorLink></Task></Tasks></Project>'
    path.write_text(original,encoding="latin-1")
    db=run_ingest(tmp_path,[path])
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic XML")
        text=original.replace("2026-01-10","2026-01-15").replace("<TotalSlack>1200</TotalSlack>","")
        revise(db,path,text)
        c=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
        check=run_mounted_chat_query(c,"Review the current programme")["engineering_work_run"]
        assert check["state"]=="PROPOSED" and check["result"]["comparison_scope"]=="CURRENT_NATIVE_RELATION_PRESENCE",check
        # The incumbent EV342+ source-only route deliberately records
        # incomplete dependency endpoints without implying professional assessment.
        native=check["result"]["native_relation_presence"]
        assert native["task_count"]==1 and native["relationship_count"]==1
        assert native["professional_assessment"]=="NOT_ESTABLISHED" and not native["can_govern_truth"]
        assert not saved_review_currentness(db,None,"offline",check["run_id"])["can_approve"]
        assert {i["kind"] for i in check["result"]["issues"]}>={"FLOAT_UNKNOWN","RELATION_UNRESOLVED","CALENDAR_UNRESOLVED"}
        assert saved_review_currentness(db,None,"offline",check["run_id"])["can_export"]
        q="Compare latest and prior programme revisions of Programme.xml."
        w=run_mounted_chat_query(c,q)["engineering_work_run"]
        assert w["state"]=="PROPOSED" and w["result"]["comparison_scope"]=="SAME_LOGICAL_MSPDI_SOURCE_REVISIONS",w
        issues=w["result"]["issues"]
        changed=next(x for x in issues if x["kind"]=="ACTIVITY_CHANGED")
        assert changed["after"]["finish"]=="2026-01-15T16:00:00" and changed["before"]["total_slack_tenths_minute"]==1200
        assert {"FLOAT_UNKNOWN","RELATION_UNRESOLVED","CALENDAR_UNRESOLVED"}<={i["kind"] for i in issues}
        newer=w["inputs"][1]["file_version_id"]
        db.execute("DELETE FROM mspdi_records WHERE file_version_id=? AND record_kind='relation'",(newer,));db.commit()
        assert not saved_review_currentness(db,None,"offline",check["run_id"])["can_export"]
        held=run_mounted_chat_query(c,q)["engineering_work_run"]
        assert held["state"]=="HOLD" and "lineage" in held["reason"],held
    finally:db.close_all_connections()

def test_current_programme_review_without_prior_and_stale_output(tmp_path):
    path=tmp_path/"Programme.xer"
    initial=XER_WITH_PARALLEL_RELATIONS.replace("TK_Active\t8","TK_Active\t-8")+"%T\tCALENDAR\n%F\tclndr_id\tclndr_name\n%R\tCAL1\tFive day\n"
    path.write_text(initial,encoding="latin-1")
    db=run_ingest(tmp_path,[path])
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Current native review")
        c=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
        q="Review the current programme and tell me what needs attention"
        w=run_mounted_chat_query(c,q)["engineering_work_run"]
        assert w["state"]=="PROPOSED" and len(w["inputs"])==1,w
        assert w["result"]["comparison_scope"]=="CURRENT_XER"
        assert w["result"]["native_record_counts"]["activities"]==2
        assert any(i["kind"]=="NEGATIVE_RECORDED_FLOAT" and i["location"]=="TASK A2" and i["after"]["float_hours_raw"]=="-8" for i in w["result"]["issues"])
        assert not w["result"]["critical_path_computed"]
        ar=run_mounted_chat_query(c,"راجع البرنامج الزمني الحالي")
        assert ar["engineering_work_run"]["result"]==w["result"]
        for text in ("Review missing.xer schedule","Review the programme and calculate critical path","Do not review the programme"):
            assert run_mounted_chat_query(c,text)["mode"]=="refused"
        from src.application.services.engineering_dossier import export_engineering_dossier
        assert export_engineering_dossier(db,None,"offline",w["run_id"])["status"]=="PROPOSED_REVIEW_ONLY"
        assert saved_review_currentness(db,None,"offline",w["run_id"])["can_approve"]
        review_schedule_workflow(db,"offline",w["run_id"],"APPROVE","Recorded issues reviewed")
        revise(db,path,initial.replace("TK_Active\t-8","TK_Active\t8"))
        assert not saved_review_currentness(db,None,"offline",w["run_id"])["can_export"]
        newer=run_mounted_chat_query(c,q)["engineering_work_run"]
        assert newer["state"]=="PROPOSED"
        assert not any(i["kind"]=="NEGATIVE_RECORDED_FLOAT" for i in newer["result"]["issues"])
        assert newer["inputs"][0]["source_sha256"]!=w["inputs"][0]["source_sha256"]
    finally:db.close_all_connections()
