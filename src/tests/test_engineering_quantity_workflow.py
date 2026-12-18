"""Complete bounded engineering cycle: source, model proposal, tool, review, recovery."""
import json
import hashlib
from pathlib import Path
from types import SimpleNamespace
import pytest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.extract_job import ExtractJob
from src.application.services.engineering_quantity_workflow import review_quantity_workflow
from src.application.services.engineering_context import set_engineering_context,get_engineering_context
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService
from src.infra.persistence.database_manager import DatabaseManager
from src.compliance.standards_db import StandardsDatabase
from src.reference_service.reference_manager import ReferenceManager
from src.tests.test_real_legacy_office import run_ingest


class Planner:
    def __init__(self): self.calls=0
    def chat_json(self,*,user,**kwargs):
        self.calls+=1
        data=json.loads(user)
        return {"formula_id":"room_volume","reference":1,"reference_quote":"Room volume = length times width times height.",
            "inputs":{name:next((key for key,item in data["input_choices"][name].items() if item["quote"]==quote),"INVALID")
                       for name,quote in (("length","length: 4 m"),("width","width: 3000 mm"),("height","height: 2.5 m"))}}


def test_tool_calculation_pending_human_review_and_recovery(tmp_path):
    source=tmp_path/"plant_room.txt"
    source.write_text("Plant room length: 4 m. width: 3000 mm. height: 2.5 m.",encoding="utf-8")
    db=run_ingest(tmp_path,[source])
    global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    ref=tmp_path/"rule.txt"
    ref.write_text("Room volume = length times width times height. Synthetic test reference.",encoding="utf-8")
    ref_id=StandardsDatabase(global_db.db_path).import_reference_document(str(ref),code="Synthetic quantity method",edition="2026",region="Test",publisher="Synthetic issuer",source_type="TECHNIQUE",share_confirmed=True)["standard_id"]
    planner=Planner()
    controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=planner,rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
    query="Tender calculate room volume for plant room."
    try:
        missing=run_mounted_chat_query(controller,query)
        assert missing["mode"]=="refused" and planner.calls==0
        assert "Configure Engineering context" in missing["engineering_work_run"]["reason"]
        ctx=set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic fixture")
        missing=run_mounted_chat_query(controller,query)
        assert "selected reference" in missing["engineering_work_run"]["reason"] and planner.calls==0
        refs=ReferenceManager(db)
        chosen=refs.create_set("References",meta={"project_id":"offline"})
        refs.pin_standard("offline",chosen["id"],global_db,ref_id)
        conflict=run_mounted_chat_query(controller,"Construction calculate room volume for plant room.")
        assert conflict["engineering_work_run"]["state"]=="HOLD" and planner.calls==0
        response=run_mounted_chat_query(controller,query)
        work=response["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        assert work["engineering_context"]==ctx
        assert work["result"]["computed_result"]=="30" and work["can_govern_truth"] is False
        assert len(work["tool_results"])==len(work["audit_events"])==4
        assert all(t["audit_accepted"] for t in work["tool_results"])
        assert len(work["inputs"])==3 and work["references"][0]["method_quote"]
        run=work["run_id"]
        assert db.execute("SELECT COUNT(*) FROM engineering_work_reviews").fetchone()[0]==0
        assert db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
        db.close_all_connections()
        reopened=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
        controller.db=reopened
        controller.orchestrator=AgentOrchestrator(db=reopened,llm=planner,rag=RAGService(reopened,global_db),global_db=global_db)
        try:
            persisted=json.loads(reopened.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(run,)).fetchone()[0])
            assert persisted==work
            assert get_engineering_context(reopened,"offline")==ctx
            result=review_quantity_workflow(reopened,global_db,"offline",run,"APPROVE","Checked conceptual tender quantity")
            assert result["decision"]=="APPROVE" and not result["can_govern_truth"]
            assert reopened.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
            second=run_mounted_chat_query(controller,query)["engineering_work_run"]
            assert second["state"]=="PROPOSED"
            newer=set_engineering_context(reopened,"offline",role="Contractor",discipline="Arch",stage="DESIGN",substage="30 percent design",reason="Synthetic stage change")
            assert newer["revision"]==2
            with pytest.raises(ValueError,match="Engineering context changed"):
                review_quantity_workflow(reopened,global_db,"offline",second["run_id"],"APPROVE","Should not be accepted")
            new_query="Calculate room volume for plant room."
            second=run_mounted_chat_query(controller,new_query)["engineering_work_run"]
            assert second["state"]=="PROPOSED" and second["engineering_context"]==newer
            source.write_text("Plant room length: 5 m. width: 3000 mm. height: 2.5 m.",encoding="utf-8")
            jobs=[]
            IngestFileJob("changed","offline",str(source)).run({"db":reopened,"manager":SimpleNamespace(submit=jobs.append)})
            with pytest.raises(ValueError,match="Source revision changed"):
                review_quantity_workflow(reopened,global_db,"offline",second["run_id"],"APPROVE","Should not be accepted")
            for j in list(jobs):
                if isinstance(j,ExtractJob):
                    j.run({"db":reopened,"manager":SimpleNamespace(submit=jobs.append)})
            stale=run_mounted_chat_query(controller,new_query)["engineering_work_run"]
            assert stale["state"]=="HOLD" and not stale["result"]
            assert reopened.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            print("Quantity workflow: exact inputs, 3 unit tool calls + formula, 30 m3 provisional, saved audit, reopen and human stage approval, stale source refused")
        finally:
            reopened.close_all_connections()
    finally:
        db.close_all_connections()
        global_db.close_all_connections()


def test_context_is_explicit_versioned_and_project_isolated(tmp_path):
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="p")
    db.upsert_project(project_id="p",name="P",root=str(tmp_path))
    try:
        assert get_engineering_context(db,"p") is None
        with pytest.raises(ValueError,match="project mismatch"):
            get_engineering_context(db,"other")
        with pytest.raises(ValueError,match="Explicit supported"):
            set_engineering_context(db,"p",role="Select...",discipline="Arch",stage="TENDER",substage="Concept",reason="Test")
        one=set_engineering_context(db,"p",role="Owner",discipline="Arch",stage="TENDER",substage="Concept",reason="Test")
        same=set_engineering_context(db,"p",role="Owner",discipline="Arch",stage="TENDER",substage="Concept",reason="Same")
        assert same==one
        two=set_engineering_context(db,"p",role="Technical Consultant",discipline="Str",stage="DESIGN",substage="Detail",reason="Change")
        assert two["revision"]==2 and two["context_id"]!=one["context_id"]
        rows=db.execute("SELECT role,revision FROM engineering_project_contexts WHERE project_id=? ORDER BY revision",("p",)).fetchall()
        assert [tuple(row) for row in rows]==[("Owner",1),("Technical Consultant",2)]
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:
        db.close_all_connections()


def test_review_payload_survives_verified_project_backup_restore(tmp_path):
    from src.application.services.project_backup import create_backup, restore_backup
    from src.infra.persistence.database_manager import DatabaseManager
    root=tmp_path/"personal"
    root.mkdir()
    dest=tmp_path/"backups"
    dest.mkdir()
    source=root/"plant_room.txt"
    source.write_text("Plant room length: 4 m. width: 3000 mm. height: 2.5 m.",encoding="utf-8")
    db=run_ingest(root,[source])
    global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    ref=tmp_path/"rule.txt"
    ref.write_text("Room volume = length times width times height. Synthetic test reference.",encoding="utf-8")
    try:
        ref_id=StandardsDatabase(global_db.db_path).import_reference_document(str(ref),code="Synthetic quantity method",edition="2026",region="Test",publisher="Synthetic issuer",source_type="TECHNIQUE",share_confirmed=True)["standard_id"]
        ctx=set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Recovery fixture")
        refs=ReferenceManager(db)
        selected=refs.create_set("References",meta={"project_id":"offline"})
        refs.pin_standard("offline",selected["id"],global_db,ref_id)
        controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=Planner(),rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
        work=run_mounted_chat_query(controller,"Tender calculate room volume for plant room.")["engineering_work_run"]
        assert work["result"]["computed_result"]=="30"
        run=work["run_id"]
        review=review_quantity_workflow(db,global_db,"offline",run,"APPROVE","Checked conceptual tender quantity")
        assert review["decision"]=="APPROVE"
        payload=db.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(run,)).fetchone()[0]
        receipt=tuple(db.execute("SELECT decision,note,created_at FROM engineering_work_reviews WHERE run_id=?",(run,)).fetchone())
        db_path=db.db_path
        db.close_all_connections()
        backup=create_backup(root,db_path,dest)
        from src.tests.test_model_independent_sync import until
        def displace():
            try:
                root.rename(tmp_path/"displaced")
                return True
            except PermissionError:
                return False
        until(displace,20)
        restore_backup(backup,root)
        restored=DatabaseManager(str(root/".serapeum"),project_id="offline")
        try:
            assert restored.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(run,)).fetchone()[0]==payload
            assert tuple(restored.execute("SELECT decision,note,created_at FROM engineering_work_reviews WHERE run_id=?",(run,)).fetchone())==receipt
            assert get_engineering_context(restored,"offline")==ctx
            assert ReferenceManager(restored).get_active("offline")["id"]==selected["id"]
            assert source.read_text()=="Plant room length: 4 m. width: 3000 mm. height: 2.5 m."
            print("Verified real persisted quantity work payload, review receipt, context and reference selection after project backup and restore")
        finally:
            restored.close_all_connections()
    finally:
        db.close_all_connections()
        global_db.close_all_connections()
