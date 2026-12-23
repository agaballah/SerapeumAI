"""Native source DXF edge review through actual project intake, mounted chat, restore."""
import json
import os
from pathlib import Path
import shutil
from types import SimpleNamespace
import ezdxf
import pytest

from src.application.services.cad_parallel_review import review_cad_edges
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.project_backup import create_backup,restore_backup
from src.infra.persistence.database_manager import DatabaseManager
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_engineering_document_workflow import run_ingest


def test_exact_cad_edges_and_missing_units(tmp_path):
    path=tmp_path/"Plan.dxf"
    d=ezdxf.new("R2010");d.header["$INSUNITS"]=4;d.layers.new("WALL")
    m=d.modelspace()
    anchor=m.add_lwpolyline([(0,0),(5000,0),(5000,4000),(0,4000)],close=True,dxfattribs={"layer":"WALL"})
    line=m.add_line((1000,200),(3000,200),dxfattribs={"layer":"WALL"})
    m.add_line((6000,200),(7000,200),dxfattribs={"layer":"WALL"})
    m.add_line((1000,200,1),(3000,200,1),dxfattribs={"layer":"WALL"})
    m.add_line((1000,300),(3000,300),dxfattribs={"layer":"0"})
    d.saveas(path)
    unitless=tmp_path/"NoUnits.dxf";d.header["$INSUNITS"]=0;d.saveas(unitless)
    db=run_ingest(tmp_path,[path,unitless])
    try:
        result=review_cad_edges(db,"offline",path.name,anchor.dxf.handle,1)
        found,=result["candidates"]
        assert (found["handle"],found["separation_mm"],found["overlap_mm"])==(line.dxf.handle,200,2000)
        assert not result["engineering_element_verified"]
        ctl=SimpleNamespace(db=db,active_project_id="offline",orchestrator=None)
        response=run_mounted_chat_query(ctl,f'Find parallel edges in "Plan.dxf" handle {anchor.dxf.handle} edge 1')
        assert response["output_classification"]["category"]=="PROVISIONAL_CALCULATION" and not response["output_classification"]["can_govern_truth"]
        assert response["cad_edge_review"]==result and response["citations"][0]["file_version_id"]==result["file_version_id"]
        with pytest.raises(ValueError,match="insertion units"):
            review_cad_edges(db,"offline",unitless.name,anchor.dxf.handle)
        row=db.execute("SELECT raw_json FROM cad_entities WHERE file_version_id=? AND handle=?",(result["file_version_id"],line.dxf.handle)).fetchone()
        tamper=json.loads(row[0]);tamper["start_y"]=900
        db.execute("UPDATE cad_entities SET raw_json=? WHERE file_version_id=? AND handle=?",(json.dumps(tamper),result["file_version_id"],line.dxf.handle));db.commit()
        with pytest.raises(ValueError,match="differs"):
            review_cad_edges(db,"offline",path.name,anchor.dxf.handle)
    finally:db.close_all_connections()


@pytest.mark.skipif(not os.environ.get("SERAPEUM_PUBLIC_DXF_FLOORPLAN"),reason="Pinned external source fixture")
def test_published_native_floorplan_edges_and_restore(tmp_path):
    # Independently read raw DXF group codes (not the application's ezdxf parser).
    from tools.verify_public_dxf_corpus import source_entities
    project=tmp_path/"project";project.mkdir()
    p=project/"sample-floorplan.dxf";shutil.copy2(os.environ["SERAPEUM_PUBLIC_DXF_FLOORPLAN"],p)
    assert sha256_file(p)=="3cc14ef2bcfbb77d7a9c311f3d8ecea71c39267202fd7cfb051c0ace9f944cf0"
    entities={next(v for c,v in fields if c==5):dict(fields) for kind,fields in source_entities(p) if kind=="LINE"}
    origin=entities["105"]
    expected={}
    for h in ("106","107"):
        other=entities[h]
        spacing=abs(float(other[20])-float(origin[20]))*25.4
        overlap=(min(float(origin[11]),float(other[11]))-max(float(origin[10]),float(other[10])))*25.4
        expected[h]=(spacing,overlap)
    db=run_ingest(project,[p])
    try:
        result=review_cad_edges(db,"offline",p.name,"105")
        assert result["insunits"]==1 and result["selected"]["layer"]=="A-GLAZ"
        assert {r["handle"]: (r["separation_mm"],r["overlap_mm"]) for r in result["candidates"]}==expected
        layer=review_cad_edges(db,"offline",p.name,layer_name="A-GLAZ")
        assert len(layer["candidates"])==6 # three pairs for each disjoint glazing group
        response=run_mounted_chat_query(SimpleNamespace(db=db,active_project_id="offline",orchestrator=None),
                   'Find parallel edges in "sample-floorplan.dxf" layer "A-GLAZ"')
        assert response["cad_edge_review"]==layer and "6 geometric" in response["answer"]
        # Source-labelled wall polygons; these are geometry, not confirmed wall material.
        wall=review_cad_edges(db,"offline",p.name,"100",1)
        paired=next(r for r in wall["candidates"] if r["handle"]=="101" and r["edge"]==1)
        assert paired["separation_mm"]==pytest.approx(152.4)
        assert paired["overlap_mm"]==pytest.approx(348*25.4)
        db_path=db.db_path;db.close_all_connections()
        backup_dir=tmp_path/"backup";backup_dir.mkdir()
        backup=create_backup(project,db_path,backup_dir)
        project.rename(tmp_path/"displaced")
        restore_backup(backup,project)
        reopened=DatabaseManager(str(project/".serapeum"),project_id="offline")
        try:
            assert review_cad_edges(reopened,"offline",p.name,"105")==result
            assert review_cad_edges(reopened,"offline",p.name,"100",1)==wall
            assert review_cad_edges(reopened,"offline",p.name,layer_name="A-GLAZ")==layer
        finally:reopened.close_all_connections()
    finally:db.close_all_connections()
