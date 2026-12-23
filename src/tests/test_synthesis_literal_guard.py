from types import SimpleNamespace
from src.tests.test_real_legacy_office import run_ingest
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.synthesis_literal_guard import validate_visible_synthesis
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService

def test_literal_guard_exact_units_and_numbers():
    src=["The specified load is 12 kN; ٣٠٠ مم clearance; gate ORBIT-N4."]
    assert validate_visible_synthesis("12 kN and 300 مم. ORBIT-N4.",src)["status"]=="LITERAL_CHECK_ONLY"
    assert validate_visible_synthesis("12 N",src)["status"]=="HELD_UNSUPPORTED_LITERAL"
    assert validate_visible_synthesis("120 kN",src)["status"]=="HELD_UNSUPPORTED_LITERAL"
    assert validate_visible_synthesis("Reference edition 2024.",src,["Selected reference edition 2024"])["status"]=="LITERAL_CHECK_ONLY"
    assert validate_visible_synthesis("Reference edition 2025.",src,["Selected reference edition 2024"])["status"]=="HELD_UNSUPPORTED_LITERAL"

def test_actual_mounted_summary_holds_hallucinated_number_and_preserves_source(tmp_path):
    path=tmp_path/"issued.txt"
    path.write_text("The commissioning gate designation is ORBIT-N4. The specified load is 12 kN.",encoding="utf-8")
    db=run_ingest(tmp_path,[path])
    model=SimpleNamespace(chat=lambda **kw:{"choices":[{"message":{"content":"The commissioning gate ORBIT-N4 specifies 120 kN."}}]})
    try:
        ctl=SimpleNamespace(active_project_id="offline",db=db,job_manager=None,orchestrator=AgentOrchestrator(db=db,llm=model,rag=RAGService(db)))
        result=run_mounted_chat_query(ctl,"commissioning gate designation")
        assert result["mode"]=="answered" and result["supporting_only"]
        assert not result["source_lanes"]["ai_generated_synthesis"]
        assert result["source_lanes"]["synthesis_validation"]["status"]=="HELD_UNSUPPORTED_LITERAL"
        assert "Model summary withheld" in result["answer"] and "120 kN" not in result["answer"]
        assert "12 kN" in result["answer_presentation"]["copy_text"]
        assert result["citations"]
        model.chat=lambda **kw:{"choices":[{"message":{"content":"The commissioning gate designation is ORBIT-N4."}}]}
        supported=run_mounted_chat_query(ctl,"commissioning gate designation")
        assert supported["source_lanes"]["ai_generated_synthesis"]
        assert supported["source_lanes"]["synthesis_validation"]["semantic_authority"] is False
    finally:db.close_all_connections()


def test_known_version_reference_not_numeric_authority():
    digest="ffab"*15+"1234"
    unknown="abcd"*16
    values=["Specified load is 12 kN."]
    assert validate_visible_synthesis("12 kN in version "+digest, values, source_versions=[digest])["status"]=="LITERAL_CHECK_ONLY"
    assert validate_visible_synthesis("1234 kN in version "+digest, values, source_versions=[digest])["status"]=="HELD_UNSUPPORTED_LITERAL"
    assert validate_visible_synthesis("12 kN in version "+unknown, values, source_versions=[digest])["unsupported_version_count"]==1

def test_mounted_valid_citation_remains_non_governing(tmp_path):
    import hashlib
    path=tmp_path/"issued.txt"
    path.write_text("The commissioning gate designation is ORBIT-N4. The specified load is 12 kN.",encoding="utf-8")
    db=run_ingest(tmp_path,[path])
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    model=SimpleNamespace(chat=lambda **kw:{"choices":[{"message":{"content":"Gate ORBIT-N4 is specified in version "+digest+"."}}]})
    try:
        ctl=SimpleNamespace(active_project_id="offline",db=db,job_manager=None,orchestrator=AgentOrchestrator(db=db,llm=model,rag=RAGService(db)))
        result=run_mounted_chat_query(ctl,"commissioning gate designation")
        assert result["source_lanes"]["ai_generated_synthesis"]
        assert result["source_lanes"]["synthesis_validation"]["semantic_authority"] is False
        assert result["supporting_only"] and result["citations"]
    finally:db.close_all_connections()
