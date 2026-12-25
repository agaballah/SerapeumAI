# -*- coding: utf-8 -*-
"""
test_verify_doc_facts.py — Real app-path verification for document fact routing.

Proves:
  1. document-intent queries infer document.* fact types
  2. certified document facts are returned (fact_context non-empty)
  3. orchestrator does NOT refuse supported document queries
  4. orchestrator DOES refuse queries with genuinely missing coverage
"""
import sys
import pytest
from pathlib import Path
sys.path.insert(0, str(Path('.').resolve()))

from src.application.api.fact_api import FactQueryAPI
from src.application.services.coverage_gate import CoverageGate
from src.infra.persistence.database_manager import DatabaseManager
from src.infra.adapters.llm_service import LLMService
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator


# ─── Fixtures ────────────────────────────────────────────────────────────────

def mounted_document(tmp_path, *, project_id="proj1", semantic=False, pages=8):
    """Real source, current migration, archived extraction and deterministic fact builder."""
    from .test_fact_source_review import pdf, intake
    from unittest.mock import patch
    root=tmp_path/"project"
    root.mkdir()
    source=root/"Scope.pdf"
    lines=["PROJECT SCOPE", "Generator room ventilation and diesel tank."]
    if semantic:
        lines += ["Contractor shall provide generator room ventilation.",
                  "Generator room is in scope.",
                  "Scope includes underground diesel tank."]
    digest=pdf(source, *([lines]+[[f"Document information page {i}"] for i in range(2,pages+1)]))
    db=DatabaseManager(str(root/".serapeum"),project_id=project_id)
    db.upsert_project(project_id=project_id,name="Project",root=str(root))
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
        intake(db,source,project_id)
    return db, digest, source


@pytest.fixture
def doc_db(tmp_path):
    db, _, _ = mounted_document(tmp_path,pages=10)
    try:
        yield db
    finally:
        db.close_all_connections()


class MockLLM(LLMService):
    def __init__(self):
        self.model = "mock"
    def chat_json(self, system, user, **kwargs):
        return {"answer": "Review the supplied source evidence.", "citations": []}
    def chat(self, messages, **kwargs):
        return {"choices": [{"message": {"content": "Review the supplied source evidence."}}]}


@pytest.fixture
def doc_db_without_snapshot_registry(tmp_path):
    db, digest, _ = mounted_document(tmp_path)
    assert db.execute("SELECT COUNT(*) FROM fact_snapshot_registry").fetchone()[0]==0
    try:
        yield db, digest
    finally:
        db.close_all_connections()


# ─── Tests ───────────────────────────────────────────────────────────────────

def test_document_intent_infers_document_fact_types(doc_db):
    """Verify _infer_fact_types maps all document-style queries to document.*."""
    api = FactQueryAPI(doc_db)
    document_queries = [
        "what is this document",
        "summarize this document",
        "tell me about this file",
        "how many pages",
        "does this PDF have text",
        "document profile",
    ]
    for q in document_queries:
        inferred = api._infer_fact_types(q)
        assert "document.page_count" in inferred, f"Missing document.page_count for: {q}"
        assert "document.has_text" in inferred, f"Missing document.has_text for: {q}"
        assert "document.profile" in inferred, f"Missing document.profile for: {q}"


def test_certified_document_facts_returned(doc_db):
    """Verify get_certified_facts returns certified document facts and non-empty context."""
    api = FactQueryAPI(doc_db)
    result = api.get_certified_facts(
        query_intent="what is this document", project_id="proj1"
    )
    assert result["has_certified_data"], "has_certified_data should be True"
    assert result["count"] >= 3
    count=next(f for f in result["facts"] if f["fact_type"]=="document.page_count")
    assert count["value"]==10
    assert count["lineage"][0]["file_version_id"]
    assert count["lineage"][0]["source_path"].endswith("Scope.pdf")
    fc = result.get("formatted_context", "")
    assert "document.page_count" in fc, "document.page_count should appear in formatted_context"


def test_coverage_gate_passes_for_document_query(doc_db):
    """Verify CoverageGate does not refuse supported document queries."""
    gate = CoverageGate(doc_db)
    result = gate.check("what is this document", project_id="proj1")
    assert result["is_complete"], (
        f"Coverage gate should pass for document query. Missing: {result.get('missing_fact_types')}"
    )


def test_coverage_gate_refuses_missing_schedule_facts(doc_db):
    """Verify CoverageGate still refuses queries whose fact types don't exist."""
    gate = CoverageGate(doc_db)
    result = gate.check("what is the delay risk", project_id="proj1")
    assert not result["is_complete"], "Should refuse when schedule facts are absent"
    assert "schedule" in str(result.get("missing_fact_types", [])).lower()


def test_orchestrator_answers_supported_document_query(doc_db):
    """Verify orchestrator produces a non-refused answer for a supported document query."""
    orchestrator = AgentOrchestrator(db=doc_db, llm=MockLLM())
    res = orchestrator.answer_question(query="what is this document", project_id="proj1")
    assert res.get("mode") != "refused", f"Should not be refused. Got: {res}"
    assert res.get("answer"), "Should have an answer"
    assert res.get("source_lanes",{}).get("trusted_facts",0)>=3
    assert any(c.get("file_version_id") for c in res.get("citations",[]))


def test_orchestrator_refuses_missing_coverage(doc_db):
    """Verify orchestrator still refuses when certified facts for the intent are absent."""
    orchestrator = AgentOrchestrator(db=doc_db, llm=MockLLM())
    res = orchestrator.answer_question(query="what is the delay risk in schedule", project_id="proj1")
    assert res.get("mode") == "refused", (
        f"Should be refused for missing schedule facts. Got mode={res.get('mode')}"
    )


def test_certified_document_facts_returned_without_snapshot_registry(doc_db_without_snapshot_registry):
    """Document trusted facts should still be retrievable when only the mounted fact layer has them."""
    db, snap_id = doc_db_without_snapshot_registry
    api = FactQueryAPI(db)
    result = api.get_certified_facts(
        query_intent="what is this document", project_id="proj1", snapshot_id=snap_id
    )
    assert result["has_certified_data"] is True
    assert result["count"] >= 3
    assert "document.page_count" in result.get("formatted_context", "")


def test_orchestrator_answers_supported_document_query_without_snapshot_registry(doc_db_without_snapshot_registry):
    """Live answer path must align with mounted validated document facts even without snapshot registry entries."""
    db, snap_id = doc_db_without_snapshot_registry
    orchestrator = AgentOrchestrator(db=db, llm=MockLLM())
    res = orchestrator.answer_question(
        query="what is this document", project_id="proj1", snapshot_id=snap_id
    )
    assert res.get("mode") != "refused", f"Should not be refused. Got: {res}"
    assert res.get("answer")
    assert res.get("source_lanes",{}).get("trusted_facts",0)>=3


@pytest.fixture
def doc_db_with_semantic_scope_facts(tmp_path):
    db, _, _ = mounted_document(tmp_path,semantic=True,pages=2)
    snap_id=db.get_or_create_snapshot("proj1")
    try:
        yield db, snap_id
    finally:
        db.close_all_connections()


def test_broad_scope_summary_infers_semantic_document_fact_types(doc_db):
    api = FactQueryAPI(doc_db)
    for query in ("provide project scope summary", "summarize scope", "scope"):
        inferred = api._infer_fact_types(query)
        assert inferred[0] == "document.scope_item"
        assert "document.requirement" in inferred
        assert "document.includes_component" in inferred
        assert "document.design_obligation" in inferred


def test_coverage_gate_passes_for_broad_scope_summary_with_semantic_facts(doc_db_with_semantic_scope_facts):
    db, snap_id = doc_db_with_semantic_scope_facts
    gate = CoverageGate(db)
    result = gate.check("provide project scope summary", project_id="proj1", snapshot_id=snap_id)
    assert result["is_complete"] is True


def test_orchestrator_answers_broad_scope_summary_with_trusted_document_semantic_facts(doc_db_with_semantic_scope_facts):
    db, snap_id = doc_db_with_semantic_scope_facts
    orchestrator = AgentOrchestrator(db=db, llm=MockLLM())
    res = orchestrator.answer_question(
        query="provide project scope summary", project_id="proj1", snapshot_id=snap_id
    )
    assert res.get("mode") != "refused", f"Should not be refused. Got: {res}"
    assert res.get("answer")


def test_orchestrator_answers_broad_scope_summary_from_available_grounded_material_even_without_semantic_document_facts(doc_db):
    orchestrator = AgentOrchestrator(db=doc_db, llm=MockLLM())
    res = orchestrator.answer_question(
        query="provide project scope summary", project_id="proj1"
    )
    assert res.get("mode") == "answered"
    assert "## Trusted Facts" not in res.get("answer", "")
    details = res.get("answer_presentation", {}).get("details_copy_text", "")
    assert "## Trusted Facts" in details
    assert "Trusted coverage is partial" in details


def test_unregistered_logical_snapshot_does_not_widen_to_live_facts(doc_db):
    snapshot=doc_db.create_snapshot("proj1")
    assert not FactQueryAPI(doc_db).get_certified_facts("what is this document","proj1",snapshot_id=snapshot)["has_certified_data"]
    assert not CoverageGate(doc_db).check("what is this document","proj1",snapshot_id=snapshot)["is_complete"]


def test_missing_source_and_unbound_fact_do_not_govern(doc_db):
    from .test_fact_source_review import pdf
    path=Path(doc_db.root_dir).parent/"Scope.pdf"
    pdf(path, ["New issue with two pages"], ["New page"])
    result=AgentOrchestrator(db=doc_db,llm=MockLLM()).answer_question("what is this document","proj1")
    assert result["mode"]=="refused"
    assert not result.get("support_facts")
    assert not CoverageGate(doc_db).check("what is this document","proj1")["is_complete"]
    trusted=FactQueryAPI(doc_db).get_certified_facts("what is this document","proj1")
    assert not trusted["has_certified_data"] and len(trusted["held_facts"])>=3


def test_corrupt_archive_cannot_claim_document_coverage(doc_db):
    from src.infra.persistence.original_archive import resolve_archive
    source=doc_db.execute("SELECT sha256,archive_relpath FROM file_versions").fetchone()
    archived=resolve_archive(doc_db.root_dir,source[0],source[1])
    archived.write_bytes(b"corrupt")
    assert not CoverageGate(doc_db).check("what is this document","proj1")["is_complete"]
    trusted=FactQueryAPI(doc_db).get_certified_facts("what is this document","proj1")
    assert not trusted["has_certified_data"] and len(trusted["held_facts"])>=3
    result=AgentOrchestrator(db=doc_db,llm=MockLLM()).answer_question("what is this document","proj1")
    assert result["mode"]=="refused"
    assert not result.get("support_facts")
