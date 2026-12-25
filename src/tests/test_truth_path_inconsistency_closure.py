# -*- coding: utf-8 -*-
"""
test_truth_path_inconsistency_closure.py

Packet 2: Truth-path inconsistency closure.

Locks the release-critical invariant:

- Mounted Facts page may show VALIDATED document facts.
- Chat must use the same trusted-state semantics.
- Chat must not falsely refuse with "no certified facts" when trusted document
  facts exist but are not locked into fact_snapshot_registry.
"""


import pytest

from src.application.api.fact_api import FactQueryAPI
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.coverage_gate import CoverageGate
from src.infra.adapters.llm_service import LLMService


class MockLLM(LLMService):
    def __init__(self):
        self.model = "mock"

    def chat_json(self, system, user, **kwargs):
        return {
            "answer": "Based on trusted document facts, this document has 8 pages.",
            "citations": [],
        }

    def chat(self, messages, **kwargs):
        return {"choices": [{"message": {"content": "Direct answer"}}]}


@pytest.fixture
def mounted_validated_doc_facts_without_snapshot_registry(tmp_path):
    from .test_verify_doc_facts import mounted_document
    project_id="proj_truth_path"
    db, digest, _=mounted_document(tmp_path,project_id=project_id)
    assert not db.execute("SELECT 1 FROM fact_snapshot_registry").fetchone()
    try:
        yield db, project_id, digest
    finally:
        db.close_all_connections()


def test_fact_api_returns_mounted_validated_document_facts_without_snapshot_registry(
    mounted_validated_doc_facts_without_snapshot_registry,
):
    db, project_id, snapshot_id = mounted_validated_doc_facts_without_snapshot_registry

    result = FactQueryAPI(db).get_certified_facts(
        query_intent="what is this document",
        project_id=project_id,
        snapshot_id=snapshot_id,
    )

    assert result["has_certified_data"] is True
    assert result["count"] >= 3
    assert "document.page_count" in result.get("formatted_context", "")
    assert "document.has_text" in result.get("formatted_context", "")
    assert "document.profile" in result.get("formatted_context", "")


def test_coverage_gate_does_not_false_refuse_document_query_when_validated_facts_exist(
    mounted_validated_doc_facts_without_snapshot_registry,
):
    db, project_id, snapshot_id = mounted_validated_doc_facts_without_snapshot_registry

    result = CoverageGate(db).check(
        "what is this document",
        project_id=project_id,
        snapshot_id=snapshot_id,
    )

    assert result["is_complete"] is True
    assert result["missing_fact_types"] == []
    assert result["refusal_message"] is None


def test_orchestrator_answers_from_trusted_document_facts_without_false_no_certified_claim(
    mounted_validated_doc_facts_without_snapshot_registry,
):
    db, project_id, snapshot_id = mounted_validated_doc_facts_without_snapshot_registry

    response = AgentOrchestrator(db=db, llm=MockLLM()).answer_question(
        query="what is this document",
        project_id=project_id,
        snapshot_id=snapshot_id,
    )

    assert response.get("mode") == "answered"
    assert response.get("supporting_only") is False
    assert response.get("source_lanes", {}).get("trusted_facts", 0) >= 3
    assert "no certified facts" not in response.get("answer", "").lower()
    assert "no trusted facts" not in response.get("answer", "").lower()


def test_missing_schedule_facts_are_reported_as_missing_domain_not_no_facts_at_all(
    mounted_validated_doc_facts_without_snapshot_registry,
):
    db, project_id, snapshot_id = mounted_validated_doc_facts_without_snapshot_registry

    result = CoverageGate(db).check(
        "what is the delay risk in schedule",
        project_id=project_id,
        snapshot_id=snapshot_id,
    )

    assert result["is_complete"] is False
    assert result["has_any_facts"] is True
    assert "schedule" in str(result.get("missing_fact_types", [])).lower()

    refusal = result.get("refusal_message", "")
    assert "Trusted facts exist for this project" in refusal
    assert "No trusted facts" not in refusal
    assert "No certified facts" not in refusal
