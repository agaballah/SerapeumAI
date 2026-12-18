# -*- coding: utf-8 -*-
import time
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.infra.adapters.llm_service import LLMService
from src.infra.persistence.database_manager import DatabaseManager


class ProjectEchoLLM(LLMService):
    def __init__(self):
        self.model = "project-isolation-echo"

    def chat(self, messages, **kwargs):
        blob = "\n".join(str(m.get("content", "")) for m in messages if isinstance(m, dict))
        has_alpha = "Alpha Pump Room" in blob
        has_beta = "Beta Chiller Yard" in blob

        if has_alpha and has_beta:
            content = "LEAK DETECTED: Alpha Pump Room and Beta Chiller Yard both appeared."
        elif has_alpha:
            content = "The project scope includes Alpha Pump Room."
        elif has_beta:
            content = "The project scope includes Beta Chiller Yard."
        else:
            content = "No project-specific scope item was found."

        return {"choices": [{"message": {"content": content}}]}


def _build_truth_db(root_dir: Path) -> DatabaseManager:
    root_dir.mkdir(parents=True, exist_ok=True)
    db = DatabaseManager(root_dir=str(root_dir))

    return db


def _insert_trusted_project_fact(db: DatabaseManager, *, project_id: str, fact_id: str, statement: str) -> None:
    now = int(time.time())
    from src.infra.persistence.original_archive import capture_original
    source=Path(db.root_dir)/(project_id+"-scope.txt")
    source.write_text(statement,encoding="utf-8")
    digest,archive,size,mtime=capture_original(str(source),db.root_dir)
    fid="file_"+project_id
    did=f"{project_id}_scope_doc"
    db.upsert_project(project_id=project_id,name=project_id,root=str(source.parent))
    db.execute("INSERT INTO file_registry(file_id,project_id,first_seen_path,created_at) VALUES (?,?,?,?)",(fid,project_id,str(source),now))
    db.execute("INSERT INTO file_versions(file_version_id,file_id,sha256,size_bytes,file_ext,imported_at,source_path,archive_relpath) VALUES (?,?,?,?,?,?,?,?)",(digest,fid,digest,size,".txt",now,str(source),archive))
    db.upsert_document(doc_id=did,project_id=project_id,file_name=source.name,rel_path=source.name,abs_path=str(source),file_ext=".txt",file_hash=digest,created=now,updated=now,meta_json="{}",content_text="")
    db.execute(
        """
        INSERT INTO facts
            (fact_id, project_id, fact_type, subject_kind, subject_id,
             status, domain, created_at, updated_at, value_type,
             as_of_json, method_id, value_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            fact_id,
            project_id,
            "document.requirement",
            "document",
            f"{project_id}_scope_doc",
            "VALIDATED",
            "DOC_CONTROL",
            now,
            now,
            "TEXT",
            '{"file_version_id": "%s"}' % digest,
            "project_isolation_test",
            '{"statement": "%s"}' % statement,
        ),
    )
    db.execute("INSERT INTO fact_inputs(fact_id,file_version_id,input_kind,location_json) VALUES (?,?,?,?)",(fact_id,digest,"evidence","{}"))
    db.commit()


def _combined_answer_payload(result):
    presentation = result.get("answer_presentation") or {}
    parts = [
        str(result.get("answer", "")),
        str(presentation.get("source_basis_banner", "")),
        str(presentation.get("details_copy_text", "")),
    ]
    return "\n".join(parts)


def test_mounted_runtime_filters_mutually_exclusive_project_facts_in_shared_store(tmp_path):
    db = _build_truth_db(tmp_path / "SharedProjectStore" / ".serapeum")

    _insert_trusted_project_fact(
        db,
        project_id="ProjectA",
        fact_id="fact_alpha",
        statement="Alpha Pump Room",
    )
    _insert_trusted_project_fact(
        db,
        project_id="ProjectB",
        fact_id="fact_beta",
        statement="Beta Chiller Yard",
    )

    orchestrator = AgentOrchestrator(db=db, llm=ProjectEchoLLM())

    controller_a = SimpleNamespace(
        active_project_id="ProjectA",
        orchestrator=orchestrator,
        job_manager=None,
    )
    result_a = run_mounted_chat_query(controller_a, "provide project scope summary")
    payload_a = _combined_answer_payload(result_a)

    assert result_a["mode"] == "answered"
    assert "Alpha Pump Room" in payload_a
    assert "Beta Chiller Yard" not in payload_a
    assert "LEAK DETECTED" not in payload_a

    controller_b = SimpleNamespace(
        active_project_id="ProjectB",
        orchestrator=orchestrator,
        job_manager=None,
    )
    result_b = run_mounted_chat_query(controller_b, "provide project scope summary")
    payload_b = _combined_answer_payload(result_b)

    assert result_b["mode"] == "answered"
    assert "Beta Chiller Yard" in payload_b
    assert "Alpha Pump Room" not in payload_b
    assert "LEAK DETECTED" not in payload_b


def test_mounted_runtime_isolates_two_project_roots_with_exclusive_facts(tmp_path):
    db_a = _build_truth_db(tmp_path / "ProjectA" / ".serapeum")
    db_b = _build_truth_db(tmp_path / "ProjectB" / ".serapeum")

    _insert_trusted_project_fact(
        db_a,
        project_id="ProjectA",
        fact_id="fact_alpha_root",
        statement="Alpha Pump Room",
    )
    _insert_trusted_project_fact(
        db_b,
        project_id="ProjectB",
        fact_id="fact_beta_root",
        statement="Beta Chiller Yard",
    )

    controller_a = SimpleNamespace(
        active_project_id="ProjectA",
        orchestrator=AgentOrchestrator(db=db_a, llm=ProjectEchoLLM()),
        job_manager=None,
    )
    result_a = run_mounted_chat_query(controller_a, "provide project scope summary")
    payload_a = _combined_answer_payload(result_a)

    assert result_a["mode"] == "answered"
    assert "Alpha Pump Room" in payload_a
    assert "Beta Chiller Yard" not in payload_a

    controller_b = SimpleNamespace(
        active_project_id="ProjectB",
        orchestrator=AgentOrchestrator(db=db_b, llm=ProjectEchoLLM()),
        job_manager=None,
    )
    result_b = run_mounted_chat_query(controller_b, "provide project scope summary")
    payload_b = _combined_answer_payload(result_b)

    assert result_b["mode"] == "answered"
    assert "Beta Chiller Yard" in payload_b
    assert "Alpha Pump Room" not in payload_b


def test_mounted_runtime_missing_project_still_returns_project_unavailable():
    controller = SimpleNamespace(
        active_project_id=None,
        orchestrator=AgentOrchestrator(db=_build_truth_db(Path(".serapeum_test_unused")), llm=ProjectEchoLLM()),
        job_manager=None,
    )

    result = run_mounted_chat_query(controller, "provide project scope summary")

    assert result["mode"] == "error"
    assert result["compliance_status"] == "PROJECT_UNAVAILABLE"
    assert "No active project is loaded" in result["answer"]

def test_mounted_trusted_fact_with_bad_archive_is_held_not_given_to_model(tmp_path):
    db=_build_truth_db(tmp_path/"project"/".serapeum")
    _insert_trusted_project_fact(db,project_id="ProjectA",fact_id="fact_alpha",statement="Alpha Pump Room")
    class Recorder(ProjectEchoLLM):
        def __init__(self): super().__init__(); self.calls=0
        def chat(self,*args,**kwargs): self.calls+=1; return super().chat(*args,**kwargs)
    model=Recorder()
    controller=SimpleNamespace(active_project_id="ProjectA",orchestrator=AgentOrchestrator(db=db,llm=model),job_manager=None)
    from src.infra.persistence.original_archive import resolve_archive
    version=db.execute("SELECT sha256,archive_relpath FROM file_versions").fetchone()
    original=resolve_archive(db.root_dir,version[0],version[1])
    saved=original.read_bytes()
    try:
        result=run_mounted_chat_query(controller,"provide project scope summary")
        assert result["mode"]=="answered" and "Alpha Pump Room" in _combined_answer_payload(result)
        calls=model.calls
        original.write_bytes(b"synthetic damage")
        bad=run_mounted_chat_query(controller,"provide project scope summary")
        assert bad["mode"]=="refused" and model.calls==calls and not bad["citations"]
        original.unlink()
        assert run_mounted_chat_query(controller,"provide project scope summary")["mode"]=="refused"
        assert model.calls==calls
        assert db.execute("SELECT COUNT(*) FROM facts WHERE fact_id='fact_alpha'").fetchone()[0]==1
        original.write_bytes(saved)
        result=run_mounted_chat_query(controller,"provide project scope summary")
        assert result["mode"]=="answered" and model.calls>calls
        print("TRUSTED_SOURCE_ARCHIVE: valid source governs, corrupt/missing source refused with no model call, fact preserved and restore works")
    finally:
        db.close_all_connections()
