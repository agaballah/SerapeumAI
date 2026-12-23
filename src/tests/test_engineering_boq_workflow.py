"""Synthetic real DXF + XLSX + specification through mounted application route."""
import hashlib
import json
from types import SimpleNamespace
from uuid import uuid4
from pathlib import Path
import pytest
import ezdxf
from openpyxl import Workbook,load_workbook
from src.tests.test_engineering_document_workflow import run_ingest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.extract_job import ExtractJob
from src.application.services.engineering_context import set_engineering_context
from src.application.services.engineering_boq_workflow import review_boq_workflow
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.engineering_review_state import saved_review_currentness

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def write_plan(path,units=4,curved=False):
    drawing=ezdxf.new("R2010");drawing.header["$INSUNITS"]=units
    drawing.layers.new("A1")
    ent=drawing.modelspace().add_lwpolyline([(0,0),(5000,0),(5000,4000),(0,4000)],close=True,dxfattribs={"layer":"A1"})
    if curved:ent.set_points([(0,0,0,0,1),(5000,0,0,0,0),(5000,4000,0,0,0),(0,4000,0,0,0)],format="xyseb")
    drawing.saveas(path);return ent.dxf.handle

def write_boq(path,quantity=18,unit="m2",description="Ceramic tile finish"):
    wb=Workbook();ws=wb.active;ws.title="BOQ";ws.append(["Item","Description","Unit","Quantity"])
    ws.append(["A1",description,unit,quantity]);wb.save(path);wb.close()

def reingest(db,path):
    jobs=[]
    IngestFileJob(uuid4().hex,"offline",str(path)).run({"db":db,"manager":SimpleNamespace(submit=jobs.append)})
    for job in list(jobs):
        if isinstance(job,ExtractJob):job.run({"db":db,"manager":SimpleNamespace(submit=jobs.append)})

def test_actual_native_boq_comparison_and_workbook_recovery(tmp_path):
    plan=tmp_path/"Plan.dxf";handle=write_plan(plan)
    boq=tmp_path/"Issued.xlsx";write_boq(boq)
    spec=tmp_path/"Spec.txt";spec.write_text("ITEM A1: Ceramic tile finish\n",encoding="utf-8")
    initial={p.name:sha(p) for p in (plan,boq,spec)}
    db=run_ingest(tmp_path,[plan,boq,spec])
    def controller(db):return SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
    query=f'Compare BOQ item "A1" in "Issued.xlsx" sheet "BOQ" against "Plan.dxf" handle {handle} and specification "Spec.txt".'
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic fixture")
        plain=run_mounted_chat_query(controller(db),"Please review this BOQ against quantities and specifications and show discrepancies")
        assert plain["engineering_work_run"]["state"]=="PROPOSED",plain
        assert plain["task_interpretation"]["route"]=="U04"
        assert plain["engineering_work_run"]["result"]["difference_m2"]=="2"
        assert set(plain["task_interpretation"]["selection"]["file_version_ids"])==set(initial.values())
        ar=run_mounted_chat_query(controller(db),"راجع جدول الكميات للبند A1")
        assert ar["engineering_work_run"]["result"]["difference_m2"]=="2",ar
        for text in ("Review missing.xlsx BOQ against Plan.dxf and Spec.txt","Review the BOQ and overwrite it","Do not review the BOQ","Review every item in the BOQ"):
            assert run_mounted_chat_query(controller(db),text)["mode"]=="refused",text
        response=run_mounted_chat_query(controller(db),query)
        assert "engineering_work_run" in response,response
        work=response["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        result=work["result"]
        assert (result["measured_m2"],result["issued_m2"],result["difference_m2"])==("20","18","2")
        assert result["classification"]=="POTENTIAL_QUANTITY_DIFFERENCE" and not result["can_govern_truth"]
        assert len(work["tool_results"])==5 and len(work["request_envelope"]["attempts"])==5
        assert [i["source_sha256"] for i in work["inputs"]]==[initial[p.name] for p in (boq,spec,plan)]
        product=Path(db.root_dir)/result["workbook"]["relative_path"]
        assert sha(product)==result["workbook"]["sha256"]
        wb=load_workbook(product,read_only=True);assert tuple(list(wb["BOQ review"].values)[1][2:5])==("20","18","2");wb.close()
        assert {p.name:sha(p) for p in (plan,boq,spec)}==initial
        run=work["run_id"]
        db.close_all_connections()
        db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
        assert json.loads(db.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(run,)).fetchone()[0])==work
        assert saved_review_currentness(db,None,"offline",run)["can_approve"]
        assert review_boq_workflow(db,"offline",run,"APPROVE","Synthetic evidence only")["decision"]=="APPROVE"
        assert saved_review_currentness(db,None,"offline",run)["can_save_deliverables"]
        from src.tests.review_decision_contract import assert_decisions
        assert_decisions(db,None,run,lambda:run_mounted_chat_query(controller(db),query)["engineering_work_run"],
             lambda rid,decision,note:review_boq_workflow(db,"offline",rid,decision,note))
        new=run_mounted_chat_query(controller(db),query)["engineering_work_run"];assert new["state"]=="PROPOSED"
        write_boq(boq,19);reingest(db,boq)
        past=saved_review_currentness(db,None,"offline",run)
        assert past["state"]=="REVIEW_REQUIRED" and past["historical_decision"]=="APPROVE" and not past["can_export"]
        with pytest.raises(ValueError,match="revision changed"):
            review_boq_workflow(db,"offline",new["run_id"],"APPROVE","Old issue")
        next_work=run_mounted_chat_query(controller(db),query)["engineering_work_run"]
        assert next_work["state"]=="PROPOSED",next_work
        assert next_work["result"]["difference_m2"]=="1"
        write_boq(boq,"=9*2");reingest(db,boq)
        held=run_mounted_chat_query(controller(db),query)["engineering_work_run"]
        assert held["state"]=="HOLD" and not held["tool_results"] and "native number" in held["reason"]
        write_boq(boq,17);reingest(db,boq)
        spec.write_text("ITEM A1: Porcelain tile finish\n",encoding="utf-8");reingest(db,spec)
        held=run_mounted_chat_query(controller(db),query)["engineering_work_run"]
        assert held["state"]=="HOLD" and not held["tool_results"] and "description differs" in held["reason"]
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:db.close_all_connections()

@pytest.mark.parametrize("units,curved,reason",[(0,False,"insertion units"),(4,True,"curved")])
def test_geometry_holds_before_tools(tmp_path,units,curved,reason):
    plan=tmp_path/"Plan.dxf";handle=write_plan(plan,units,curved)
    boq=tmp_path/"Issued.xlsx";write_boq(boq)
    spec=tmp_path/"Spec.txt";spec.write_text("ITEM A1: Ceramic tile finish\n",encoding="utf-8")
    db=run_ingest(tmp_path,[plan,boq,spec])
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic fixture")
        c=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
        work=run_mounted_chat_query(c,f'Compare BOQ item "A1" in "Issued.xlsx" sheet "BOQ" against "Plan.dxf" handle {handle} and specification "Spec.txt".')["engineering_work_run"]
        assert work["state"]=="HOLD" and not work["request_envelope"]["attempts"] and reason in work["reason"],work
    finally:db.close_all_connections()


def test_openqto_concave_polygon_through_same_boq_workflow(tmp_path):
    plan=tmp_path/"Plan.dxf"
    drawing=ezdxf.new("R2010");drawing.header["$INSUNITS"]=4;drawing.layers.new("A1")
    # Independent L-shape: 5×4 minus 2×2 = 16 square metres.
    ent=drawing.modelspace().add_lwpolyline([(0,0),(5000,0),(5000,2000),(3000,2000),(3000,4000),(0,4000)],close=True,dxfattribs={"layer":"A1"})
    drawing.saveas(plan);handle=ent.dxf.handle
    boq=tmp_path/"Issued.xlsx";write_boq(boq,quantity=18)
    spec=tmp_path/"Spec.txt";spec.write_text("ITEM A1: Ceramic tile finish\n",encoding="utf-8")
    db=run_ingest(tmp_path,[plan,boq,spec])
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic fixture")
        c=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
        work=run_mounted_chat_query(c,f'Compare BOQ item "A1" in "Issued.xlsx" sheet "BOQ" against "Plan.dxf" handle {handle} and specification "Spec.txt".')["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        assert work["geometry_basis"]["shape"]=="SIMPLE_POLYGON"
        assert (work["result"]["measured_m2"],work["result"]["issued_m2"],work["result"]["difference_m2"])==("16","18","-2")
        assert len(work["tool_results"])==3
        assert not work["result"]["can_govern_truth"]
        assert saved_review_currentness(db,None,"offline",work["run_id"])["can_approve"]
        # A modified value cannot pass approval merely because archived
        # file hashes and the original workbook still match.
        work["result"]["measured_m2"]="99"
        db.execute("UPDATE engineering_work_runs SET payload_json=? WHERE run_id=?",
                   (json.dumps(work),work["run_id"]));db.commit()
        assert not saved_review_currentness(db,None,"offline",work["run_id"])["can_approve"]
    finally:db.close_all_connections()


def test_openqto_invalid_outline_is_not_automatically_repaired():
    from src.engine.quantity.openqto_polygon import straight_closed_polyline
    doc=ezdxf.new()
    ent=doc.modelspace().add_lwpolyline([(0,0),(10,10),(0,10),(10,0)],close=True)
    with pytest.raises(ValueError,match="self-intersecting"):
        straight_closed_polyline(ent)

def test_ordinary_boq_ambiguous_outline_held(tmp_path):
    plan=tmp_path/"Plan.dxf";write_plan(plan)
    drawing=ezdxf.readfile(plan)
    drawing.modelspace().add_lwpolyline([(6000,0),(7000,0),(7000,1000),(6000,1000)],close=True,dxfattribs={"layer":"A1"})
    drawing.saveas(plan)
    boq=tmp_path/"Issued.xlsx";write_boq(boq)
    spec=tmp_path/"Spec.txt";spec.write_text("ITEM A1: Ceramic tile finish",encoding="utf-8")
    db=run_ingest(tmp_path,[plan,boq,spec])
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Synthetic")
        c=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
        r=run_mounted_chat_query(c,"Review BOQ item A1 against the drawing and specification")
        assert r["mode"]=="refused" and "matching handles" in r["answer"],r
        assert not db.execute("SELECT 1 FROM engineering_work_runs").fetchone()
    finally:db.close_all_connections()
