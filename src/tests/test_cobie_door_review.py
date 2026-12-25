"""Explicit source relationships, no storey-as-room shortcut."""
import ifcopenshell
from ifcopenshell.guid import new
from src.engine.extractors.ifc_extractor import IFCExtractor
from src.application.services.cobie_space_review import reconcile_doors

def row(n,values):return {"row":n,"values":values,"cells":{}}

def test_door_direct_type_container_boundary_exact_step(tmp_path,monkeypatch):
    f=ifcopenshell.file(schema="IFC4")
    d=f.create_entity("IfcDoor",GlobalId=new(),Name="D1")
    t=f.create_entity("IfcDoorType",GlobalId=new(),Name="T1",PredefinedType="DOOR",OperationType="SINGLE_SWING_LEFT")
    s=f.create_entity("IfcSpace",GlobalId=new(),Name="R1")
    floor=f.create_entity("IfcBuildingStorey",GlobalId=new(),Name="L1")
    r=f.create_entity("IfcRelDefinesByType",GlobalId=new(),RelatedObjects=[d],RelatingType=t)
    c=f.create_entity("IfcRelContainedInSpatialStructure",GlobalId=new(),RelatedElements=[d],RelatingStructure=floor)
    b=f.create_entity("IfcRelSpaceBoundary",GlobalId=new(),RelatingSpace=s,RelatedBuildingElement=d,PhysicalOrVirtualBoundary="PHYSICAL",InternalOrExternalBoundary="INTERNAL")
    p=tmp_path/"door.ifc";f.write(str(p));raw=p.read_text()
    monkeypatch.setattr("src.engine.extractors.ifc_extractor._IFC_GRAPH_BYTES",100)
    res=IFCExtractor().extract(str(p));assert res.success and res.metadata["ifc_authored_source_graph"]["status"]=="HOLD"
    n=next(x["data"]["NativeDoorEvidence"] for x in res.records if "NativeDoorEvidence" in x["data"])
    assert n["raw_door"] in raw and n["step_id"]==d.id()
    for k,rel,target in (("type",r,t),("container",c,floor),("boundary",b,s)):
        [link]=n[k];assert link["relationship_step"]==rel.id() and link["target_guid"]==target.GlobalId
        assert link["relationship_raw"] in raw and link["target_raw"] in raw

def test_review_never_infers_room_from_storey_or_merges_duplicate_keys():
    d,t,s,floor=[new() for _ in range(4)]
    v={"Name":"D-1","TypeName":"T1","Space":"R1","Description":"Door","ExtObject":"IfcDoor","ExtIdentifier":d}
    native={d:{"name":"D1","type":[{"target_guid":t,"target_class":"IfcDoorType"}],"container":[{"target_guid":floor,"target_class":"IfcBuildingStorey"}],"boundary":[]}}
    tr=[row(2,{"Name":"T1","ExtIdentifier":t,"ExtObject":"IfcDoorType"})];sr=[row(2,{"Name":"R1","ExtIdentifier":s,"ExtObject":"IfcSpace"})]
    rows,counts=reconcile_doors([row(2,v)],tr,sr,native)
    assert rows[0]["field_checks"]=={"name":"DIFFERS","type":"AGREES","space":"HOLD"}
    native[d]["boundary"]=[{"target_guid":s,"target_class":"IfcSpace"}]
    rows,counts=reconcile_doors([row(2,v)],tr,sr,native)
    assert rows[0]["field_checks"]["space"]=="AGREES"
    rows,_=reconcile_doors([row(2,v)],tr,sr+sr,native)
    assert rows[0]["field_checks"]["space"]=="HOLD"
    rows,_=reconcile_doors([row(2,v),row(3,v)],tr,sr,native)
    assert all(x["state"]=="HOLD_DUPLICATE_REGISTER_GUID" for x in rows)
