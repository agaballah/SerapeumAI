"""Mounted native revision workflow with independent original-text oracle."""
import hashlib
import json
from types import SimpleNamespace
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

import pytest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.extract_job import ExtractJob
from src.application.services.engineering_context import set_engineering_context
from src.application.services.engineering_document_workflow import review_revision_workflow
from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService
from src.infra.persistence.database_manager import DatabaseManager
from src.tests.test_model_independent_sync import create_manager,statuses,until

def run_ingest(root,files):
    # General worker fixture: same basenames must have distinct job IDs.
    # A native PDF can persist an intentionally DEFERRED analysis job.
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(root))
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(root/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            for f in files:
                manager.submit(IngestFileJob(uuid4().hex,"offline",str(f)))
            def done():
                rows=statuses(db)
                extracted=db.execute("SELECT status FROM extraction_runs").fetchall()
                return rows if len(extracted)==len(files) and rows and not any(r[1] in ("PENDING","RUNNING") for r in rows) else None
            rows=until(done,timeout=60)
            assert not any(r[1]=="FAILED" for r in rows),rows
            manager.stop()
        return db
    except Exception:
        manager.stop();db.close_all_connections()
        raise

def replace(db,path,text):
    path.write_text(text,encoding="utf-8")
    jobs=[]
    IngestFileJob(uuid4().hex,"offline",str(path)).run({"db":db,"manager":SimpleNamespace(submit=jobs.append)})
    for job in list(jobs):
        if isinstance(job,ExtractJob):job.run({"db":db,"manager":SimpleNamespace(submit=jobs.append)})

def test_native_revision_mounted_exact_difference_review_and_holds(tmp_path):
    source=tmp_path/"Scope.txt"
    initial="Clause 1: Keep access.\nClause 2: Area 45 m2.\nClause 3: Old method."
    updated="Clause 1: Keep access.\nClause 2: Area 125 m2.\nClause 4: New method."
    source.write_text(initial,encoding="utf-8")
    oldsha=hashlib.sha256(source.read_bytes()).hexdigest()
    sibling=tmp_path/"other"/"Scope.txt";sibling.parent.mkdir()
    sibling.write_text("Unrelated scope 999 m2.",encoding="utf-8")
    db=run_ingest(tmp_path,[source,sibling])
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    def controller(db):
        return SimpleNamespace(active_project_id="offline",db=db,
            orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
    try:
        ctx=set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic test")
        c=controller(db)
        query=f"Compare latest and prior revisions of {source}."
        hold=run_mounted_chat_query(c,query)["engineering_work_run"]
        assert hold["state"]=="HOLD" and "Prior revision unavailable" in hold["reason"]
        replace(db,source,updated)
        newsha=hashlib.sha256(source.read_bytes()).hexdigest()
        hold=run_mounted_chat_query(c,"Compare latest and prior revisions of Scope.txt.")["engineering_work_run"]
        assert hold["state"]=="HOLD" and "multiple" in hold["reason"]
        work=run_mounted_chat_query(c,query)["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        assert work["request_envelope"]["journey"]=="U02" and work["request_envelope"]["transitions"][-1]["stage"]=="PROPOSED"
        assert [i["source_sha256"] for i in work["inputs"]]==[oldsha,newsha]
        issues=work["result"]["issues"]
        assert len(issues)==1
        assert [r["text"] for r in issues[0]["prior"]]==initial.splitlines()[1:]
        assert [r["text"] for r in issues[0]["current"]]==updated.splitlines()[1:]
        assert issues[0]["decision"]=="UNRESOLVED" and "999" not in json.dumps(work["result"])
        assert work["can_govern_truth"] is False and work["result"]["comparison_scope"]=="NATIVE_TEXT_ONLY"
        run=work["run_id"]
        db.close_all_connections()
        reopened=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline");c=controller(reopened)
        try:
            assert json.loads(reopened.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(run,)).fetchone()[0])==work
            assert review_revision_workflow(reopened,"offline",run,"APPROVE","Text differences reviewed, engineering decision unresolved")["decision"]=="APPROVE"
            second=run_mounted_chat_query(c,query)["engineering_work_run"]
            assert second["state"]=="PROPOSED"
            replace(reopened,source,updated+"\nClause 5: Third issue.")
            with pytest.raises(ValueError,match="Source revision changed"):
                review_revision_workflow(reopened,"offline",second["run_id"],"APPROVE","Obsolete comparison")
            # Corrupt only a synthetic historical archive: never fall back to
            # current original or a sibling with the same basename.
            prior=verified_inspector_archive(reopened,resolve_inspector_version(reopened,file_version_id=newsha))
            prior.unlink()
            held=run_mounted_chat_query(c,query)["engineering_work_run"]
            assert held["state"]=="HOLD" and held["result"] is None
            assert "SHA-256" in held["reason"]
            assert source.read_text()==updated+"\nClause 5: Third issue."
            assert sibling.read_text()=="Unrelated scope 999 m2."
            assert reopened.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
            assert reopened.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        finally:reopened.close_all_connections()
    finally:
        db.close_all_connections();global_db.close_all_connections()

def test_native_pdf_revision_source_locator(tmp_path):
    import fitz
    path=tmp_path/"Specification.pdf"
    def make(text):
        if path.exists():path.unlink()
        with fitz.open() as doc:
            page=doc.new_page()
            page.insert_text((70,70),text)
            doc.save(path)
    make("Clause 8.01: Concrete strength 25 MPa.")
    old=hashlib.sha256(path.read_bytes()).hexdigest()
    db=run_ingest(tmp_path,[path])
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic PDF test")
        make("Clause 8.01: Concrete strength 35 MPa.")
        new=hashlib.sha256(path.read_bytes()).hexdigest()
        jobs=[]
        IngestFileJob(uuid4().hex,"offline",str(path)).run({"db":db,"manager":SimpleNamespace(submit=jobs.append)})
        for job in list(jobs):
            if isinstance(job,ExtractJob):job.run({"db":db,"manager":SimpleNamespace(submit=jobs.append)})
        c=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
        work=run_mounted_chat_query(c,"Compare latest and prior revisions of Specification.pdf.")["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        first=work["result"]["issues"][0]
        assert first["prior"]==[{"location":"PDF page 1, native text line 1","text":"Clause 8.01: Concrete strength 25 MPa."}]
        assert first["current"]==[{"location":"PDF page 1, native text line 1","text":"Clause 8.01: Concrete strength 35 MPa."}]
        assert [i["source_sha256"] for i in work["inputs"]]==[old,new]
        assert work["result"]["applicability"]=="UNRESOLVED" and not work["can_govern_truth"]
        assert hashlib.sha256(path.read_bytes()).hexdigest()==new
    finally:db.close_all_connections()
