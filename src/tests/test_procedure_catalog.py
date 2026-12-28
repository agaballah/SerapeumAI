"""Source-bound procedure catalog and professional policy selection; synthetic only."""
from types import SimpleNamespace
import pytest
import os
from src.application.jobs.ingest_file_job import IngestFileJob
from src.infra.persistence.database_manager import DatabaseManager
from src.reference_service.reference_manager import ReferenceManager
from src.application.services.engineering_context import set_engineering_context
from src.application.services.procedure_catalog import adopt,status,resolve_reference_roles,PROCEDURES,POLICY_TARGETS


def test_project_policy_and_all_method_bindings(tmp_path):
    project=DatabaseManager(str(tmp_path/"project"),project_id="A")
    project.upsert_project(project_id="A",name="A",root=str(tmp_path))
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    manager=ReferenceManager(project)
    selected=manager.create_set("A",meta={"project_id":"A"})
    ctx={"db":project,"global_db":global_db,"manager":SimpleNamespace(submit=lambda x: None)}
    def import_source(code,kind,edition,text,pin=True):
        source=tmp_path/(code+edition+".txt")
        source.write_text(text,encoding="utf-8")
        result=IngestFileJob(code+edition,"A",str(source),is_global=True,reference_meta={"code":code,"edition":edition,
            "region":"Test","publisher":"Synthetic issuer","source_type":kind,"share_confirmed":True}).run(ctx)
        rid=result["standard_id"]
        loc=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(rid,)).fetchone()[0]
        if pin: manager.pin_standard("A",selected["id"],global_db,rid)
        return rid,loc
    try:
        set_engineering_context(project,"A",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Fixture")
        assert all(status(project,global_db,"A",u)["state"]=="HOLD" for u in (*POLICY_TARGETS,*PROCEDURES))
        ethics=import_source("ETHICS","ETHICS","2024","Synthetic ethics duty to disclose uncertainty.")
        practice=import_source("PRACTICE","PRACTICE","2024","Synthetic practice method for checking evidence.")
        method=import_source("METHOD","TECHNIQUE","2024","Synthetic method clause for each internal test procedure.")
        unselected=import_source("Other","TECHNIQUE","2024","Unselected synthetic method.",False)
        with pytest.raises(ValueError,match="confirmation"):
            adopt(project,global_db,"A","ETHICS",*ethics,reason="fixture")
        with pytest.raises(ValueError,match="not selected or not appropriate"):
            adopt(project,global_db,"A","ETHICS",*method,reason="wrong type",confirmed=True)
        with pytest.raises(ValueError,match="not selected"):
            adopt(project,global_db,"A","U03",*unselected,reason="wrong source",confirmed=True)
        adopt(project,global_db,"A","ETHICS",*ethics,reason="fixture",confirmed=True)
        assert status(project,global_db,"A","U03")["state"]=="HOLD"
        adopt(project,global_db,"A","PRACTICE",*practice,reason="fixture",confirmed=True)
        roles=resolve_reference_roles(project,global_db,"A",
            governing_reference={"standard_id":practice[0],"path":practice[1]},
            method_reference={"standard_id":method[0],"path":method[1]})
        assert roles["governing"]["standard_id"]==practice[0] and roles["method"]["standard_id"]==method[0]
        with pytest.raises(ValueError,match="Missing explicit governing"):
            resolve_reference_roles(project,global_db,"A",governing_reference={},method_reference={"standard_id":method[0],"path":method[1]})
        for u,spec in PROCEDURES.items():
            assert all(spec.get(k) for k in ("purpose","inputs","tools","outputs","checks","holds","allowed_assumptions","roles","disciplines","stages"))
            row=adopt(project,global_db,"A",u,*method,reason="synthetic procedure acceptance",confirmed=True)
            out=status(project,global_db,"A",u)
            assert out["state"]=="BOUND_REVIEW_ONLY" and not out["can_certify"]
            assert out["binding"]["binding_id"]==row["binding_id"]
        # Project change / reference supersession invalidates old method receipts.
        newer=import_source("METHOD","TECHNIQUE","2026","Synthetic method revised 2026.")
        assert all(status(project,global_db,"A",u)["state"]=="HOLD" for u in PROCEDURES)
        with pytest.raises(ValueError,match="not selected"):
            resolve_reference_roles(project,global_db,"A",governing_reference={"standard_id":practice[0],"path":practice[1]},method_reference={"standard_id":method[0],"path":method[1]})
        adopt(project,global_db,"A","U03",*newer,reason="updated synthetic method",confirmed=True)
        assert status(project,global_db,"A","U03")["state"]=="BOUND_REVIEW_ONLY"
        assert project.execute("SELECT COUNT(*) FROM engineering_procedure_bindings WHERE target='U03'").fetchone()[0]==2
        set_engineering_context(project,"A",role="Technical Consultant",discipline="Arch",stage="DESIGN",substage="Detailed design",reason="Fixture changed")
        assert status(project,global_db,"A","U03")["state"]=="HOLD"
        project.close_all_connections()
        project=DatabaseManager(str(tmp_path/"project"),project_id="A")
        assert status(project,global_db,"A","U03")["state"]=="HOLD"
        assert project.execute("SELECT COUNT(*) FROM engineering_procedure_bindings").fetchone()[0]==len(PROCEDURES)+3
        assert project.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        print("PROCEDURE_BINDING: all internal templates, ethics/practice/method exact sources, no unapproved/wrong type, revision and context holds, persisted history")
    finally:
        project.close_all_connections()
        global_db.close_all_connections()


def test_disposable_fhwa_fp24_u03_binding_is_review_only(tmp_path):
    """Official-source provenance fixture; never adopts a production method."""
    project=DatabaseManager(str(tmp_path/"project"),project_id="FHWA-TEST")
    project.upsert_project(project_id="FHWA-TEST",name="Disposable U03",root=str(tmp_path))
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    manager=ReferenceManager(project); selected=manager.create_set("FHWA-TEST",meta={"project_id":"FHWA-TEST"})
    ctx={"db":project,"global_db":global_db,"manager":SimpleNamespace(submit=lambda x: None)}
    try:
        set_engineering_context(project,"FHWA-TEST",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Disposable source test")
        source=tmp_path/"fp24-excerpt.txt"
        source.write_text("FP-24 (2024), Section 109.02(d)(1)(a), disposable excerpt for binding-only test.\n",encoding="utf-8")
        result=IngestFileJob("fp24","FHWA-TEST",str(source),is_global=True,reference_meta={
            "code":"FP-24","edition":"2024","region":"United States","publisher":"Federal Highway Administration",
                "source_type":"PRACTICE","share_confirmed":True}).run(ctx)
        rid=result["standard_id"]; loc=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(rid,)).fetchone()[0]
        manager.pin_standard("FHWA-TEST",selected["id"],global_db,rid)
        binding=adopt(project,global_db,"FHWA-TEST","U03",rid,loc,reason="Disposable binding-only authority test; applicability not adopted",confirmed=True)
        # Isolated binding gate intentionally excludes unrelated policy
        # prerequisites; this is not an applicability/adoption assertion.
        out=status(project,global_db,"FHWA-TEST","U03",include_policies=False)
        assert out["state"]=="BOUND_REVIEW_ONLY" and out["can_certify"] is False
        assert binding["source"]["publisher"]=="Federal Highway Administration"
        assert binding["source"]["edition"]=="2024"
        assert binding["source"]["locator"]==loc
        print("FHWA_FP24_BINDING_ONLY: U03 exact issuer/edition/clause/project context bound review-only; no adoption or certification")
    finally:
        project.close_all_connections(); global_db.close_all_connections()


def test_fhwa_fp24_errata_succeeds_original_source_without_silent_governance(tmp_path):
    """Temporary official downloads prove explicit edition succession only."""
    original=os.environ.get("FHWA_FP24_ORIGINAL")
    errata=os.environ.get("FHWA_FP24_ERRATA")
    if not original or not errata:
        pytest.skip("set FHWA_FP24_ORIGINAL and FHWA_FP24_ERRATA to temporary official downloads")
    project=DatabaseManager(str(tmp_path/"project"),project_id="FHWA-ERRATA-TEST")
    project.upsert_project(project_id="FHWA-ERRATA-TEST",name="Errata succession",root=str(tmp_path))
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    manager=ReferenceManager(project); selected=manager.create_set("FHWA-ERRATA-TEST",meta={"project_id":"FHWA-ERRATA-TEST"})
    ctx={"db":project,"global_db":global_db,"manager":SimpleNamespace(submit=lambda x: None)}
    try:
        set_engineering_context(project,"FHWA-ERRATA-TEST",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Errata succession test")
        def ingest(path, edition):
            result=IngestFileJob("FP-24", "FHWA-ERRATA-TEST", path, is_global=True, reference_meta={
                "code":"FP-24","edition":edition,"region":"United States",
                "publisher":"Federal Highway Administration","source_type":"PRACTICE","share_confirmed":True}).run(ctx)
            rid=result["standard_id"]
            rows=global_db.execute("SELECT path,text FROM clauses WHERE standard_id=? AND text LIKE ?",(rid,"%Average end area method%" )).fetchall()
            assert rows, "109.02(d)(1)(a) was not indexed in the imported document"
            # The extractor is page-bound: require the actual clause marker and
            # the edition-specific wording, rather than an arbitrary page entry.
            if edition == "2024":
                candidates=[r for r in rows if "Do not measure work outside" in r[1]]
                expected_page="PDF page 67"
            else:
                candidates=[r for r in rows if "horizontal distance along" in r[1]]
                expected_page="PDF page 2"
            assert len(candidates)==1, [(r[0],r[1][:160]) for r in rows]
            assert candidates[0][0].startswith(expected_page), candidates[0][0]
            return rid,candidates[0][0],result["source_sha256"]
        old=ingest(original,"2024")
        manager.pin_standard("FHWA-ERRATA-TEST",selected["id"],global_db,old[0])
        adopt(project,global_db,"FHWA-ERRATA-TEST","U03",old[0],old[1],reason="Temporary original; awaiting errata",confirmed=True)
        assert status(project,global_db,"FHWA-ERRATA-TEST","U03",include_policies=False)["state"]=="BOUND_REVIEW_ONLY"
        new=ingest(errata,"2026-10-16 Errata")
        manager.pin_standard("FHWA-ERRATA-TEST",selected["id"],global_db,new[0])
        held=status(project,global_db,"FHWA-ERRATA-TEST","U03",include_policies=False)
        assert held["state"]=="HOLD" and any("selected" in h.lower() for h in held["holds"])
        adopt(project,global_db,"FHWA-ERRATA-TEST","U03",new[0],new[1],reason="Temporary errata-selected binding; applicability not adopted",confirmed=True)
        current=status(project,global_db,"FHWA-ERRATA-TEST","U03",include_policies=False)
        assert current["state"]=="BOUND_REVIEW_ONLY" and not current["can_certify"]
        assert old[2]!=new[2]
        print("FHWA_FP24_ERRATA_SUCCESSION: original archived; 2026-10-16 errata explicitly selected; old binding held, new binding review-only")
    finally:
        project.close_all_connections(); global_db.close_all_connections()


def test_five_mounted_journeys_bound_methods_and_currentness(tmp_path):
    """One mounted project, five ordinary requests, one selected reference DB."""
    import json
    from src.tests.test_engineering_document_workflow import run_ingest,replace
    from src.tests.test_engineering_boq_workflow import write_plan,write_boq
    from src.tests.test_p6_relation_fidelity import XER_WITH_PARALLEL_RELATIONS
    from src.tests.test_engineering_quantity_workflow import Planner
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.rag_service import RAGService
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    from src.application.services.engineering_review_state import saved_review_currentness
    from src.application.services.engineering_dossier import export_engineering_dossier
    from src.compliance.standards_db import StandardsDatabase
    project_root=tmp_path/"project";project_root.mkdir()
    def write(name,text):
        p=project_root/name;p.write_text(text,encoding="utf-8");return p
    concrete=write("Concrete.txt","Concrete strength requirement: 25 MPa.")
    revision=write("Revision.txt","Access description: Old access.")
    room=write("plant_room.txt","Plant room length: 4 m. width: 3000 mm. height: 2.5 m.")
    spec=write("Spec.txt","ITEM A1: Ceramic tile finish")
    plan=project_root/"Plan.dxf";write_plan(plan)
    boq=project_root/"Issued.xlsx";write_boq(boq)
    schedule=write("Programme.xer",XER_WITH_PARALLEL_RELATIONS)
    db=run_ingest(project_root,[concrete,revision,room,spec,plan,boq,schedule])
    global_db=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    manager=ReferenceManager(db);chosen=manager.create_set("Selected",meta={"project_id":"offline"})
    standards=StandardsDatabase(global_db.db_path)
    def pin(code,kind,text,edition="1"):
        path=tmp_path/(code+edition+".txt");path.write_text(text,encoding="utf-8")
        sid=standards.import_reference_document(path,code=code,edition=edition,region="Test",publisher="Synthetic scope",
            source_type=kind,share_confirmed=True)["standard_id"]
        manager.pin_standard("offline",chosen["id"],global_db,sid)
        loc=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(sid,)).fetchone()[0]
        return sid,loc
    def bind(target,ref):
        return adopt(db,global_db,"offline",target,*ref,reason="Synthetic method binding for mounted regression",confirmed=True)
    class ScopedPlanner(Planner):
        def chat_json(self,*,user,**kwargs):
            data=json.loads(user)
            if "project_choices" in data:
                return {"project_token":next(k for k,v in data["project_choices"].items() if "Concrete strength requirement: 25 MPa" in v["text"]),"reference_token":"R1"}
            return super().chat_json(user=user,**kwargs)
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Five-journey fixture")
        replace(db,revision,"Access description: New access.")
        bind("ETHICS",pin("ETHICS","ETHICS","Disclose uncertainty and do not certify."))
        bind("PRACTICE",pin("PRACTICE","PRACTICE","Use exact current originals, source evidence and review."))
        code=pin("CODE","CODE","Concrete strength requirement: 35 MPa.")
        methods={}
        for journey,method in (("U01","Compare exact requirements and report unresolved differences."),
                               ("U02","Compare exact revisions and retain prior/current native text."),
                               ("U03","Room volume = length times width times height."),
                               ("U04","Measure native item area and compare exact issued item and units."),
                               ("U05","Review recorded tasks, dependencies and calendar evidence.")):
            ref=pin(journey,"TECHNIQUE",method)
            methods[journey]=bind(journey,ref)
        c=SimpleNamespace(active_project_id="offline",db=db,global_db=global_db,
            orchestrator=AgentOrchestrator(db=db,llm=ScopedPlanner(),rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
        cases=[
          ("U01","What does the project specification and selected code say about concrete strength?",{"standard_id":code[0],"path":code[1]},0),
          ("U02","What changed from the previous version of Revision.txt?",None,0),
          ("U03","Calculate the room volume for the plant room.",None,4),
          ("U04","Review the BOQ in Issued.xlsx against Plan.dxf and Spec.txt",None,5),
          ("U05","Review the current programme and tell me what needs attention",None,0)]
        works={}
        for journey,request,reference,calls in cases:
            response=run_mounted_chat_query(c,request,governing_reference=reference)
            assert response.get("engineering_work_run"),response
            w=response["engineering_work_run"];e=w["request_envelope"]
            assert w["state"]=="PROPOSED" and e["journey"]==journey,(journey,w)
            assert e["method_authority"]=="BOUND_REVIEW_ONLY",(journey,e)
            assert e["procedure_bindings"][journey]["binding_id"]==methods[journey]["binding_id"]
            assert e["procedure_bindings"]["ETHICS"] and e["procedure_bindings"]["PRACTICE"]
            assert [t["stage"] for t in e["transitions"]]==["RECEIVED","CONTEXT_RESOLVED","METHOD_SELECTED","EVIDENCE_BOUND","EXECUTING","CHECKED","PROPOSED"]
            assert len(w["tool_results"])==calls and len(e["attempts"])==calls
            assert all(t["status"]=="SUCCEEDED" for t in e["attempts"])
            assert w["inputs"] and not w["can_govern_truth"] and not e["can_govern_truth"]
            authority=w["output_classification"]
            assert authority["category"]==("PROVISIONAL_CALCULATION" if journey in ("U03","U04") else "SOURCE_EVIDENCE_REVIEW")
            assert authority["stage_use_category"]=="TENDER_ESTIMATE_INPUT_ONLY" and not authority["model_output_is_authority"]
            from src.application.services.chat_answer_presentation import build_engineering_presentation
            assert authority["category"].replace("_"," ").title() in build_engineering_presentation(w)["main_answer_text"]
            assert saved_review_currentness(db,global_db,"offline",w["run_id"])["can_approve"]
            assert export_engineering_dossier(db,global_db,"offline",w["run_id"])["status"]=="PROPOSED_REVIEW_ONLY"
            works[journey]=w
        assert works["U03"]["result"]["computed_result"]=="30"
        assert works["U04"]["result"]["difference_m2"]=="2"
        assert works["U01"]["result"]["issues"][0]["project_value"]=="25"
        assert works["U01"]["result"]["issues"][0]["reference_value"]=="35"
        # A policy successor between binding and execution must stop the
        # new attempt before tool calls, not merely invalidate approval later.
        def change_policy(run,stage):
            if stage=="EVIDENCE_BOUND":pin("PRACTICE","PRACTICE","Revised method governance.",edition="2")
        stopped=run_mounted_chat_query(c,cases[3][1],progress=change_policy)["engineering_work_run"]
        assert stopped["state"]=="HOLD" and not stopped["request_envelope"]["attempts"]
        assert "professional reference source changed" in stopped["reason"],stopped
        # Existing fully checked results are now historical, no re-export.
        for w in works.values():
            assert not saved_review_currentness(db,global_db,"offline",w["run_id"])["can_export"]
        print("FIVE_JOURNEYS_BOUND: native requirements, revision, quantity, BOQ, programme; current methods and policy; exact outputs; superseded policy holds")
    finally:db.close_all_connections();global_db.close_all_connections()


def test_executable_method_order_scope_and_missing_receipt(tmp_path):
    from src.application.services.procedure_catalog import executable_method,verify_executable_method
    db=DatabaseManager(str(tmp_path/"method"),project_id="A")
    db.upsert_project(project_id="A",name="A",root=str(tmp_path))
    try:
        ctx=set_engineering_context(db,"A",role="Technical Consultant",discipline="Civil / Infrastructure",stage="DESIGN",substage="Selected earthwork method",reason="Fixture")
        descriptor={"skill_id":"AVERAGE_END_AREA_US_CY_REVIEW_V1"}
        method=executable_method("U03","AVERAGE_END_AREA_US_CY_REVIEW_V1",descriptor,ctx,("calculator.local",),140)
        with pytest.raises(ValueError,match="tool scope"):
            executable_method("U03","AVERAGE_END_AREA_US_CY_REVIEW_V1",descriptor,ctx,("calculator.local","other"),140)
        seq=("subtract","average","multiply","divide","average","multiply","divide")
        env={"contract_version":3,"journey":"U03","intent":"AVERAGE_END_AREA_US_CY_REVIEW_V1","context":ctx,"method":descriptor,
             "method_qualification":"BOUNDED_EXECUTABLE_METHOD_REVIEW_ONLY","executable_procedure":method,"evidence_plan":[{"source_sha256":"fixture"}],
             "transitions":[{"stage":"EVIDENCE_BOUND"}],"checks":[{"check":s,"status":"PASS"} for s in method["checks"]],
             "attempts":[{"tool_id":"calculator.local","arguments":{"operation":op},"status":"SUCCEEDED"} for op in seq]}
        verify_executable_method(env,terminal=True)
        with pytest.raises(ValueError,match="missing"):
            verify_executable_method({k:v for k,v in env.items() if k!="executable_procedure"},terminal=True)
        with pytest.raises(ValueError,match="ordered"):
            verify_executable_method({**env,"attempts":env["attempts"][1:]+env["attempts"][:1]},terminal=True)
        with pytest.raises(ValueError,match="checks"):
            verify_executable_method({**env,"checks":[]},terminal=True)
        new=set_engineering_context(db,"A",role="Facility Operator",discipline="Facilities / O&M",stage="OPERATIONS_MAINTENANCE",substage="Unrelated operation",reason="Fixture")
        with pytest.raises(ValueError,match="role/stage"):
            executable_method("U04","TXDOT_RECORDED_ENGINEER_ESTIMATE_V1",{"skill_id":"TXDOT_RECORDED_ENGINEER_ESTIMATE_V1"},new,("calculator.local",),201)
    finally:db.close_all_connections()
