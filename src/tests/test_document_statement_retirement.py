"""Regression of unsafe automatic document semantics, preserving explicit independent review."""
import json
from pathlib import Path
from src.infra.persistence.database_manager import DatabaseManager
from src.domain.facts.models import Fact,FactStatus,ValueType
from src.domain.facts.repository import FactRepository
from src.application.api.fact_api import FactQueryAPI

def test_legacy_automatic_validation_retired_without_erasing_independent_or_human(tmp_path):
    db=DatabaseManager(str(tmp_path),project_id="proof")
    try:
        db.upsert_project(project_id="proof",name="Proof",root=str(tmp_path))
        def fact(fid,status,method):
            return Fact(fact_id=fid,project_id="proof",fact_type="document.requirement",subject_kind="document",subject_id="s",as_of={},value_type=ValueType.TEXT,value="shall be accepted",status=status,method_id=method,created_at=100,updated_at=100)
        auto="document_builder.semantic_extract.v2"
        FactRepository(db).save_facts([fact("auto",FactStatus.VALIDATED,auto),fact("human",FactStatus.HUMAN_CERTIFIED,auto),fact("independent",FactStatus.VALIDATED,"independent_source_review")])
        db.execute_script(Path("src/infra/persistence/migrations/040_retire_unqualified_document_semantics.sql").read_text())
        rows={r["fact_id"]:dict(r) for r in db.execute("SELECT * FROM facts")}
        assert rows["auto"]["status"]=="SUPERSEDED" and rows["auto"]["value_json"]=="shall be accepted"
        assert json.loads(rows["auto"]["as_of_json"])["retired_automatic_semantic_validation"]["previous_status"]=="VALIDATED"
        assert rows["human"]["status"]=="HUMAN_CERTIFIED" and rows["independent"]["status"]=="VALIDATED"
        assert not FactRepository(db).certify_fact("auto")
        before=rows["auto"];db.execute_script(Path("src/infra/persistence/migrations/040_retire_unqualified_document_semantics.sql").read_text())
        assert dict(db.execute("SELECT * FROM facts WHERE fact_id='auto'").fetchone())==before
    finally:db.close_all_connections()
