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
