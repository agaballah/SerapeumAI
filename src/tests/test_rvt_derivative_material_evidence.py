import pytest
import ifcopenshell
from ifcopenshell import guid
from src.engine.extractors.rvt_derivative_material_evidence import capture_associations

def test_layer_and_material_graph_is_source_bound_derivative_only(tmp_path):
    f=ifcopenshell.file(schema="IFC4")
    mat=f.create_entity("IfcMaterial",Name="Concrete")
    layer=f.create_entity("IfcMaterialLayer",Material=mat,LayerThickness=0.2)
    layers=f.create_entity("IfcMaterialLayerSet",MaterialLayers=[layer],LayerSetName="Wall Type")
    usage=f.create_entity("IfcMaterialLayerSetUsage",ForLayerSet=layers,LayerSetDirection="AXIS2",DirectionSense="POSITIVE",OffsetFromReferenceLine=0.)
    wall=f.create_entity("IfcWall",GlobalId=guid.new(),Tag="123")
    f.create_entity("IfcRelAssociatesMaterial",GlobalId=guid.new(),RelatedObjects=[wall],RelatingMaterial=usage)
    path=tmp_path/"scaffold.ifc";f.write(str(path))
    rows=capture_associations(path,{"123"},10)
    assert len(rows)==1
    key,kind,row=rows[0]
    assert kind=="rvt_derivative_material_association"
    assert row["use"]=="RVT_SCAFFOLD_DERIVATIVE_REVIEW_ONLY"
    assert row["related_objects"][0]["native_id_candidate"]=="123"
    assert row["material_graph"][str(mat.id())]["attributes"]["Name"]=="Concrete"
    assert row["material_graph"][str(layer.id())]["attributes"]["LayerThickness"]==0.2
    assert capture_associations(path,set(),10)[0][2]["related_objects"][0]["native_id_candidate"] is None
    with pytest.raises(ValueError,match="budget"):
        capture_associations(path,{"123"},0)


def test_protected_scaffold_material_read_matches_native_source(tmp_path):
    from src.engine.extractors.rvt_derivative_material_evidence import capture_associations_protected
    import json
    f=ifcopenshell.file(schema="IFC4")
    mat=f.create_entity("IfcMaterial",Name="Concrete")
    wall=f.create_entity("IfcWall",GlobalId=guid.new(),Tag="123")
    f.create_entity("IfcRelAssociatesMaterial",GlobalId=guid.new(),RelatedObjects=[wall],RelatingMaterial=mat)
    p=tmp_path/"scaffold.ifc";f.write(str(p));before=p.read_bytes()
    assert capture_associations_protected(p,{"123"},10)==json.loads(json.dumps(capture_associations(p,{"123"},10)))
    assert p.read_bytes()==before


def test_app_owned_ifc_material_runner_fixed_mode_and_source_receipt(tmp_path,monkeypatch):
    import sys,json,hashlib
    from scripts.read_ifc import main
    f=ifcopenshell.file(schema="IFC4")
    mat=f.create_entity("IfcMaterial",Name="Concrete")
    wall=f.create_entity("IfcWall",GlobalId=guid.new(),Tag="123")
    f.create_entity("IfcRelAssociatesMaterial",GlobalId=guid.new(),RelatedObjects=[wall],RelatingMaterial=mat)
    p=tmp_path/"source.ifc";f.write(str(p));out=tmp_path/"materials.json";sha=hashlib.sha256(p.read_bytes()).hexdigest()
    monkeypatch.setattr(sys,"argv",["read_ifc.py",str(p),str(out),"--rvt-materials","10"])
    assert main()==0
    data=json.loads(out.read_bytes())
    assert data["source_sha256"]==sha and len(data["rows"])==1
    assert data["rows"][0][2]["related_objects"][0]["native_id_candidate"] is None
