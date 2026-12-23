"""Actual mounted site drafts, exact current method sources and review holds."""
from types import SimpleNamespace
from docx import Document
from src.tests.test_engineering_document_workflow import run_ingest
from src.tests.test_fact_source_review import intake
from src.application.services.engineering_context import set_engineering_context
from src.application.services.procedure_catalog import adopt
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.engineering_site_draft_workflow import review_site_draft
from src.application.services.engineering_dossier import export_engineering_dossier
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService
from src.infra.persistence.database_manager import DatabaseManager
from src.reference_service.reference_manager import ReferenceManager
from src.compliance.standards_db import StandardsDatabase


def test_actual_inspection_and_method_statement_drafts(tmp_path):
    root=tmp_path/"project";root.mkdir()
    spec=root/"Spec.txt";spec.write_text("Door D-01 clear width: shall be 900 mm.",encoding="utf-8")
    db=run_ingest(root,[spec]);global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="CONSTRUCTION",substage="QA/QC",reason="Synthetic")
    manager=ReferenceManager(db);selected=manager.create_set("Selected reference test",meta={"project_id":"offline"})
    standards=StandardsDatabase(global_db.db_path)
    def bind(target,kind,text):
        p=tmp_path/(target+".txt");p.write_text(text,encoding="utf-8")
        rid=standards.import_reference_document(p,code=target,edition="1",region="Test",publisher="Synthetic",
             source_type=kind,share_confirmed=True)["standard_id"]
        manager.pin_standard("offline",selected["id"],global_db,rid)
        loc=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(rid,)).fetchone()[0]
        return adopt(db,global_db,"offline",target,rid,loc,reason="Synthetic selected source",confirmed=True)
    ctl=SimpleNamespace(active_project_id="offline",db=db,global_db=global_db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
    ir='Draft inspection request for "Door D-01" at "Level 1" from "Spec.txt".'
    ms='Draft method statement for "Door D-01" at "Level 1" from "Spec.txt".'
    try:
        assert run_mounted_chat_query(ctl,ir)["engineering_work_run"]["state"]=="HOLD"
        bind("ETHICS","ETHICS","Disclose uncertainty.")
        bind("PRACTICE","PRACTICE","Check source revisions and do not imply certification.")
        bind("U06","TECHNIQUE","Record exact project acceptance requirement and request review after actual readiness is verified.")
        bind("U07","TECHNIQUE","Record the adopted method source and verify site conditions before authorization.")
        for query,target,filename in ((ir,"U06","inspection_request"),(ms,"U07","method_statement")):
            response=run_mounted_chat_query(ctl,query)
            work=response["engineering_work_run"]
            assert work["state"]=="PROPOSED",work
            assert work["request_envelope"]["journey"]==target and not work["can_govern_truth"]
            assert work["references"][0]["code"]==target and work["result"]["location"]=="Level 1"
            assert work["result"]["location_authority"]=="ENGINEER_INPUT_UNVERIFIED"
            assert response["artifact_receipt"]["relative_path"].startswith("Working/")
            folder=root/response["artifact_receipt"]["relative_path"]
            text=(folder/(filename+".txt")).read_text(encoding="utf-8")
            assert "900 mm" in text and "Level 1" in text and "[NOT VERIFIED]" in text
            assert [p.text for p in Document(folder/(filename+".docx")).paragraphs]==text.splitlines()
            assert saved_review_currentness(db,global_db,"offline",work["run_id"])["can_approve"]
            assert review_site_draft(db,global_db,"offline",work["run_id"],"APPROVE","Review draft only")["decision"]=="APPROVE"
            assert export_engineering_dossier(db,global_db,"offline",work["run_id"],project_output="Deliverables")["status"]=="STAGE_REVIEW_RECORDED_NOT_CERTIFIED"
            from src.tests.review_decision_contract import assert_decisions
            assert_decisions(db,global_db,work["run_id"],lambda:run_mounted_chat_query(ctl,query)["engineering_work_run"],
                 lambda rid,decision,note:review_site_draft(db,global_db,"offline",rid,decision,note))
            if target=="U06":ir_id=work["run_id"]
        original='جهز طلب فحص لDoor D-01 في Level 1 من "Spec.txt"'
        ar=run_mounted_chat_query(ctl,original)
        assert ar["engineering_work_run"]["state"]=="PROPOSED",ar
        assert ar["engineering_work_run"]["request_envelope"]["task_interpretation"]["original_query"]==original
        assert ar["engineering_work_run"]["result"]["location"]=="Level 1"
        unclear=run_mounted_chat_query(ctl,"Can you prepare an inspection request?")
        assert unclear["compliance_status"]=="CONSEQUENTIAL_CLARIFICATION_REQUIRED"
        new=root/"Variation.txt";new.write_text("Door D-01 clear width: shall be 1000 mm.",encoding="utf-8");intake(db,new)
        assert run_mounted_chat_query(ctl,ir)["engineering_work_run"]["state"]=="HOLD"
        assert saved_review_currentness(db,global_db,"offline",ir_id)["state"]=="REVIEW_REQUIRED"
    finally:db.close_all_connections();global_db.close_all_connections()
