"""The scoped spatial identity lane survives a whole-graph hold."""
import ifcopenshell,json
from ifcopenshell.guid import new
from src.engine.extractors.ifc_extractor import IFCExtractor
from src.application.services.cobie_space_review import reconcile

def test_space_native_identity_and_exact_parent_under_graph_hold(tmp_path,monkeypatch):
    f=ifcopenshell.file(schema="IFC4");space=f.create_entity("IfcSpace",GlobalId=new(),Name="1A",LongName="Room A")
    storey=f.create_entity("IfcBuildingStorey",GlobalId=new(),Name="Ground")
    rel=f.create_entity("IfcRelAggregates",GlobalId=new(),RelatingObject=storey,RelatedObjects=[space])
    p=tmp_path/"model.ifc";f.write(str(p));raw=p.read_text()
    monkeypatch.setattr("src.engine.extractors.ifc_extractor._IFC_GRAPH_BYTES",100)
    result=IFCExtractor().extract(str(p));assert result.success and result.metadata["ifc_authored_source_graph"]["status"]=="HOLD"
    assert result.metadata["ifc_space_identity_evidence"]["count"]==1
    n=next(r["data"]["NativeSpaceEvidence"] for r in result.records if "NativeSpaceEvidence" in r["data"])
    assert n["raw_space"] in raw and n["step_id"]==space.id()
    assert n["parents"][0]["relationship_raw"] in raw and n["parents"][0]["relationship_step"]==rel.id()
    assert n["parents"][0]["parent_raw"] in raw and n["parents"][0]["parent_guid"]==storey.GlobalId

def row(n,v):return {"row":n,"values":v,"cells":{}}
def test_exact_guid_not_fuzzy_name_and_parent_conflict_visible():
    g="0abcdefghijklmnopqrstu";floor="1abcdefghijklmnopqrstu";other="2abcdefghijklmnopqrstu"
    assert len(g)==22
    # Different workbook label cannot override authored IFC name; storey GUID disagreement visible.
    n={g:{"guid":g,"class":"IfcSpace","name":"A-1","long_name":"Room","parents":[{"parent_class":"IfcBuildingStorey","parent_guid":floor}]}}
    fs=[row(2,{"Name":"Ground","ExtObject":"IfcBuildingStorey","ExtIdentifier":other})]
    v={"Name":"A1","Description":"Room","FloorName":"Ground","ExtObject":"IfcSpace","ExtIdentifier":g}
    rows,counts=reconcile([row(2,v),row(3,{**v,"ExtIdentifier":"n/a"})],fs,n)
    assert rows[0]["state"]=="EXACT_GUID_CANDIDATE" and rows[0]["field_checks"]=={"name":"DIFFERS","description":"AGREES","floor":"DIFFERS"}
    assert rows[1]["state"]=="HOLD_NO_MODEL_GUID" and rows[1]["native"] is None
    again,_=reconcile([row(2,v),row(3,v)],fs,n)
    assert all(x["state"]=="HOLD_DUPLICATE_REGISTER_GUID" for x in again)

def test_older_space_projection_backfilled_once(tmp_path):
    from uuid import uuid4
    from types import SimpleNamespace
    from src.tests.test_engineering_document_workflow import run_ingest
    from src.application.jobs.ingest_file_job import IngestFileJob
    from src.application.jobs.extract_job import ExtractJob
    f=ifcopenshell.file(schema="IFC4");s=f.create_entity("IfcSpace",GlobalId=new(),Name="Room",LongName="Room")
    p=tmp_path/"space.ifc";f.write(str(p));db=run_ingest(tmp_path,[p])
    try:
        run=db.execute("SELECT run_id,diagnostics_json FROM extraction_runs").fetchone()
        old=json.loads(run[1]);old.pop("ifc_space_identity_evidence")
        db.execute("UPDATE extraction_runs SET diagnostics_json=? WHERE run_id=?",(json.dumps(old),run[0]))
        row=db.execute("SELECT raw_properties_json FROM ifc_elements WHERE element_id=?",(s.GlobalId,)).fetchone()
        raw=json.loads(row[0])
        for v in raw.values():v.pop("native_space_evidence",None)
        db.execute("UPDATE ifc_elements SET raw_properties_json=? WHERE element_id=?",(json.dumps(raw),s.GlobalId));db.commit()
        jobs=[];ctx={"db":db,"manager":SimpleNamespace(submit=jobs.append)}
        IngestFileJob(uuid4().hex,"offline",str(p)).run(ctx)
        [extract]=[j for j in jobs if isinstance(j,ExtractJob)];extract.run(ctx)
        assert db.execute("SELECT raw_properties_json FROM ifc_elements WHERE element_id=?",(s.GlobalId,)).fetchone()[0].find("native_space_evidence")>=0
        jobs.clear();IngestFileJob(uuid4().hex,"offline",str(p)).run(ctx)
        assert not any(isinstance(j,ExtractJob) for j in jobs)
    finally:db.close_all_connections()
