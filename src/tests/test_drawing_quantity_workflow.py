"""Real drawing -> source-bound receipt -> existing U03 tools -> review/restore."""
import copy
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from reportlab.pdfgen import canvas

from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.engineering_context import set_engineering_context
from src.application.services.engineering_quantity_workflow import review_quantity_workflow
from src.application.services.file_inspector_presentation import measure_archived_pdf_line
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.project_backup import create_backup,restore_backup
from src.application.services.rag_service import RAGService
from src.application.services.procedure_catalog import adopt
from src.compliance.standards_db import StandardsDatabase
from src.infra.persistence.database_manager import DatabaseManager
from src.reference_service.reference_manager import ReferenceManager
from src.tests.test_model_independent_sync import create_manager,until,completed
from src.tests.test_native_reader_integration import status

pytest.importorskip("pypdfium2")


def make_drawing(path, width=75):
    c=canvas.Canvas(str(path),pagesize=(400,300))
    c.drawString(76,208,"4000 mm")
    c.line(50,200,150,200)   # calibrated 100 pt = 4000 mm
    c.line(60,100,160,100)   # length 100 pt = 4 m
    c.line(160,100,160,100+width)  # width 75 pt = 3 m
    c.line(80,105,150,105)  # parallel 200 mm separation, 2800 mm overlap
    c.line(230,105,260,105) # disjoint, not a paired edge
    c.line(80,109,150,110) # not parallel
    c.line(80,100,150,100) # coincident, not a paired edge
    c.showPage();c.save()


def setup_reference(db,global_db,source_dir):
    refs=ReferenceManager(db)
    selected=refs.create_set("Drawing measurement",meta={"project_id":"offline"})
    for kind,name,text in (("ETHICS","ethics","Synthetic ethics policy fixture."),
                           ("PRACTICE","method","Rectangle area = length times width. Synthetic procedure fixture.")):
        p=source_dir/(name+".txt");p.write_text(text,encoding="utf-8")
        result=StandardsDatabase(global_db.db_path).import_reference_document(
            str(p),code=name,edition="fixture-2026",region="Test",publisher="Synthetic issuer",
            source_type=kind,share_confirmed=True)
        sid=result["standard_id"];refs.pin_standard("offline",selected["id"],global_db,sid)
        loc=global_db.execute("SELECT path FROM clauses WHERE standard_id=?",(sid,)).fetchone()[0]
        adopt(db,global_db,"offline",kind,sid,loc,reason="Synthetic fixture only",confirmed=True)
        if kind=="PRACTICE":
            adopt(db,global_db,"offline","U03",sid,loc,reason="Synthetic QTO method",confirmed=True)


class NoModel:
    def chat_json(self,**kwargs):
        raise AssertionError("Drawing receipt calculation must not ask a model for numbers")


def controller_for(db,global_db):
    return SimpleNamespace(active_project_id="offline",db=db,
        orchestrator=AgentOrchestrator(db=db,llm=NoModel(),rag=RAGService(db,global_db),global_db=global_db),job_manager=None)


def mounted_controller_for(db,global_db,root):
    """Actual source scanner + MainApp readiness, no rendered widget needed."""
    from src.application.services.project_intake import ProjectIntake
    from src.application.services.project_readiness import read_intake_readiness
    from src.ui.main_window import MainApp
    shell=controller_for(db,global_db)
    shell.global_db=global_db
    shell.project_root=str(root.resolve())
    submitted=[]
    intake=ProjectIntake(root,"offline",SimpleNamespace(db_manager=db,submit=submitted.append))
    try:scan=intake.scan()
    finally:intake.close()
    assert not submitted,"Fixture must be fully dispositioned before benchmarking"
    shell._last_intake_result=scan
    shell._intake_readiness=read_intake_readiness(db,"offline",scan["inventory"],enumerated=scan["enumerated"])
    shell._initial_chat_ready=shell._intake_readiness.chat_ready or shell._intake_readiness.review_ready
    shell.project_chat_mode=lambda:MainApp.project_chat_mode(shell)
    return shell


def test_actual_drawing_area_and_source_tamper_restore(tmp_path,monkeypatch):
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    project=tmp_path/"project";project.mkdir()
    source=project/"room.pdf";make_drawing(source)
    db=DatabaseManager(str(project/".serapeum"),project_id="offline")
    global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
    db.upsert_project(project_id="offline",name="Offline",root=str(project))
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(project/"global.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            try:
                manager.start()
                manager.submit(IngestFileJob("drawing","offline",str(source)))
                rows=until(lambda:completed(db,1),timeout=60)
                assert not any(r[1]=="FAILED" for r in rows),rows
            finally:manager.stop()
        row,_=status(db,source);version=row["file_version_id"]
        md=json.loads(db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=?",(version,)).fetchone()[0])
        expected=md["pdfium_raw_vector_manifest"]["chunk_set_sha256"]
        picks={}
        for field,line in (("length",2),("width",3)):
            r=measure_archived_pdf_line(db,file_version_id=version,page_no=1,expected_vector_manifest=expected,
                viewport_index=None,label_index=1,anchor_line=(1,1),measured_line=(line,1),
                manual_box=(10,10,390,290),manual_view_note="Engineer selected plan")
            assert r["status"]=="REVIEW_ONLY",r
            picks[field]=r
        assert picks["length"]["length_mm"]==4000 and picks["width"]["length_mm"]==3000
        from src.application.services.drawing_quantity_inputs import find_parallel_edges
        edges=find_parallel_edges(db,"offline",picks["length"])
        assert edges["status"]=="PARALLEL_EDGE_REVIEW_ONLY" and not edges["engineering_element_verified"]
        pair,=edges["candidates"]
        assert pair["separation_mm"]==pytest.approx(200) and pair["overlap_mm"]==pytest.approx(2800)
        assert pair["edge_length_mm"]==pytest.approx(2800) and pair["classification"]=="UNCONFIRMED_GEOMETRY_HINT"
        assert pair["source_occurrence"]!=picks["length"]["measured_occurrence"]
        bad=copy.deepcopy(picks["length"]);bad["mm_per_page_point"]=100
        with pytest.raises(ValueError,match="recomputed"):
            find_parallel_edges(db,"offline",bad)
        assert find_parallel_edges(db,"offline",picks["length"],max_separation_mm=100)["candidates"]==[]
        from src.ui.panels.pdf_measurement_panel import PdfMeasurementPanel
        edge_messages=[]; edge_marks=[]
        edge_panel=SimpleNamespace(database=db,source={"registry_project_id":"offline"},
             measurement_result=picks["length"],_prompt=edge_messages.append,
             _line=lambda points,color:edge_marks.append((points,color)))
        PdfMeasurementPanel._find_edges(edge_panel)
        assert len(edge_marks)==1 and "200.0 mm over 2800.0 mm" in edge_messages[0]
        assert "Not confirmed elements" in edge_messages[0]
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic fixture")
        ctl=controller_for(db,global_db)
        query="Calculate rectangle area from selected drawing sides."
        def run(data):
            return run_mounted_chat_query(ctl,query,drawing_inputs=data)["engineering_work_run"]
        assert run(picks)["state"]=="HOLD" # no selected policies or method
        setup_reference(db,global_db,tmp_path)
        bad=copy.deepcopy(picks);bad["width"]["length_mm"]=9900
        held=run(bad)
        assert held["state"]=="HOLD" and "recomputed" in held["reason"] and not held["tool_results"]
        bad=copy.deepcopy(picks);bad["width"]=copy.deepcopy(bad["length"])
        held=run(bad)
        assert held["state"]=="HOLD" and "distinct" in held["reason"] and not held["tool_results"]
        work=run(picks)
        assert work["state"]=="PROPOSED" and work["result"]["computed_result"]=="12",work
        assert len(work["tool_results"])==3 and work["can_govern_truth"] is False
        assert work["model_proposal"] is None
        # Controlled partial-status lane: a complete authenticated native
        # measurement may survive an unrelated source hold. This is not a
        # synthetic claim that an unreadable page is safe to scale.
        db.execute("UPDATE extraction_runs SET status='PARTIAL' WHERE file_version_id=?",(version,));db.commit()
        ctl.project_root=str(project);ctl.workspace_chat_mode="REVIEW_ONLY"
        partial=run(picks)
        assert partial["state"]=="PROPOSED" and partial["result"]["computed_result"]=="12"
        assert db.execute("SELECT status FROM extraction_runs WHERE file_version_id=?",(version,)).fetchone()[0]=="PARTIAL"
        # A live edit invalidates calculation before the next intake scan.
        raw=source.read_bytes()
        try:
            source.write_bytes(raw+b" ")
            rejected=run(picks)
            assert rejected["state"]=="HOLD" and "revision" in rejected["reason"] and not rejected["tool_results"]
        finally:source.write_bytes(raw)
        db.execute("UPDATE extraction_runs SET status='SUCCESS' WHERE file_version_id=?",(version,));db.commit()
        del ctl.project_root;del ctl.workspace_chat_mode
        # Exercise the exact measurement-window area action, with the widget
        # shell replaced only to avoid a headless Tk display dependency.
        from src.ui.panels.pdf_measurement_panel import PdfMeasurementPanel
        messages=[]
        panel=SimpleNamespace(quantity_controller=ctl,database=db,source={"registry_project_id":"offline"},
                              area_first=picks["length"],measurement_result=picks["width"],
                              _prompt=messages.append,_sync_area_buttons=lambda:None)
        PdfMeasurementPanel._calculate_area(panel)
        assert messages==["Gross rectangle: 12 m² · review only. Saved in engineering reviews."]
        assert panel.area_first is None and panel.measurement_result is None
        assert db.execute("SELECT COUNT(*) FROM engineering_work_reviews").fetchone()[0]==0
        count=db.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]
        db_path=db.db_path;db.close_all_connections()
        parent=tmp_path/"backup";parent.mkdir()
        backup=create_backup(project,db_path,parent)
        project.rename(tmp_path/"displaced")
        restore_backup(backup,project)
        restored=DatabaseManager(str(project/".serapeum"),project_id="offline")
        try:
            assert find_parallel_edges(restored,"offline",picks["length"])==edges
            saved=json.loads(restored.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(work["run_id"],)).fetchone()[0])
            assert saved==work and restored.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]==count
            forged=copy.deepcopy(saved);forged["result"]["computed_result"]="99"
            restored.execute("UPDATE engineering_work_runs SET payload_json=? WHERE run_id=?",(json.dumps(forged),work["run_id"]));restored.commit()
            with pytest.raises(ValueError,match="independently recomputed"):
                review_quantity_workflow(restored,global_db,"offline",work["run_id"],"APPROVE","Must reject altered area")
            restored.execute("UPDATE engineering_work_runs SET payload_json=? WHERE run_id=?",(json.dumps(saved),work["run_id"]));restored.commit()
            assert review_quantity_workflow(restored,global_db,"offline",work["run_id"],"APPROVE","Checked test rectangle")["decision"]=="APPROVE"
            # Same path, new content: a historical receipt must not be used as current quantity evidence.
            make_drawing(source,width=80)
            jobs=[]
            IngestFileJob("revision","offline",str(source)).run({"db":restored,"manager":SimpleNamespace(submit=jobs.append)})
            ctl=controller_for(restored,global_db)
            rejected=run(picks)
            assert rejected["state"]=="HOLD" and "revision" in rejected["reason"] and not rejected["tool_results"]
            with pytest.raises(ValueError,match="revision"):
                find_parallel_edges(restored,"offline",picks["length"])
        finally:restored.close_all_connections()
    finally:
        db.close_all_connections();global_db.close_all_connections()
