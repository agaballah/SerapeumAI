"""Source-bound procedure catalog and professional policy selection; synthetic only."""
from types import SimpleNamespace
import pytest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.infra.persistence.database_manager import DatabaseManager
from src.reference_service.reference_manager import ReferenceManager
from src.application.services.engineering_context import set_engineering_context
from src.application.services.procedure_catalog import adopt,status,PROCEDURES,POLICY_TARGETS


def test_project_policy_and_all_five_method_bindings(tmp_path):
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
        for u,spec in PROCEDURES.items():
            assert all(spec.get(k) for k in ("purpose","inputs","tools","outputs","checks","holds","allowed_assumptions","roles","disciplines","stages"))
            row=adopt(project,global_db,"A",u,*method,reason="synthetic procedure acceptance",confirmed=True)
            out=status(project,global_db,"A",u)
            assert out["state"]=="BOUND_REVIEW_ONLY" and not out["can_certify"]
            assert out["binding"]["binding_id"]==row["binding_id"]
        # Project change / reference supersession invalidates old method receipts.
        newer=import_source("METHOD","TECHNIQUE","2026","Synthetic method revised 2026.")
        assert all(status(project,global_db,"A",u)["state"]=="HOLD" for u in PROCEDURES)
        adopt(project,global_db,"A","U03",*newer,reason="updated synthetic method",confirmed=True)
        assert status(project,global_db,"A","U03")["state"]=="BOUND_REVIEW_ONLY"
        assert project.execute("SELECT COUNT(*) FROM engineering_procedure_bindings WHERE target='U03'").fetchone()[0]==2
        set_engineering_context(project,"A",role="Technical Consultant",discipline="Arch",stage="DESIGN",substage="Detailed design",reason="Fixture changed")
        assert status(project,global_db,"A","U03")["state"]=="HOLD"
        project.close_all_connections()
        project=DatabaseManager(str(tmp_path/"project"),project_id="A")
        assert status(project,global_db,"A","U03")["state"]=="HOLD"
        assert project.execute("SELECT COUNT(*) FROM engineering_procedure_bindings").fetchone()[0]==8
        assert project.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        print("PROCEDURE_BINDING: 5 internal templates, ethics/practice/method exact sources, no unapproved/wrong type, revision and context holds, persisted history")
    finally:
        project.close_all_connections()
        global_db.close_all_connections()
