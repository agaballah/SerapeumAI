# -*- coding: utf-8 -*-
"""
test_fact_review_truth_state_closure.py

Packet 3: Review actions truth-state closure.

Locks the release-critical invariant:

- Certify action promotes facts to HUMAN_CERTIFIED.
- Reject action moves facts to REJECTED.
- FactQueryAPI/chat trusted path consumes HUMAN_CERTIFIED / VALIDATED only.
- Rejected facts are excluded from trusted answer paths.
"""


import pytest

from src.application.api.fact_api import FactQueryAPI
from src.application.services.coverage_gate import CoverageGate
from src.domain.facts.repository import FactRepository


@pytest.fixture
def review_db(tmp_path):
    from .test_verify_doc_facts import mounted_document
    project_id="proj_review_state"
    db,digest,_=mounted_document(tmp_path,project_id=project_id,semantic=True)
    # Preserve actual source-bound facts but put structural records into the
    # candidate state to exercise the engineer's review transition.
    for suffix in ("page_count","has_text","profile"):
        db.execute("UPDATE facts SET status='CANDIDATE' WHERE project_id=? AND fact_type=?",(project_id,"document."+suffix))
    try:
        yield db,project_id,digest
    finally:
        db.close_all_connections()


def _fact_id(db,suffix):
    return db.execute("SELECT fact_id FROM facts WHERE fact_type=?",("document."+suffix,)).fetchone()[0]


def test_certify_fact_promotes_candidate_to_human_certified(review_db):
    db, project_id, snapshot_id = review_db
    repo = FactRepository(db)

    assert repo.certify_fact(_fact_id(db,"page_count")) is True

    row = db.execute(
        "SELECT status FROM facts WHERE fact_id = ?",
        (_fact_id(db,"page_count"),),
    ).fetchone()
    assert row["status"] == "HUMAN_CERTIFIED"

    result = FactQueryAPI(db).get_certified_facts(
        query_intent="how many pages",
        project_id=project_id,
        snapshot_id=snapshot_id,
    )
    assert result["has_certified_data"] is True
    assert any(f["fact_id"] == _fact_id(db,"page_count") for f in result["facts"])


def test_reject_fact_excludes_fact_from_trusted_query_path(review_db):
    db, project_id, snapshot_id = review_db
    repo = FactRepository(db)

    assert repo.certify_fact(_fact_id(db,"page_count")) is True
    assert repo.reject_fact(_fact_id(db,"page_count")) is True

    row = db.execute(
        "SELECT status FROM facts WHERE fact_id = ?",
        (_fact_id(db,"page_count"),),
    ).fetchone()
    assert row["status"] == "REJECTED"

    result = FactQueryAPI(db).get_certified_facts(
        query_intent="how many pages",
        project_id=project_id,
        snapshot_id=snapshot_id,
    )
    assert not any(f["fact_id"] == _fact_id(db,"page_count") for f in result["facts"])


def test_coverage_gate_passes_after_required_document_facts_are_certified(review_db):
    db, project_id, snapshot_id = review_db
    repo = FactRepository(db)

    for fact_id in (_fact_id(db,"page_count"), _fact_id(db,"has_text"), _fact_id(db,"profile")):
        assert repo.certify_fact(fact_id) is True

    result = CoverageGate(db).check(
        "what is this document",
        project_id=project_id,
        snapshot_id=snapshot_id,
    )

    assert result["is_complete"] is True
    assert result["missing_fact_types"] == []
    assert result["refusal_message"] is None


def test_coverage_gate_fails_after_required_document_fact_is_rejected(review_db):
    db, project_id, snapshot_id = review_db
    repo = FactRepository(db)

    for fact_id in (_fact_id(db,"page_count"), _fact_id(db,"has_text"), _fact_id(db,"profile")):
        assert repo.certify_fact(fact_id) is True

    assert repo.reject_fact(_fact_id(db,"profile")) is True

    result = CoverageGate(db).check(
        "what is this document",
        project_id=project_id,
        snapshot_id=snapshot_id,
    )

    assert result["is_complete"] is False
    assert "document.profile" in result["missing_fact_types"]


def test_update_fact_status_rejects_unknown_status(review_db):
    db, _project_id, _snapshot_id = review_db
    repo = FactRepository(db)

    with pytest.raises(ValueError):
        repo.update_fact_status(_fact_id(db,"page_count"), "APPROVED_BY_MAGIC")


def test_update_fact_status_returns_false_for_missing_fact(review_db):
    db, _project_id, _snapshot_id = review_db
    repo = FactRepository(db)

    assert repo.certify_fact("missing_fact_id") is False
