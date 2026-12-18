from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.infra.persistence.database_manager import DatabaseManager
from src.domain.models.page_record import PageRecord


def test_unbound_page_extraction_and_ai_support_cannot_enter_model(tmp_path):
    db=DatabaseManager(root_dir=str(tmp_path),project_id="ProjectA")
    for name,project in (("a","ProjectA"),("b","ProjectB")):
        doc_id="doc"+name
        db.upsert_document(doc_id=doc_id,project_id=project,file_name=name+".pdf",rel_path=name+".pdf",
            abs_path=str(tmp_path/(name+".pdf")),file_ext=".pdf",created=db._ts(),updated=db._ts(),meta_json="{}",content_text="")
        db.upsert_page(PageRecord(doc_id=doc_id,page_index=0,py_text="Scope unbound "+name,page_summary_short="AI unbound "+name))
    orch=AgentOrchestrator(db=db,llm=None,rag=None)
    assert not orch._retrieve_extracted_evidence("scope","ProjectA")
    assert not orch._retrieve_ai_analysis_support("unbound","ProjectA")
