"""Reference page and bounded method contracts: test source, not compliance claims."""
from pathlib import Path
import json
import pytest
from reportlab.pdfgen import canvas
from src.compliance.standards_db import StandardsDatabase
from src.infra.persistence.database_manager import DatabaseManager
from src.reference_service.reference_manager import ReferenceManager
from src.application.services.procedure_catalog import adopt,status
from src.application.services.engineering_context import set_engineering_context
from src.application.services.method_execution_basis import capture,verify
from src.application.services.authoritative_schedule_skill import screen_summary_links
from src.application.services.engineering_quantity_workflow import project_phases
from src.infra.persistence.original_archive import sha256_file

def test_selected_pdf_pages_extend_exact_reference_no_duplicate_and_tamper_hold(tmp_path):
    p=tmp_path/"Method.pdf";c=canvas.Canvas(str(p));c.drawString(60,700,"Method source page one");c.showPage();c.drawString(60,700,"Second original physical page");c.showPage();c.save()
    g=DatabaseManager(str(tmp_path/"global"),db_name="global.sqlite3")
    db=DatabaseManager(str(tmp_path/"project"),project_id="A");db.upsert_project(project_id="A",name="A",root=str(tmp_path))
    try:
        set_engineering_context(db,"A",role="Contractor",discipline="Quantity Surveying",stage="TENDER",substage="Review",reason="Test")
        importer=StandardsDatabase(g.db_path);kw={"code":"METHOD","edition":"2024","region":"Test jurisdiction","publisher":"Synthetic fixture","source_type":"PRACTICE","share_confirmed":True}
        first=importer.import_reference_document(p,**kw,selected_native_pages=[1]);assert first["status"]=="PARTIAL" and first["source_sha256"]==sha256_file(p)
        sid=first["standard_id"];row=g.execute("SELECT id,path,text FROM clauses WHERE standard_id=?",(sid,)).fetchone();assert "page one" in row["text"]
        mgr=ReferenceManager(db);chosen=mgr.create_set("Test references",meta={"project_id":"A"});mgr.pin_standard("A",chosen["id"],g,sid)
        adopt(db,g,"A","U05",sid,row["path"],reason="Simulated selection",confirmed=True)
        basis=capture(db,g,"A","U05",{"algorithm":"Exact source screen"},"REVIEW_ONLY")
        env={"journey":"U05","method":{"algorithm":"Exact source screen"},"method_authority":"REVIEW_ONLY","method_execution_basis":basis}
        assert basis["selection_state"]=="SOURCES_UNBOUND_OR_STALE" and basis["selected_sources"]["U05"]["state"]=="BOUND_REVIEW_ONLY"
        verify(db,g,"A",env)
        second=importer.import_reference_document(p,**kw,selected_native_pages=[2]);assert second["standard_id"]==sid and second["file_version_id"]==first["file_version_id"]
        assert g.execute("select count(*) from standards").fetchone()[0]==1 and g.execute("select count(*) from clauses where standard_id=?",(sid,)).fetchone()[0]==2
        verify(db,g,"A",env)
        g.execute("update clauses set text=? where id=?",("Tampered source",row["id"]));g.commit()
        assert status(db,g,"A","U05",include_policies=False)["state"]=="HOLD"
        with pytest.raises(ValueError,match="method basis"):verify(db,g,"A",env)
    finally:db.close_all_connections();g.close_all_connections()

def test_summary_logic_screen_checks_source_flags_and_never_converted():
    tasks={"1":{"summary":"1"},"2":{"summary":"0"},"3":{"summary":"0"}}
    links=[{"predecessor_uid":"1","successor_uid":"2"},{"predecessor_uid":"2","successor_uid":"3"},{"predecessor_uid":"outside","successor_uid":"3"}]
    r=screen_summary_links(tasks,links,"MSPDI_SOURCE")
    assert r["state"]=="PARTIAL_SCREENING" and r["summary_link_count"]==1 and len(r["held_relationships"])==1
    assert r["summary_links"][0]["summary_predecessor"] is True and not r["can_certify"]
    assert screen_summary_links(tasks,links,"MPP_DERIVATIVE")["state"]=="HOLD"
    assert screen_summary_links({"1":{}},[],"MSPDI_SOURCE")["state"]=="HOLD"

def test_stage_words_in_source_names_are_not_context_changes():
    assert project_phases('Review current programme "Construction.xml"')==[]
    assert project_phases('Review "Design Report.pdf" at tender stage')==["TENDER"]
    assert project_phases('Review construction schedule "Schedule.xml"')==["CONSTRUCTION"]


def test_bp2_native_logic_missing_dangling_and_explicit_holds():
    from src.application.services.authoritative_schedule_skill import screen_logic
    def task(summary="0",milestone="0",active=None):
        return {"summary":summary,"raw_fields":{"Milestone":milestone,"Active":active},"name":"source task","id":"1"}
    tasks={"a":task(),"b":task(),"c":task(),"m":task(milestone="1"),"s":task(summary="1"),"i":task(active="0")}
    links=[{"predecessor_uid":"a","successor_uid":"b","type_code":0,"lag_raw":0},
           {"predecessor_uid":"b","successor_uid":"c","type_code":3,"lag_raw":-1},
           {"predecessor_uid":"s","successor_uid":"a","type_code":1,"lag_raw":0},
           {"predecessor_uid":"i","successor_uid":"c","type_code":1,"lag_raw":0},
           {"predecessor_uid":"outside","successor_uid":"b","type_code":1,"lag_raw":0,"cross_project":"1"}]
    result=screen_logic(("p",tasks,links,{},"MSPDI_SOURCE"))
    by={t["uid"]:t for t in result["task_register"]}
    assert by["a"]["predecessor"]=="HOLD_UNQUALIFIED_LINK"
    # b has FF predecessor and an unresolved possible incoming FS, so never call dangling start definite.
    assert by["b"]["start_logic"]=="HOLD_UNQUALIFIED_LINK" and by["b"]["finish_logic"]=="DANGLING_REVIEW"
    assert by["c"]["successor"]=="MISSING_REQUIRES_JUSTIFICATION"
    assert by["m"]["predecessor"]=="POTENTIAL_MILESTONE_EXCEPTION_REVIEW"
    assert by["s"]["class"]=="SUMMARY" and by["i"]["class"]=="INACTIVE_HELD"
    assert result["counts"]["link_flags"]=={"LEAD_REQUIRES_JUSTIFICATION":1,"SUMMARY_LINK_REVIEW":1}
    assert not result["can_certify"]
    assert screen_logic(("p",tasks,links,{},"MPP_DERIVATIVE"))["state"]=="HOLD"
    assert screen_logic(("p",{},[],{},"XER"))["state"]=="HOLD"
