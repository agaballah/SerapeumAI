"""Prove canonical global source ingestion and project-specific edition selection."""
from pathlib import Path
from types import SimpleNamespace
import hashlib
import json
import pytest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.rag_service import RAGService
from src.infra.persistence.database_manager import DatabaseManager
from src.reference_service.reference_manager import ReferenceManager
from src.tests.test_mounted_current_evidence import Recorder


def test_global_source_import_and_explicit_project_edition_selection(tmp_path):
    project=DatabaseManager(str(tmp_path/"project"/".serapeum"),project_id="A")
    project.upsert_project(project_id="A",name="A",root=str(tmp_path/"project"))
    global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    ctx={"db":project,"global_db":global_db,"manager":SimpleNamespace(submit=lambda j: (_ for _ in ()).throw(AssertionError("No project extraction for global reference")))}
    try:
        records=[]
        for edition,term in (("2024","BLUE-24"),("2026","GREEN-26")):
            source=tmp_path/f"synthetic-{edition}.txt"
            source.write_text(f"Synthetic code bearing requirement {term}. Not a real building code.",encoding="utf-8")
            result=IngestFileJob("import"+edition,"A",str(source),is_global=True,reference_meta={"code":"Synthetic demo code","edition":edition,"region":"Test","publisher":"Synthetic issuer","source_type":"CODE","share_confirmed":True}).run(ctx)
            assert result["status"]=="SUCCESS" and result["clause_spans"]==1,result
            std=global_db.get_standard(result["standard_id"])
            meta=json.loads(std["meta"])
            assert meta["edition"]==edition and meta["source_status"]=="CANDIDATE"
            assert hashlib.sha256((Path(global_db.root_dir)/meta["archive_relpath"]).read_bytes()).hexdigest()==meta["source_sha256"]
            records.append(result)
        assert project.execute("SELECT COUNT(*) FROM file_versions").fetchone()[0]==0
        assert global_db.execute("SELECT COUNT(*) FROM standards").fetchone()[0]==2
        assert len(global_db.search_standards("bearing"))==2
        rag=RAGService(project,global_db)
        llm=Recorder()
        controller=SimpleNamespace(active_project_id="A",db=project,orchestrator=AgentOrchestrator(db=project,llm=llm,rag=rag,global_db=global_db),job_manager=None)
        assert not rag.retrieve_context("bearing")
        assert run_mounted_chat_query(controller,"bearing")["mode"]=="refused" and not llm.prompts
        manager=ReferenceManager(project)
        chosen=manager.create_set("Project A references",meta={"project_id":"A"})
        manager.pin_standard("A",chosen["id"],global_db,records[0]["standard_id"])
        out=run_mounted_chat_query(controller,"bearing")
        assert out["supporting_only"] and "BLUE-24" in llm.prompts[-1] and "GREEN-26" not in llm.prompts[-1]
        assert out["citations"][0]["authority"]=="support_only"
        manager.pin_standard("A",chosen["id"],global_db,records[1]["standard_id"])
        out=run_mounted_chat_query(controller,"bearing")
        assert "GREEN-26" in llm.prompts[-1] and "BLUE-24" not in llm.prompts[-1]
        assert out["citations"][0]["file_version_id"]==records[1]["file_version_id"]
        assert [x["status"] for x in manager.get_active("A")["items"]]==["SUPERSEDED","SELECTED"]
        assert manager.retrieve_pinned_references("B",global_db,"bearing")==[]
        assert global_db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        print("Global reference acceptance: two immutable editions, no project writes on import, unselected refusal, project pin/supersession and exact source citation")
    finally:
        project.close_all_connections()
        global_db.close_all_connections()


def test_reference_scope_and_unknown_identity_hold(tmp_path):
    from src.compliance.standards_db import StandardsDatabase
    from src.reference_service.reference_authority import classify_scope
    assert classify_scope("client quotation.pdf")=="USER_PRIVATE_REUSABLE"
    assert classify_scope("local manual.pdf")=="GENERAL_REFERENCE"
    assert classify_scope("drawing A01.pdf")=="PROJECT_ONLY"
    private=tmp_path/"private.txt"
    private.write_text("CONFIDENTIAL example",encoding="utf-8")
    ref=tmp_path/"synthetic.txt"
    ref.write_text("Synthetic only: bearing 45. المساحة",encoding="utf-8")
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    project=DatabaseManager(str(tmp_path/"project"),project_id="A")
    project.upsert_project(project_id="A",name="A",root=str(tmp_path))
    try:
        db=StandardsDatabase(global_db.db_path)
        with pytest.raises(ValueError,match="explicit cross-project"):
            db.import_reference_document(private,code="DEMO",edition="2026",region="Test")
        assert global_db.execute("SELECT COUNT(*) FROM standards").fetchone()[0]==0
        held=db.import_reference_document(ref,code="DEMO",edition="UNKNOWN",region="UNKNOWN",
                 publisher="Test issuer",source_type="CODE",share_confirmed=True)
        assert held["status"]=="PARTIAL" and held["holds"]
        manager=ReferenceManager(project)
        chosen=manager.create_set("A",meta={"project_id":"A"})
        with pytest.raises(ValueError,match="identity"):
            manager.pin_standard("A",chosen["id"],global_db,held["standard_id"])
        assert manager.retrieve_pinned_references("A",global_db,"bearing")==[]
        declared=db.import_reference_document(ref,code="DEMO",edition="2026",region="Test",
                 publisher="Test issuer",source_type="CODE",share_confirmed=True)
        assert declared["status"]=="SUCCESS"
        manager.pin_standard("A",chosen["id"],global_db,declared["standard_id"])
        from src.application.services.file_inspector_presentation import build_file_inspector_payload
        view=build_file_inspector_payload(global_db,file_version_id=declared["file_version_id"])
        assert "Test issuer" in view["consolidated_review"] and "bearing 45" in view["raw_deterministic_extraction"]
        rows=manager.retrieve_pinned_references("A",global_db,"المساحة")
        assert rows and rows[0]["publisher"]=="Test issuer" and rows[0]["edition"]=="2026"
        assert rows[0]["region"]=="Test" and rows[0]["source_sha256"]==hashlib.sha256(ref.read_bytes()).hexdigest()
        assert rows[0]["applicability"]=="ENGINEER_SELECTED_REVIEW_ONLY"
        # Source metadata mismatch, not silently promoted.
        with pytest.raises(ValueError,match="different declared"):
            db.import_reference_document(ref,code="DEMO",edition="2027",region="Test",
                 publisher="Test issuer",source_type="CODE",share_confirmed=True)
        assert global_db.execute("SELECT COUNT(*) FROM standards").fetchone()[0]==2
        # Selection of exact bytes cannot authorize a clause with missing or
        # different source digest even if the global row retains the standard id.
        global_db.execute("UPDATE clauses SET meta='{}' WHERE standard_id=?",(declared["standard_id"],))
        global_db.commit()
        assert manager.retrieve_pinned_references("A",global_db,"bearing")==[]
    finally:
        project.close_all_connections()
        global_db.close_all_connections()


def test_conflicting_clauses_are_held_not_selected(tmp_path):
    from src.compliance.standards_db import StandardsDatabase
    ref=tmp_path/"synthetic.json"
    ref.write_text(json.dumps({"clauses":[{"path":"A.1","text":"Conflicting limit 45"},
        {"path":"A.1","text":"Conflicting limit 125"},{"path":"A.2","text":"Independent bearing reference"}]}))
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    project=DatabaseManager(str(tmp_path/"project"),project_id="A")
    project.upsert_project(project_id="A",name="A",root=str(tmp_path))
    try:
        imported=StandardsDatabase(global_db.db_path).import_reference_document(ref,code="Synthetic conflict",
                 edition="2026",region="Test",publisher="Synthetic issuer",source_type="CODE",share_confirmed=True)
        assert imported["status"]=="PARTIAL" and any("Conflicting supplied locator" in h for h in imported["holds"])
        manager=ReferenceManager(project)
        chosen=manager.create_set("A",meta={"project_id":"A"})
        manager.pin_standard("A",chosen["id"],global_db,imported["standard_id"])
        assert not manager.retrieve_pinned_references("A",global_db,"limit")
        assert manager.retrieve_pinned_references("A",global_db,"bearing")
        assert global_db.execute("SELECT COUNT(*) FROM clauses").fetchone()[0]==1
    finally:
        project.close_all_connections()
        global_db.close_all_connections()

def test_project_intake_classifies_without_cross_project_promotion(tmp_path):
    from src.tests.test_real_legacy_office import run_ingest
    files=[]
    for name in ("quotation.txt","practice manual.txt","drawing note.txt"):
        path=tmp_path/name
        path.write_text("Synthetic note "+name,encoding="utf-8")
        files.append(path)
    db=run_ingest(tmp_path,files)
    try:
        expected={"quotation.txt":"USER_PRIVATE_REUSABLE","practice manual.txt":"GENERAL_REFERENCE","drawing note.txt":"PROJECT_ONLY"}
        for path in files:
            row=db.execute("""SELECT er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON er.file_version_id=fv.file_version_id
                WHERE fv.source_path=?""",(str(path),)).fetchone()
            info=json.loads(row[0])
            assert info["scope_suggestion"]==expected[path.name] and info["storage_scope"]=="PROJECT_ONLY"
            assert info["scope_decision"]=="NOT_PROMOTED"
    finally:
        db.close_all_connections()


def test_actual_worker_and_mounted_reference_db_share_identity(tmp_path):
    from src.application.jobs.manager import JobManager
    from src.tests.test_model_independent_sync import until
    project=DatabaseManager(str(tmp_path/"project"),project_id="A")
    project.upsert_project(project_id="A",name="A",root=str(tmp_path))
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    worker=JobManager(project,"A",global_db=global_db)
    worker.register_handler(IngestFileJob)
    source=tmp_path/"synthetic-reference.txt"
    source.write_text("Bearing test exact source.",encoding="utf-8")
    try:
        worker.start()
        worker.submit(IngestFileJob("actual-global-job","A",str(source),is_global=True,
            reference_meta={"code":"Synthetic actual worker","edition":"2026","region":"Test",
                            "publisher":"Synthetic issuer","source_type":"CODE","share_confirmed":True}))
        until(lambda:project.execute("SELECT status FROM job_queue WHERE job_id='actual-global-job'").fetchone()[0] in ("COMPLETED","FAILED"),timeout=30)
        status=project.execute("SELECT status,error_text FROM job_queue WHERE job_id='actual-global-job'").fetchone()
        assert status[0]=="COMPLETED",tuple(status)
        found=global_db.search_standards("Bearing")
        assert len(found)==1 and found[0]["standard_title"]=="Synthetic actual worker"
        assert project.execute("SELECT COUNT(*) FROM file_versions").fetchone()[0]==0
    finally:
        worker.stop()
        project.close_all_connections()
        global_db.close_all_connections()
