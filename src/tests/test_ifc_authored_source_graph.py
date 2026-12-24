"""Retain authored source graph separately from projection/engineering calculations."""
import hashlib,json
from pathlib import Path
import pytest
import ifcopenshell
from ifcopenshell.guid import new
from src.engine.extractors.ifc_extractor import IFCExtractor,_ifc_graph_canonical
from src.tests.test_engineering_document_workflow import run_ingest

def fixture(path,schema):
    f=ifcopenshell.file(schema=schema)
    u=f.create_entity("IfcSIUnit",UnitType="LENGTHUNIT",Prefix="MILLI",Name="METRE")
    f.create_entity("IfcProject",GlobalId=new(),Name="Test source",UnitsInContext=f.create_entity("IfcUnitAssignment",Units=[u]))
    w=f.create_entity("IfcWall",GlobalId=new(),Name="Wall; #999= quoted 'data'")
    mat=f.create_entity("IfcMaterial",Name="Concrete")
    rel=f.create_entity("IfcRelAssociatesMaterial",GlobalId=new(),RelatedObjects=[w],RelatingMaterial=mat)
    prop=f.create_entity("IfcPropertySingleValue",Name="FireRating",NominalValue=f.create_entity("IfcLabel","120 min"))
    ps=f.create_entity("IfcPropertySet",GlobalId=new(),Name="Pset_WallCommon",HasProperties=[prop])
    p_rel=f.create_entity("IfcRelDefinesByProperties",GlobalId=new(),RelatedObjects=[w],RelatingPropertyDefinition=ps)
    f.write(str(path))
    return w.id(),mat.id(),rel.id(),prop.id(),ps.id(),p_rel.id()

@pytest.mark.parametrize("schema",["IFC2X3","IFC4","IFC4X3"])
def test_complete_explicit_graph_and_quoted_id(tmp_path,schema):
    p=tmp_path/"source.ifc";w,mat,rel,prop,ps,p_rel=fixture(p,schema)
    source=p.read_bytes()
    result=IFCExtractor().extract(str(p))
    manifest=result.metadata["ifc_authored_source_graph"]
    assert manifest["status"]=="LITERAL_SOURCE_GRAPH_RETAINED",result.metadata
    assert manifest["header"]["raw_prefix"].encode(manifest["header"]["encoding"])==source[:manifest["header"]["byte_end"]]
    graph={r["step_id"]:r for chunk in result.records if chunk["type"]=="ifc_source_graph_chunk" for r in chunk["data"]["raw"]["records"]}
    assert set(graph)=={entity.id() for entity in ifcopenshell.open(str(p))}
    for row in graph.values():
        assert row["statement"].encode(row["encoding"])==source[row["byte_start"]:row["byte_end"]]
        assert all(i in graph for i in row["references"])
    assert 999 not in graph[w]["references"]
    assert graph[rel]["entity_type"]=="IfcRelAssociatesMaterial" and {w,mat} <= set(graph[rel]["references"])
    assert {w,ps} <= set(graph[p_rel]["references"]) and prop in graph[ps]["references"]
    attrs={v["name"]:v["value"] for v in graph[prop]["attributes"]}
    assert attrs["NominalValue"]=={"ifc_value_type":"IfcLabel","value":"120 min"}

def test_source_graph_budget_hold_preserves_metadata(tmp_path,monkeypatch):
    p=tmp_path/"source.ifc";fixture(p,"IFC4")
    monkeypatch.setattr("src.engine.extractors.ifc_extractor._IFC_GRAPH_BYTES",100)
    r=IFCExtractor().extract(str(p))
    assert r.success and r.metadata["partial"] and r.metadata["ifc_authored_source_graph"]["status"]=="HOLD"
    assert not any(x["type"]=="ifc_source_graph_chunk" for x in r.records)
    assert any(x["type"]=="ifc_element_metadata" for x in r.records)

def test_graph_persists_project_source_lineage(tmp_path):
    p=tmp_path/"source.ifc";w,mat,rel,prop,ps,p_rel=fixture(p,"IFC4");source=p.read_bytes()
    db=run_ingest(tmp_path,[p])
    try:
        rows=db.execute("SELECT file_version_id,raw_json,derivative_sha256 FROM native_reader_records WHERE record_type='ifc_source_graph_chunk'").fetchall()
        assert rows
        got={}
        for row in rows:
            raw=json.loads(row["raw_json"])
            assert raw["source_sha256"]==row["file_version_id"]==hashlib.sha256(source).hexdigest()
            assert hashlib.sha256(_ifc_graph_canonical(raw).encode()).hexdigest()==row["derivative_sha256"]
            got.update({v["step_id"]:v for v in raw["records"]})
        assert {w,mat,rel,prop,ps,p_rel}<=set(got)
        assert got[rel]["entity_type"]=="IfcRelAssociatesMaterial"
        assert db.execute("SELECT COUNT(*) FROM ifc_elements").fetchone()[0]==1
    finally:db.close_all_connections()

def test_older_ifc_source_graph_backfill_only_once(tmp_path):
    from uuid import uuid4
    from types import SimpleNamespace
    from src.application.jobs.ingest_file_job import IngestFileJob
    from src.application.jobs.extract_job import ExtractJob
    p=tmp_path/"source.ifc";fixture(p,"IFC4")
    db=run_ingest(tmp_path,[p])
    try:
        run=db.execute("SELECT run_id,diagnostics_json FROM extraction_runs").fetchone()
        old=json.loads(run[1]);old.pop("ifc_authored_source_graph")
        db.execute("UPDATE extraction_runs SET diagnostics_json=? WHERE run_id=?",(json.dumps(old),run[0]))
        db.execute("DELETE FROM native_reader_records WHERE record_type='ifc_source_graph_chunk'");db.commit()
        jobs=[];ctx={"db":db,"manager":SimpleNamespace(submit=jobs.append)}
        IngestFileJob(uuid4().hex,"offline",str(p)).run(ctx)
        extracts=[j for j in jobs if isinstance(j,ExtractJob)]
        assert len(extracts)==1
        extracts[0].run(ctx)
        assert db.execute("SELECT COUNT(*) FROM native_reader_records WHERE record_type='ifc_source_graph_chunk'").fetchone()[0]>0
        jobs.clear()
        IngestFileJob(uuid4().hex,"offline",str(p)).run(ctx)
        assert not any(isinstance(j,ExtractJob) for j in jobs)
        assert db.execute("SELECT COUNT(*) FROM extraction_runs").fetchone()[0]==2
    finally:db.close_all_connections()
