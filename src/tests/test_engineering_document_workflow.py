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
from src.application.services.engineering_document_workflow import review_revision_workflow, review_requirement_workflow
from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.engineering_review_state import saved_review_currentness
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
            assert saved_review_currentness(reopened,global_db,"offline",run)["can_approve"]
            assert review_revision_workflow(reopened,"offline",run,"APPROVE","Text differences reviewed, engineering decision unresolved")["decision"]=="APPROVE"
            assert saved_review_currentness(reopened,global_db,"offline",run)["can_save_deliverables"]
            from src.tests.review_decision_contract import assert_decisions
            assert_decisions(reopened,global_db,run,lambda:run_mounted_chat_query(c,query)["engineering_work_run"],
                 lambda rid,decision,note:review_revision_workflow(reopened,"offline",rid,decision,note,global_db=global_db))
            second=run_mounted_chat_query(c,query)["engineering_work_run"]
            assert second["state"]=="PROPOSED"
            replace(reopened,source,updated+"\nClause 5: Third issue.")
            historical=saved_review_currentness(reopened,global_db,"offline",run)
            assert historical["state"]=="REVIEW_REQUIRED" and historical["historical_decision"]=="APPROVE" and not historical["can_export"]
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

@pytest.mark.parametrize("backend", ["pymupdf", "pdfium"])
def test_native_pdf_revision_source_locator(tmp_path, backend):
    import fitz
    if backend == "pdfium":
        pytest.importorskip("pypdfium2")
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
        query="Compare latest and prior revisions of Specification.pdf."
        if backend == "pdfium":
            from src.application.services.engineering_document_workflow import run_revision_workflow
            work=run_revision_workflow(db,None,"offline",query,pdf_backend="pdfium")["engineering_work_run"]
        else:
            work=run_mounted_chat_query(c,query)["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        if backend == "pdfium":
            assert work["result"]["pdf_backend"]=="pdfium"
            result=review_revision_workflow(db,"offline",work["run_id"],"APPROVE","Review exact synthetic differences")
            assert result["decision"]=="APPROVE" and not result["can_govern_truth"]
        first=work["result"]["issues"][0]
        assert first["prior"]==[{"location":"PDF page 1, native text line 1","text":"Clause 8.01: Concrete strength 25 MPa."}]
        assert first["current"]==[{"location":"PDF page 1, native text line 1","text":"Clause 8.01: Concrete strength 35 MPa."}]
        assert [i["source_sha256"] for i in work["inputs"]]==[old,new]
        assert work["result"]["applicability"]=="UNRESOLVED" and not work["can_govern_truth"]
        assert hashlib.sha256(path.read_bytes()).hexdigest()==new
    finally:db.close_all_connections()


def test_requirement_selected_edition_literal_conflict_and_stale_review(tmp_path):
    from src.compliance.standards_db import StandardsDatabase
    from src.reference_service.reference_manager import ReferenceManager
    from src.application.services.engineering_document_workflow import review_requirement_workflow
    source=tmp_path/"Concrete.txt"
    source.write_text("Concrete strength requirement: 25 MPa.",encoding="utf-8")
    old_project=hashlib.sha256(source.read_bytes()).hexdigest()
    db=run_ingest(tmp_path,[source])
    global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    class Planner:
        def __init__(self,invalid=False):self.invalid=invalid
        def chat_json(self,*,user,**kwargs):
            data=json.loads(user)
            assert len(data["project_choices"])>1
            project_token=next(k for k,v in data["project_choices"].items() if "25 MPa" in v["text"])
            ref_token=next(iter(data["selected_reference_choices"]))
            return {"project_token":project_token,"reference_token":"R999" if self.invalid else ref_token}
    try:
        imports=[]
        for edition,value in (("2024",20),("2026",35)):
            path=tmp_path/f"standard-{edition}.txt"
            path.write_text(f"Concrete strength requirement: {value} MPa. Synthetic standard.",encoding="utf-8")
            imports.append(StandardsDatabase(global_db.db_path).import_reference_document(path,code="Synthetic concrete",edition=edition,
                           region="Test",publisher="Synthetic issuer",source_type="CODE",share_confirmed=True))
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic fixture")
        def controller(llm=None):
            return SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=llm,rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
        query="Find the applicable requirement for concrete strength in the project and selected code."
        c=controller()
        assert run_mounted_chat_query(c,query)["engineering_work_run"]["state"]=="HOLD"
        refs=ReferenceManager(db);selection=refs.create_set("Selected references",meta={"project_id":"offline"})
        refs.pin_standard("offline",selection["id"],global_db,imports[1]["standard_id"])
        response=run_mounted_chat_query(c,query);work=response["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        assert work["inputs"][0]["source_sha256"]==old_project
        assert work["references"][0]["edition"]=="2026" and "35 MPa" in work["references"][0]["method_quote"]
        assert "20 MPa" not in response["answer"] and "25 MPa" in response["answer"]
        assert work["result"]["issues"]==[{"unit":"mpa","project_value":"25","reference_value":"35","classification":"POTENTIAL_NUMERIC_CONFLICT_REVIEW_ONLY"}]
        assert work["result"]["decision"]=="UNRESOLVED" and work["can_govern_truth"] is False
        assert work["request_envelope"]["journey"]=="U01" and work["request_envelope"]["method_authority"]=="HOLD"
        assert review_requirement_workflow(db,global_db,"offline",work["run_id"],"APPROVE","Reviewed evidence only")["decision"]=="APPROVE"
        from src.tests.review_decision_contract import assert_decisions
        assert_decisions(db,global_db,work["run_id"],lambda:run_mounted_chat_query(c,query)["engineering_work_run"],
             lambda rid,decision,note:review_requirement_workflow(db,global_db,"offline",rid,decision,note))
        stale=run_mounted_chat_query(c,query)["engineering_work_run"]
        refs.pin_standard("offline",selection["id"],global_db,imports[0]["standard_id"])
        with pytest.raises(ValueError,match="not selected|changed"):
            review_requirement_workflow(db,global_db,"offline",stale["run_id"],"APPROVE","Obsolete edition")
        earlier=run_mounted_chat_query(c,query)["engineering_work_run"]
        assert earlier["state"]=="PROPOSED" and earlier["references"][0]["edition"]=="2024"
        # A second current project source creates ambiguity. The bounded model
        # may select exact tokens only, never invent a reference token.
        other=tmp_path/"Other.txt"
        replace(db,other,"Concrete strength requirement: 50 MPa.")
        missing=run_mounted_chat_query(c,query)["engineering_work_run"]
        assert missing["state"]=="HOLD" and "Several source candidates" in missing["reason"]
        invalid=run_mounted_chat_query(controller(Planner(True)),query)["engineering_work_run"]
        assert invalid["state"]=="HOLD" and not invalid["result"] and not invalid["references"]
        response=run_mounted_chat_query(controller(Planner()),query)
        picked=response["engineering_work_run"]
        assert picked["state"]=="HOLD" and picked["inputs"][0]["source_sha256"]==old_project
        assert picked["references"][0]["edition"]=="2024"
        assert picked["project_source_review"]["reason"]=="POSSIBLE_PROJECT_SOURCE_DISAGREEMENT"
        related=picked["project_source_review"]["assertions"][0]["matches"]
        assert {m["relation"] for m in related}=={"EXACT_TEXT","POSSIBLE_DIFFERING_VALUE"}
        assert "50 MPa" in response["answer"] and "25 MPa" in response["answer"]
        with pytest.raises(ValueError,match="Related project source evidence changed"):
            review_requirement_workflow(db,global_db,"offline",earlier["run_id"],"APPROVE","Old comparison")
        with pytest.raises(ValueError,match="No proposed"):
            review_requirement_workflow(db,global_db,"offline",picked["run_id"],"APPROVE","Ignore disagreement")
        replace(db,other,"Concrete strength requirement: 25 MPa.")
        resolved=run_mounted_chat_query(controller(Planner()),query)["engineering_work_run"]
        assert resolved["state"]=="PROPOSED" and resolved["project_source_review"]["status"]=="REVIEW_ONLY"
        assert review_requirement_workflow(db,global_db,"offline",resolved["run_id"],"APPROVE","Reviewed matching source evidence")["decision"]=="APPROVE"
        # Intake may create exact source assertion candidates. The review
        # workflow must never create or certify governing facts.
        assert db.execute("SELECT COUNT(*) FROM facts WHERE fact_type<>'project.assertion.numeric' OR status<>'CANDIDATE'").fetchone()[0]==0
        assert source.read_text()=="Concrete strength requirement: 25 MPa."
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:db.close_all_connections();global_db.close_all_connections()


def test_explicit_requirement_keeps_code_and_review_method_separate_and_exact(tmp_path):
    from src.application.services.procedure_catalog import adopt
    from src.compliance.standards_db import StandardsDatabase
    from src.reference_service.reference_manager import ReferenceManager

    source=tmp_path/"Project.txt"
    source.write_text("Concrete strength requirement: 25 MPa.",encoding="utf-8")
    db=run_ingest(tmp_path,[source])
    global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",
                            substage="Concept estimate",reason="Synthetic test")
    manager=ReferenceManager(db)
    selection=manager.create_set("Selected references",meta={"project_id":"offline"})
    standards=StandardsDatabase(global_db.db_path)
    def pin(name,edition,kind,text):
        path=tmp_path/f"{name}-{edition}.txt"
        path.write_text(text,encoding="utf-8")
        standard_id=standards.import_reference_document(path,code=name,edition=edition,region="Test",
            publisher="Synthetic authority",source_type=kind,share_confirmed=True)["standard_id"]
        manager.pin_standard("offline",selection["id"],global_db,standard_id)
        locator=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(standard_id,)).fetchone()[0]
        return {"standard_id":standard_id,"path":locator}
    def bind(target,ref):
        return adopt(db,global_db,"offline",target,ref["standard_id"],ref["path"],
                     reason="Explicit synthetic test binding",confirmed=True)
    try:
        code=pin("CODE","1","CODE","Concrete strength requirement: 35 MPa.")
        method=pin("METHOD","1","TECHNIQUE","Compare exact units and record source conflicts.")
        ethical=pin("ETHICS","1","ETHICS","Disclose assumptions and avoid false certification.")
        practice=pin("PRACTICE","1","PRACTICE","Keep current sources and stop if evidence is missing.")
        bind("ETHICS",ethical)
        bind("PRACTICE",practice)
        controller=SimpleNamespace(active_project_id="offline",db=db,
            orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,global_db),global_db=global_db),
            job_manager=None)
        query="Find the applicable requirement in the project and selected code: concrete strength"
        def request(ref):
            return run_mounted_chat_query(controller,query,governing_reference=ref)["engineering_work_run"]
        missing=request(code)
        assert missing["state"]=="HOLD" and missing["reference_roles"]["method"]["state"]=="HOLD"
        assert missing["reference_roles"]["governing"]["state"]=="SELECTED_REVIEW_ONLY"
        bind("U01",method)
        unsupported=request(method)
        assert unsupported["state"]=="HOLD" and unsupported["reference_roles"]["governing"]["state"]=="HOLD"
        assert unsupported["reference_roles"]["method"]["state"]=="BOUND_REVIEW_ONLY"
        work=request(code)
        assert work["state"]=="PROPOSED" and not work["can_govern_truth"],work
        for wording in ("What does the project specification and selected code say about concrete strength?",
                        "راجع مواصفات المشروع والكود بخصوص Concrete strength"):
            normal=run_mounted_chat_query(controller,wording,governing_reference=code)
            assert normal["task_interpretation"]["route"]=="U01",normal
            assert normal["engineering_work_run"]["result"]==work["result"]
            assert normal["engineering_work_run"]["reference_roles"]==work["reference_roles"]
        for text in ("Does the project specification comply with the code about concrete strength?",
                     "What does the project specification and selected code say about concrete strength in Missing.txt?"):
            normal=run_mounted_chat_query(controller,text,governing_reference=code)
            assert normal["mode"]=="refused",normal
        roles=work["reference_roles"]
        assert roles["governing"]["source"]["standard_id"]==code["standard_id"]
        assert roles["method"]["source"]["standard_id"]==method["standard_id"]
        assert work["result"]["issues"]==[{"unit":"mpa","project_value":"25","reference_value":"35",
                                           "classification":"POTENTIAL_NUMERIC_CONFLICT_REVIEW_ONLY"}]
        assert review_requirement_workflow(db,global_db,"offline",work["run_id"],"APPROVE","Review only")["decision"]=="APPROVE"
        updated=pin("METHOD","2","TECHNIQUE","Revised synthetic method.")
        assert saved_review_currentness(db,global_db,"offline",work["run_id"])["state"]=="REVIEW_REQUIRED"
        with pytest.raises(ValueError,match="Review method changed"):
            review_requirement_workflow(db,global_db,"offline",work["run_id"],"APPROVE","Stale method")
        stale_method=request(code)
        assert stale_method["state"]=="HOLD" and stale_method["reference_roles"]["method"]["state"]=="HOLD"
        assert stale_method["reference_roles"]["governing"]["state"]=="SELECTED_REVIEW_ONLY"
        bind("U01",updated)
        pin("CODE","2","CODE","Concrete strength requirement: 38 MPa.")
        stale_code=request(code)
        assert stale_code["state"]=="HOLD" and stale_code["reference_roles"]["governing"]["state"]=="HOLD"
        assert stale_code["reference_roles"]["method"]["state"]=="BOUND_REVIEW_ONLY"
        # Intake may create exact source assertion candidates. The review
        # workflow must never create or certify governing facts.
        assert db.execute("SELECT COUNT(*) FROM facts WHERE fact_type<>'project.assertion.numeric' OR status<>'CANDIDATE'").fetchone()[0]==0
    finally:db.close_all_connections();global_db.close_all_connections()


def test_mounted_requirement_cross_format_conflict_and_saved_source_review(tmp_path):
    from src.tests.test_fact_source_review import pdf,docx,intake,LINE,DIFFERENT
    from src.compliance.standards_db import StandardsDatabase
    from src.reference_service.reference_manager import ReferenceManager
    root=tmp_path/"project";root.mkdir()
    drawing=root/"Door schedule.pdf"
    spec=root/"Specification.docx"
    first=pdf(drawing,[LINE])
    second=docx(spec,LINE)
    db=run_ingest(root,[drawing,spec])
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    class Planner:
        def chat_json(self,*,user,**kwargs):
            data=json.loads(user)
            key=next(k for k,v in data["project_choices"].items() if LINE in v["text"])
            return {"project_token":key,"reference_token":next(iter(data["selected_reference_choices"]))}
    try:
        standard=tmp_path/"standard.txt";standard.write_text(LINE,encoding="utf-8")
        ref=StandardsDatabase(global_db.db_path).import_reference_document(standard,
            code="Synthetic door requirement",edition="1",region="Test",publisher="Synthetic issuer",source_type="CODE",share_confirmed=True)
        refs=ReferenceManager(db);selection=refs.create_set("Selected",meta={"project_id":"offline"})
        refs.pin_standard("offline",selection["id"],global_db,ref["standard_id"])
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic fixture")
        controller=SimpleNamespace(active_project_id="offline",db=db,
            orchestrator=AgentOrchestrator(db=db,llm=Planner(),rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
        query="Find applicable requirement in the project and selected code: Door D-01 clear width"
        response=run_mounted_chat_query(controller,query)
        work=response["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        sources=work["project_source_review"]["assertions"][0]["matches"]
        assert {m["file_version_id"] for m in sources}=={first,second}
        assert {m["location_label"] for m in sources}=={"Page 1","Paragraph 1"}
        assert "Exact wording" in response["answer"]
        saved=json.loads(db.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(work["run_id"],)).fetchone()[0])
        assert saved["project_source_review"]==work["project_source_review"]
        from src.application.services.engineering_dossier import export_engineering_dossier,can_draft_clarification
        from src.application.services.chat_answer_presentation import build_engineering_presentation
        from src.application.services.project_backup import create_backup,restore_backup
        import csv
        proposed=export_engineering_dossier(db,global_db,"offline",work["run_id"],project_output="Working")
        assert json.loads((root/proposed["relative_path"]/"dossier.json").read_bytes())["project_source_review"]==work["project_source_review"]
        assert saved_review_currentness(db,global_db,"offline",work["run_id"])["can_approve"]
        assert review_requirement_workflow(db,global_db,"offline",work["run_id"],"APPROVE","Evidence reviewed")["decision"]=="APPROVE"
        assert saved_review_currentness(db,global_db,"offline",work["run_id"])["can_save_deliverables"]
        delivered=export_engineering_dossier(db,global_db,"offline",work["run_id"],project_output="Deliverables")
        with (root/delivered["relative_path"]/"dossier.csv").open(encoding="utf-8-sig",newline="") as f:
            exported=[json.loads(r[2]) for r in csv.reader(f) if r[0]=="project_source_review" and r[1] in ("1.1","1.2")]
        assert {m["file_version_id"] for m in exported}=={first,second}
        # Corruption in the other matching source prevents approval even
        # though the selected source's hash remains intact.
        selected=work["inputs"][0]["file_version_id"]
        counterpart=second if selected==first else first
        archived=verified_inspector_archive(db,resolve_inspector_version(db,file_version_id=counterpart))
        preserved=archived.read_bytes();archived.write_bytes(b"corrupt")
        with pytest.raises(ValueError,match="Related project source evidence changed"):
            review_requirement_workflow(db,global_db,"offline",work["run_id"],"APPROVE","Ignore missing source")
        archived.write_bytes(preserved)
        changed=docx(spec,DIFFERENT)
        intake(db,spec)
        with pytest.raises(ValueError,match="changed"):
            review_requirement_workflow(db,global_db,"offline",work["run_id"],"APPROVE","Obsolete comparison")
        held=run_mounted_chat_query(controller,query)
        assert held["engineering_work_run"]["state"]=="HOLD",held
        assert "900 mm" in held["answer"] and "1000 mm" in held["answer"]
        matches=held["engineering_work_run"]["project_source_review"]["assertions"][0]["matches"]
        assert {m["file_version_id"] for m in matches}=={first,changed}
        assert len(db.execute("SELECT * FROM engineering_work_reviews").fetchall())==1
        with pytest.raises(ValueError,match="changed"):
            export_engineering_dossier(db,global_db,"offline",work["run_id"],project_output="Deliverables")
        held_work=held["engineering_work_run"]
        card=build_engineering_presentation(held_work,held["answer"])
        assert "900 mm" in card["main_answer_text"] and "1000 mm" in card["main_answer_text"]
        assert any(s["title"]=="Current related source assertions" for s in card["sections"])
        assert can_draft_clarification(held_work)
        status=saved_review_currentness(db,global_db,"offline",held_work["run_id"])
        assert status["state"]=="CURRENT_CLARIFICATION" and status["can_clarify"] and not status["can_approve"]
        past=saved_review_currentness(db,global_db,"offline",work["run_id"])
        assert past["state"]=="REVIEW_REQUIRED" and past["historical_decision"]=="APPROVE" and not past["can_export"]
        with pytest.raises(ValueError,match="Working"):
            export_engineering_dossier(db,global_db,"offline",held_work["run_id"],project_output="Deliverables",clarification=True)
        with pytest.raises(ValueError,match="proposed"):
            export_engineering_dossier(db,global_db,"offline",held_work["run_id"],project_output="Working")
        draft=export_engineering_dossier(db,global_db,"offline",held_work["run_id"],project_output="Working",clarification=True)
        assert draft["status"]=="DRAFT_CLARIFICATION_NOT_ISSUED" and draft["relative_path"].startswith("Working/")
        controller.global_db=global_db
        chat_draft=run_mounted_chat_query(controller,"Draft RFI for latest engineering review.")
        assert chat_draft["artifact_receipt"]==draft
        ordinary=run_mounted_chat_query(controller,"Export latest review as Word and Excel.")
        assert ordinary["mode"]=="refused" and "proposed" in ordinary["answer"]
        email=run_mounted_chat_query(controller,"Draft email for latest engineering review.")
        assert email["artifact_receipt"]["status"]=="DRAFT_EMAIL_NOT_SENT"
        email_text=(root/email["artifact_receipt"]["relative_path"]/"email_draft.txt").read_text()
        assert "900 mm" in email_text and "1000 mm" in email_text and "NOT SENT" in email_text
        path=root/draft["relative_path"]
        text=(path/"clarification.txt").read_text(encoding="utf-8")
        from docx import Document
        saved_draft=Document(path/"clarification.docx")
        assert [p.text for p in saved_draft.paragraphs]==text.splitlines()
        assert "NOT ISSUED" in saved_draft.paragraphs[0].text
        assert (path/"review.xlsx").is_file()
        assert "900 mm" in text and "1000 mm" in text and "NOT ISSUED" in text
        assert "Page 1" in text and "Paragraph 1" in text and first in text and changed in text
        assert hashlib.sha256((path/"clarification.txt").read_bytes()).hexdigest()==draft["sha256"]["clarification.txt"]
        assert json.loads((path/"dossier.json").read_bytes())["project_source_review"]==held_work["project_source_review"]
        assert export_engineering_dossier(db,global_db,"offline",held_work["run_id"],project_output="Working",clarification=True)==draft
        # Exact saved project backup, displaced original folder, and restore:
        # no re-import, no added approval, same draft identity.
        backups=tmp_path/"backups";backups.mkdir()
        saved=create_backup(root,db.db_path,backups)
        db.close_all_connections()
        root.rename(tmp_path/"displaced")
        restore_backup(saved,root)
        restored=DatabaseManager(str(root/".serapeum"),project_id="offline")
        try:
            assert export_engineering_dossier(restored,global_db,"offline",held_work["run_id"],project_output="Working",clarification=True)==draft
            assert (root/draft["relative_path"]/"clarification.txt").read_text(encoding="utf-8")==text
            docx(spec,"Door D-01 clear width: shall be 1100 mm.")
            intake(restored,spec)
            with pytest.raises(ValueError,match="changed"):
                export_engineering_dossier(restored,global_db,"offline",held_work["run_id"],project_output="Working",clarification=True)
            assert (root/draft["relative_path"]/"clarification.txt").read_text(encoding="utf-8")==text
        finally:
            restored.close_all_connections()
    finally:
        db.close_all_connections();global_db.close_all_connections()


def test_explicit_pair_docx_native_review_and_currentness(tmp_path):
    from docx import Document
    from src.application.services.engineering_document_workflow import PAIR_METHOD,PAIR_FACT
    from src.application.services.fact_source_review import fact_source_review
    from src.domain.facts.repository import FactRepository
    p=tmp_path/"Spec_R1.docx";q=tmp_path/"Spec_R2.docx"
    for path,value in ((p,"25 MPa"),(q,"35 MPa")):
        d=Document();d.add_paragraph("Concrete strength: "+value)
        t=d.add_table(rows=1,cols=2);t.cell(0,0).text="Cover";t.cell(0,1).text="40 mm";d.save(path)
    db=run_ingest(tmp_path,[p,q])
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Str",stage="TENDER",substage="Tender",reason="Test")
        c=SimpleNamespace(active_project_id="offline",db=db,global_db=global_db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,global_db),global_db=global_db),job_manager=None,project_root=str(tmp_path))
        query='Compare prior revision "Spec_R1.docx" with current revision "Spec_R2.docx" as native text.'
        res=run_mounted_chat_query(c,query);w=res["engineering_work_run"]
        assert w["state"]=="PROPOSED",res["answer"]
        assert w["result"]["comparison_scope"]==PAIR_METHOD
        assert len(w["result"]["issues"])==1
        issue=w["result"]["issues"][0];assert issue["prior"]==[{"location":"Paragraph 1","text":"Concrete strength: 25 MPa"}]
        assert issue["current"]==[{"location":"Paragraph 1","text":"Concrete strength: 35 MPa"}]
        assert res["artifact_receipt"]["status"]=="PROPOSED_REVIEW_ONLY"
        fid=db.execute("SELECT fact_id FROM facts WHERE fact_type=?",(PAIR_FACT,)).fetchone()[0]
        assert fact_source_review(db,fid)["status"]=="REVIEW_ONLY"
        assert not FactRepository(db).certify_fact(fid)
        assert not saved_review_currentness(db,global_db,"offline",w["run_id"])["can_approve"]
        # Live file is changed even before the next intake.
        p.write_bytes(p.read_bytes()+b" ")
        assert fact_source_review(db,fid)["status"]=="HOLD"
        assert not saved_review_currentness(db,global_db,"offline",w["run_id"])["can_export"]
    finally:global_db.close_all_connections();db.close_all_connections()
