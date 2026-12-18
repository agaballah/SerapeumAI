"""Complete bounded engineering cycle: source, model proposal, tool, review, recovery."""
import json
import hashlib
from pathlib import Path
from types import SimpleNamespace
import pytest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.extract_job import ExtractJob
from src.application.services.engineering_quantity_workflow import review_quantity_workflow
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
    ref_id=StandardsDatabase(global_db.db_path).import_reference_document(str(ref),code="Synthetic quantity method",edition="2026",region="Test")["standard_id"]
    planner=Planner()
    controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=planner,rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
    query="Tender calculate room volume for plant room."
    try:
        missing=run_mounted_chat_query(controller,query)
        assert missing["mode"]=="refused" and planner.calls==0
        refs=ReferenceManager(db)
        chosen=refs.create_set("References",meta={"project_id":"offline"})
        refs.pin_standard("offline",chosen["id"],global_db,ref_id)
        response=run_mounted_chat_query(controller,query)
        work=response["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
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
            result=review_quantity_workflow(reopened,global_db,"offline",run,"APPROVE","Checked conceptual tender quantity")
            assert result["decision"]=="APPROVE" and not result["can_govern_truth"]
            assert reopened.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
            second=run_mounted_chat_query(controller,query)["engineering_work_run"]
            assert second["state"]=="PROPOSED"
            source.write_text("Plant room length: 5 m. width: 3000 mm. height: 2.5 m.",encoding="utf-8")
            jobs=[]
            IngestFileJob("changed","offline",str(source)).run({"db":reopened,"manager":SimpleNamespace(submit=jobs.append)})
            with pytest.raises(ValueError,match="Source revision changed"):
                review_quantity_workflow(reopened,global_db,"offline",second["run_id"],"APPROVE","Should not be accepted")
            for j in list(jobs):
                if isinstance(j,ExtractJob):
                    j.run({"db":reopened,"manager":SimpleNamespace(submit=jobs.append)})
            stale=run_mounted_chat_query(controller,query)["engineering_work_run"]
            assert stale["state"]=="HOLD" and not stale["result"]
            assert reopened.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            print("Quantity workflow: exact inputs, 3 unit tool calls + formula, 30 m3 provisional, saved audit, reopen and human stage approval, stale source refused")
        finally:
            reopened.close_all_connections()
    finally:
        db.close_all_connections()
        global_db.close_all_connections()
