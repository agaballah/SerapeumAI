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
