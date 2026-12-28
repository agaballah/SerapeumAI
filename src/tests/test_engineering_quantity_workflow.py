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
from src.application.services.engineering_review_state import saved_review_currentness
from src.compliance.standards_db import StandardsDatabase
from src.reference_service.reference_manager import ReferenceManager
from src.tests.test_real_legacy_office import run_ingest


class Planner:
    def __init__(self): self.calls=0
    def chat_json(self,*,user,**kwargs):
        self.calls+=1
        data=json.loads(user)
        schema=kwargs["schema"]
        assert kwargs["enforce_transport_schema"] and not schema["additionalProperties"]
        assert set(schema["required"])=={"formula_id","reference","reference_quote","inputs"}
        assert schema["properties"]["formula_id"]["enum"]==["room_volume"]
        assert schema["properties"]["reference"]["enum"][0]==0
        fields=schema["properties"]["inputs"]
        assert "required" not in fields and not fields["additionalProperties"]
        assert all(fields["properties"][name]["enum"]==list(tokens) for name,tokens in data["input_choices"].items())
        method_ref=next((item["reference"] for item in data["selected_reference"] if "Room volume = length times width times height." in item["text"]),1)
        return {"formula_id":"room_volume","reference":method_ref,"reference_quote":"Room volume = length times width times height.",
            "inputs":{name:next((key for key,item in data["input_choices"][name].items() if item["quote"]==quote),"INVALID")
                       for name,quote in (("length","length: 4 m"),("width","width: 3000 mm"),("height","height: 2.5 m"))}}


def test_tool_calculation_pending_human_review_and_recovery(tmp_path,monkeypatch):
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
        from threading import Event
        cancel=Event()
        stages=[]
        def progress(run,stage):
            stages.append((run,stage))
            if stage=="EVIDENCE_BOUND":cancel.set()
        stopped=run_mounted_chat_query(controller,query,cancel=cancel,progress=progress)["engineering_work_run"]
        assert stopped["state"]=="HOLD" and stopped["result"] is None
        assert not stopped["can_govern_truth"] and not stopped["request_envelope"]["attempts"]
        assert [s for _,s in stages]==["RECEIVED","CONTEXT_RESOLVED","METHOD_SELECTED","EVIDENCE_BOUND"]
        assert {r for r,_ in stages}=={stopped["run_id"]}
        assert stopped["request_envelope"]["classification"]=="CANCELLED_BY_OPERATOR"
        assert db.execute("SELECT state FROM engineering_work_runs WHERE run_id=?",(stopped["run_id"],)).fetchone()[0]=="HOLD"
        response=run_mounted_chat_query(controller,query)
        work=response["engineering_work_run"]
        assert work["run_id"]!=stopped["run_id"]

        # Stop after one genuinely completed conversion, then explicitly
        # continue it using its durable audit receipt, not a model or replay.
        from src.application.services import engineering_request as req
        from src.application.services.engineering_quantity_workflow import continue_cancelled_quantity
        after_first=Event()
        real_execute=req.execute_tool_with_audit
        seen=[]
        def audited(request,**kwargs):
            receipt=real_execute(request,**kwargs)
            seen.append(request.tool_id)
            if len(seen)==1:after_first.set()
            return receipt
        with monkeypatch.context() as m:
            m.setattr(req,"execute_tool_with_audit",audited)
            part=run_mounted_chat_query(controller,query,cancel=after_first)["engineering_work_run"]
            assert part["state"]=="HOLD" and seen==["unit_conversion.local"]
            assert len(part["request_envelope"]["attempts"])==1
            calls=planner.calls
            child=continue_cancelled_quantity(db,global_db,"offline",part["run_id"])["engineering_work_run"]
            assert child["state"]=="PROPOSED" and child["result"]["computed_result"]=="30",child
            assert child["request_envelope"]["continuation_of"]["run_id"]==part["run_id"]
            assert child["request_envelope"]["continuation_of"]["completed_fields"]==["length"]
            assert len(child["request_envelope"]["attempts"])==3 and len(child["tool_results"])==4
            assert seen==["unit_conversion.local"]*3+["quantity_formula.local"] and planner.calls==calls
            assert (db.execute("SELECT state FROM engineering_work_runs WHERE run_id=?",(part["run_id"],)).fetchone()[0])=="HOLD"
            with pytest.raises(ValueError,match="already has a continuation"):
                continue_cancelled_quantity(db,global_db,"offline",part["run_id"])
            assert len(seen)==4
        assert work["state"]=="PROPOSED",work
        assert work["engineering_context"]==ctx
        assert work["result"]["computed_result"]=="30" and work["can_govern_truth"] is False
        assert len(work["tool_results"])==len(work["audit_events"])==4
        assert all(t["audit_accepted"] for t in work["tool_results"])
        assert len(work["inputs"])==3 and work["references"][0]["method_quote"]
        envelope=work["request_envelope"]
        assert [event["stage"] for event in envelope["transitions"]]==["RECEIVED","CONTEXT_RESOLVED","METHOD_SELECTED","EVIDENCE_BOUND","EXECUTING","CHECKED","PROPOSED"]
        assert envelope["classification"]=="PROVISIONAL_CALCULATION" and not envelope["can_govern_truth"]
        assert envelope["method_authority"]=="HOLD" and envelope["authority_holds"]
        assert all(attempt["status"]=="SUCCEEDED" for attempt in envelope["attempts"])
        assert len(envelope["attempts"])==4 and all(x["block_id"] for x in work["inputs"])
        assert {x["check"]:x["status"] for x in envelope["checks"]}=={"exact_current_source_and_reference":"PASS","independent_unit_and_quantity_arithmetic":"PASS","method_applicability":"REVIEW_ONLY"}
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
            assert saved_review_currentness(reopened,global_db,"offline",run)["can_approve"]
            result=review_quantity_workflow(reopened,global_db,"offline",run,"APPROVE","Checked conceptual tender quantity")
            assert saved_review_currentness(reopened,global_db,"offline",run)["can_save_deliverables"]
            assert result["decision"]=="APPROVE" and not result["can_govern_truth"]
            from src.tests.review_decision_contract import assert_decisions
            assert_decisions(reopened,global_db,run,lambda:run_mounted_chat_query(controller,query)["engineering_work_run"],
                 lambda rid,decision,note:review_quantity_workflow(reopened,global_db,"offline",rid,decision,note))
            assert reopened.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
            # A second current source introduces a competing dimension without
            # modifying the original selected source.
            from src.tests.test_engineering_document_workflow import replace
            other=tmp_path/"separate_scope.txt"
            replace(reopened,other,"Plant room length: 6 m. width: 3000 mm. height: 2.5 m.")
            conflict=saved_review_currentness(reopened,global_db,"offline",run)
            assert conflict["state"]=="REVIEW_REQUIRED" and "Conflicting" in conflict["reason"]
            assert conflict["historical_decision"]=="APPROVE"
            replace(reopened,other,"Plant room note: coordinate with existing schedule.")
            assert saved_review_currentness(reopened,global_db,"offline",run)["can_save_deliverables"]
            second=run_mounted_chat_query(controller,query)["engineering_work_run"]
            assert second["state"]=="PROPOSED"
            newer=set_engineering_context(reopened,"offline",role="Contractor",discipline="Arch",stage="DESIGN",substage="30 percent design",reason="Synthetic stage change")
            assert newer["revision"]==2
            state=saved_review_currentness(reopened,global_db,"offline",run)
            assert state["state"]=="REVIEW_REQUIRED" and state["historical_decision"]=="APPROVE" and not state["can_export"]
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


def test_u03_bound_method_runs_deterministic_calculator_review_only(tmp_path):
    """Bound U03 path proves source/method lineage without certification."""
    source=tmp_path/"plant_room.txt"
    source.write_text("Plant room length: 4 m. width: 3000 mm. height: 2.5 m.",encoding="utf-8")
    db=run_ingest(tmp_path,[source])
    global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="U03 bound method fixture")
    method=tmp_path/"fp24-method.txt"
    method.write_text("Room volume = length times width times height. Synthetic U03 method fixture.",encoding="utf-8")
    imported=StandardsDatabase(global_db.db_path).import_reference_document(str(method),code="SYNTH-U03",edition="fixture-2026",region="Test",publisher="Synthetic test authority",source_type="PRACTICE",share_confirmed=True)
    governing_file=tmp_path/"governing.txt"; governing_file.write_text("Synthetic governing requirement for the project item.",encoding="utf-8")
    governing=StandardsDatabase(global_db.db_path).import_reference_document(str(governing_file),code="SYNTH-GOV",edition="fixture-2026",region="Test",publisher="Synthetic governing authority",source_type="TECHNIQUE",share_confirmed=True)
    ethics_file=tmp_path/"ethics.txt"; ethics_file.write_text("Disposable ethics policy fixture.",encoding="utf-8")
    ethics=StandardsDatabase(global_db.db_path).import_reference_document(str(ethics_file),code="ETHICS",edition="2026",region="Test",publisher="Synthetic issuer",source_type="ETHICS",share_confirmed=True)
    refs=ReferenceManager(db); chosen=refs.create_set("References",meta={"project_id":"offline"})
    refs.pin_standard("offline",chosen["id"],global_db,imported["standard_id"])
    refs.pin_standard("offline",chosen["id"],global_db,governing["standard_id"])
    refs.pin_standard("offline",chosen["id"],global_db,ethics["standard_id"])
    loc=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(imported["standard_id"],)).fetchone()[0]
    from src.application.services.procedure_catalog import adopt,status as procedure_status
    assert procedure_status(db,global_db,"offline","U03",include_policies=False)["state"]=="HOLD"
    ethics_loc=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(ethics["standard_id"],)).fetchone()[0]
    governing_loc=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(governing["standard_id"],)).fetchone()[0]
    adopt(db,global_db,"offline","ETHICS",ethics["standard_id"],ethics_loc,reason="Disposable ethics fixture",confirmed=True)
    adopt(db,global_db,"offline","PRACTICE",imported["standard_id"],loc,reason="Disposable practice fixture",confirmed=True)
    adopt(db,global_db,"offline","U03",imported["standard_id"],loc,reason="Disposable review-only method gate",confirmed=True)
    planner=Planner()
    controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=planner,rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
    try:
        work=run_mounted_chat_query(controller,"Tender calculate room volume for plant room.",governing_reference={"standard_id":governing["standard_id"],"path":governing_loc})["engineering_work_run"]
        assert work["state"]=="PROPOSED" and work["result"]["computed_result"]=="30"
        assert work["request_envelope"]["method_authority"]=="BOUND_REVIEW_ONLY"
        assert work["can_govern_truth"] is False
        assert work["references"][0]["edition"]=="fixture-2026"
        assert set(work["reference_roles"])=={"governing","method"}
        assert work["reference_roles"]["governing"]["standard_id"]==governing["standard_id"]
        assert work["reference_roles"]["method"]["standard_id"]==imported["standard_id"]
        assert {x["tool_id"] for x in work["request_envelope"]["attempts"]}=={"unit_conversion.local","quantity_formula.local"}
        # The calculator is independently checked, but no facts or approval are emitted.
        assert db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
        print("U03_BOUND_METHOD: selected synthetic fixture -> deterministic 30 m³, review-only/non-certifiable")
        stale_governing=run_mounted_chat_query(controller,"Tender calculate room volume for plant room.",governing_reference={"standard_id":governing["standard_id"],"path":"missing-locator"})["engineering_work_run"]
        assert stale_governing["state"]=="HOLD" and stale_governing["result"] is None and stale_governing["can_govern_truth"] is False
        newer=tmp_path/"synthetic-newer.txt"; newer.write_text("Room volume = length times width times height. Synthetic revised fixture.",encoding="utf-8")
        newer_id=StandardsDatabase(global_db.db_path).import_reference_document(str(newer),code="SYNTH-U03",edition="fixture-2027",region="Test",publisher="Synthetic test authority",source_type="PRACTICE",share_confirmed=True)["standard_id"]
        refs.pin_standard("offline",chosen["id"],global_db,newer_id)
        stale_method=run_mounted_chat_query(controller,"Tender calculate room volume for plant room.",governing_reference={"standard_id":governing["standard_id"],"path":governing_loc})["engineering_work_run"]
        assert stale_method["can_govern_truth"] is False
        assert stale_method["state"]=="HOLD" and stale_method["result"] is None
        assert db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
        print("U03_STALE_ROLES: governing and method failures held independently; no approved facts")
        # Expanded AECO context requires an explicitly rebound method, not
        # a silent reuse of a tender selection or construction classification.
        old_binding=db.execute("SELECT catalog_sha256 FROM engineering_procedure_bindings WHERE target='U03' ORDER BY revision LIMIT 1").fetchone()[0]
        om=set_engineering_context(db,"offline",role="Facility Operator",discipline="Facilities / O&M",
            stage="OPERATIONS_MAINTENANCE",substage="Plant room asset review",reason="Synthetic O&M")
        actual=run_mounted_chat_query(controller,"Maintenance calculate room volume for plant room.",governing_reference={"standard_id":governing["standard_id"],"path":governing_loc})["engineering_work_run"]
        assert actual["state"]=="HOLD" and actual["quantity_use_basis"]=="OPERATIONS_MAINTENANCE_QUANTITY_REVIEW"
        newer_loc=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(newer_id,)).fetchone()[0]
        adopt(db,global_db,"offline","ETHICS",ethics["standard_id"],ethics_loc,reason="O&M synthetic policy",confirmed=True)
        adopt(db,global_db,"offline","PRACTICE",newer_id,newer_loc,reason="O&M synthetic policy",confirmed=True)
        expanded=adopt(db,global_db,"offline","U03",newer_id,newer_loc,reason="O&M synthetic measurement method",confirmed=True)
        assert expanded["catalog_sha256"]!=old_binding and procedure_status(db,global_db,"offline","U03")["state"]=="BOUND_REVIEW_ONLY"
        assert db.execute("SELECT catalog_sha256 FROM engineering_procedure_bindings WHERE target='U03' ORDER BY revision LIMIT 1").fetchone()[0]==old_binding
        explicit=run_mounted_chat_query(controller,"Operations and maintenance calculate room volume for plant room.",governing_reference={"standard_id":governing["standard_id"],"path":governing_loc})["engineering_work_run"]
        assert explicit["state"]=="PROPOSED",explicit
        assert explicit["result"]["computed_result"]=="30" and explicit["quantity_use_basis"]=="OPERATIONS_MAINTENANCE_QUANTITY_REVIEW"
        assert explicit["engineering_context"]==om and not explicit["can_govern_truth"]
        from src.application.services.engineering_review_state import saved_review_currentness
        assert saved_review_currentness(db,global_db,"offline",explicit["run_id"])["can_approve"]
        assert run_mounted_chat_query(controller,"Construction calculate room volume for plant room.")["engineering_work_run"]["state"]=="HOLD"
    finally:
        db.close_all_connections(); global_db.close_all_connections()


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

def test_mounted_untrusted_plan_and_stale_context_hold_before_tools(tmp_path):
    source=tmp_path/"plant_room.txt"
    source.write_text("Plant room length: 4 m. width: 3000 mm. height: 2.5 m.",encoding="utf-8")
    db=run_ingest(tmp_path,[source])
    global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    ref=tmp_path/"rule.txt"
    ref.write_text("Room volume = length times width times height. Synthetic test reference.",encoding="utf-8")
    class Untrusted(Planner):
        kind="extra"
        def chat_json(self,**kwargs):
            answer=super().chat_json(**kwargs)
            if self.kind=="extra":answer["tool_id"]="outside.scope"
            elif self.kind=="token":answer["inputs"]["height"]="INVENTED"
            elif self.kind=="method":answer["formula_id"]="rectangle_area"
            elif self.kind=="context":
                set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="DESIGN",substage="Detail",reason="Concurrent review fixture")
            return answer
    try:
        ref_id=StandardsDatabase(global_db.db_path).import_reference_document(str(ref),code="Synthetic quantity method",edition="2026",region="Test",publisher="Synthetic issuer",source_type="TECHNIQUE",share_confirmed=True)["standard_id"]
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic fixture")
        refs=ReferenceManager(db);chosen=refs.create_set("References",meta={"project_id":"offline"})
        refs.pin_standard("offline",chosen["id"],global_db,ref_id)
        planner=Untrusted()
        controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=planner,rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
        for kind in ("extra","token","method","context"):
            planner.kind=kind
            work=run_mounted_chat_query(controller,"Tender calculate room volume for plant room.")["engineering_work_run"]
            assert work["state"]=="HOLD" and not work["result"] and not work["tool_results"]
            assert not work["request_envelope"]["attempts"] and work["request_envelope"]["classification"]=="UNRESOLVED"
            assert work["request_envelope"]["transitions"][-1]["stage"]=="HOLD"
            persisted=db.execute("SELECT state,payload_json FROM engineering_work_runs WHERE run_id=?",(work["run_id"],)).fetchone()
            assert persisted[0]=="HOLD" and json.loads(persisted[1])==work
        assert planner.calls==4
        assert db.execute("SELECT COUNT(*) FROM engineering_work_reviews").fetchone()[0]==0
        assert db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
    finally:
        db.close_all_connections();global_db.close_all_connections()


def test_work_envelope_state_scope_and_interrupted_receipt(tmp_path):
    from src.application.services.engineering_request import EngineeringRequest
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="p")
    db.upsert_project(project_id="p",name="P",root=str(tmp_path))
    try:
        task=EngineeringRequest(db,"p","synthetic request",journey="U03",intent="QUANTITY",deliverable="Provisional result",allowed_tools=("unit_conversion.local",))
        with pytest.raises(ValueError,match="bound evidence"):
            task.execute("unit_conversion.local",{})
        with pytest.raises(ValueError,match="transition"):
            task.advance("EXECUTING")
        # Scope-control fixture must supply the current explicit context now
        # required by the existing authority boundary; do not bypass it.
        from src.application.services.engineering_context import set_engineering_context
        ctx=set_engineering_context(db,"p",role="Contractor",discipline="Arch",stage="TENDER",substage="Scope test",reason="Fixture current context")
        task.advance("CONTEXT_RESOLVED",context=ctx)
        for stage in ("METHOD_SELECTED","EVIDENCE_BOUND","EXECUTING"):
            task.advance(stage)
        with pytest.raises(ValueError,match="outside the selected"):
            task.execute("quantity_formula.local",{"formula_id":"room_volume","inputs":{}})
        with pytest.raises(ValueError,match="independent checks"):
            task.finish("PROPOSED",{"result":{"computed_result":"1"}},classification="PROVISIONAL_CALCULATION",holds=[])
        run=task.run_id
        db.close_all_connections()
        reopened=DatabaseManager(str(tmp_path/".serapeum"),project_id="p")
        try:
            row=reopened.execute("SELECT state,payload_json FROM engineering_work_runs WHERE run_id=?",(run,)).fetchone()
            payload=json.loads(row[1])
            assert row[0]=="IN_PROGRESS" and payload["request_envelope"]["attempts"][0]["status"]=="REJECTED_SCOPE"
            assert not payload["audit_events"] and not payload["can_govern_truth"]
            with pytest.raises(ValueError,match="No provisional calculation"):
                review_quantity_workflow(reopened,None,"p",run,"APPROVE","Interrupted must not be approved")
        finally:
            reopened.close_all_connections()
    finally:
        db.close_all_connections()


@pytest.mark.parametrize("sources,query,reason",[
    (["Plant room length: 4 m.","Other room width: 3000 mm. height: 2.5 m."],
     "Tender calculate room volume for plant room.","one source group"),
    (["Plant room length: 4 m. Other room width: 3000 mm. height: 2.5 m."],
     "Tender calculate room volume for plant room.","unqualified object"),
    (["Other room length: 4 m. width: 3000 mm. height: 2.5 m."],
     "Tender calculate room volume for plant room.","Requested object"),
])
def test_individually_valid_dimensions_cannot_mix_objects(tmp_path,sources,query,reason):
    from src.application.services.engineering_quantity_workflow import run_quantity_workflow
    source_files=[]
    for n,text in enumerate(sources):
        f=tmp_path/f"issued-{n}.txt";f.write_text(text);source_files.append(f)
    db=run_ingest(tmp_path,source_files)
    g=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    ref=tmp_path/"method.txt";ref.write_text("Room volume = length times width times height. Synthetic test reference.")
    try:
        ref_id=StandardsDatabase(g.db_path).import_reference_document(str(ref),code="Synthetic quantity method",edition="2026",region="Test",publisher="Test",source_type="TECHNIQUE",share_confirmed=True)["standard_id"]
        mgr=ReferenceManager(db);sel=mgr.create_set("Selected",meta={"project_id":"offline"});mgr.pin_standard("offline",sel["id"],g,ref_id)
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Negative scope fixture")
        result=run_quantity_workflow(db,g,Planner(),"offline",query)["engineering_work_run"]
        assert result["state"]=="HOLD" and reason in result["reason"],result
        assert result["result"] is None and not result["tool_results"] and not result["request_envelope"]["attempts"]
    finally:db.close_all_connections();g.close_all_connections()
