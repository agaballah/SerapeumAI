"""Source-bound rectangular extrusion geometry, independent STEP oracle, recovery."""
from decimal import Decimal,localcontext
import json
import os
from pathlib import Path
import re
import shutil
from types import SimpleNamespace

import pytest
from src.application.services.ifc_geometry_review import review_ifc_solid_volume
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.project_backup import create_backup,restore_backup
from src.infra.persistence.database_manager import DatabaseManager
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_engineering_document_workflow import run_ingest

ifcopenshell=pytest.importorskip("ifcopenshell")


def fixture(path):
    from ifcopenshell.guid import new
    f=ifcopenshell.file(schema="IFC4")
    unit=f.create_entity("IfcSIUnit",UnitType="LENGTHUNIT",Prefix="MILLI",Name="METRE")
    f.create_entity("IfcProject",GlobalId=new(),UnitsInContext=f.create_entity("IfcUnitAssignment",Units=[unit]))
    point=f.create_entity("IfcCartesianPoint",Coordinates=(0.,0.,0.))
    axis=f.create_entity("IfcAxis2Placement3D",Location=point)
    context=f.create_entity("IfcGeometricRepresentationContext",CoordinateSpaceDimension=3,WorldCoordinateSystem=axis)
    for i in range(3):
        profile=f.create_entity("IfcRectangleProfileDef",ProfileType="AREA",XDim=5000.,YDim=2000.)
        direction=f.create_entity("IfcDirection",DirectionRatios=(0.,0.,1.) if i!=2 else (1.,0.,1.))
        solid=f.create_entity("IfcExtrudedAreaSolid",SweptArea=profile,Position=axis,ExtrudedDirection=direction,Depth=300.)
        body=f.create_entity("IfcShapeRepresentation",ContextOfItems=context,RepresentationIdentifier="Body",RepresentationType="SweptSolid",Items=[solid])
        wall=f.create_entity("IfcWall",GlobalId=new(),Representation=f.create_entity("IfcProductDefinitionShape",Representations=[body]))
        if i==1:
            opening=f.create_entity("IfcOpeningElement",GlobalId=new())
            f.create_entity("IfcRelVoidsElement",GlobalId=new(),RelatingBuildingElement=wall,RelatedOpeningElement=opening)
    f.write(str(path))


def test_geometry_unit_conversion_and_holds(tmp_path):
    p=tmp_path/"model.ifc";fixture(p)
    db=run_ingest(tmp_path,[p])
    try:
        result=review_ifc_solid_volume(db,"offline",p.name,"IfcWall")
        assert result["instance_count"]==3 and len(result["measured"])==1
        assert Decimal(result["covered_subtotal_m3"])==Decimal("3")
        assert result["complete_class_solid_sum_m3"] is None
        assert {r["reason"] for r in result["held"]}=={"DECLARED_OPENINGS_REQUIRE_NET_GEOMETRY","EXTRUSION_NOT_NORMAL_TO_PROFILE"}
        row=db.execute("SELECT raw_properties_json FROM ifc_elements WHERE file_version_id=? AND element_id=?",(result["file_version_id"],result["measured"][0]["element_id"])).fetchone()
        data=json.loads(row[0]);e=next(x["native_geometry_evidence"] for x in data.values() if "native_geometry_evidence" in x)
        e["dimensions_raw"][0]="999"
        db.execute("UPDATE ifc_elements SET raw_properties_json=? WHERE file_version_id=? AND element_id=?",(json.dumps(data),result["file_version_id"],result["measured"][0]["element_id"]));db.commit()
        with pytest.raises(ValueError,match="differs"):
            review_ifc_solid_volume(db,"offline",p.name,"IfcWall")
    finally:db.close_all_connections()


@pytest.mark.skipif(not os.environ.get("SERAPEUM_PUBLIC_IFC_QUANTITY"),reason="Pinned publisher model")
def test_published_footing_solid_volumes_and_restore(tmp_path):
    root=tmp_path/"project";root.mkdir()
    p=root/"Duplex_A_20110907.ifc";shutil.copy2(os.environ["SERAPEUM_PUBLIC_IFC_QUANTITY"],p)
    assert sha256_file(p)=="8355749520aa37e6b7596870b2ea92bc534a0f144c016d197c89946e19f7da34"
    raw=p.read_text(encoding="latin-1")
    # Independently link literal STEP entities, not IfcOpenShell-derived dimensions.
    profiles={int(i):(Decimal(x),Decimal(y)) for i,x,y in re.findall(r"#(\d+)=IFCRECTANGLEPROFILEDEF\(\.AREA\.,\$,#\d+,([\d.E+-]+),([\d.E+-]+)\);",raw)}
    solids={int(i):(int(profile),Decimal(depth)) for i,profile,depth in re.findall(r"#(\d+)=IFCEXTRUDEDAREASOLID\(#(\d+),#\d+,#9,([\d.E+-]+)\);",raw)}
    body={int(i):int(solid) for i,solid in re.findall(r"#(\d+)=IFCSHAPEREPRESENTATION\(#\d+,'Body','SweptSolid',\(#(\d+)\)\);",raw)}
    shape={int(i):int(r) for i,r in re.findall(r"#(\d+)=IFCPRODUCTDEFINITIONSHAPE\(\$,\$,\(#(\d+)\)\);",raw)}
    footings={int(i):int(rep) for i,rep in re.findall(r"#(\d+)=IFCFOOTING\('[^']+',#\d+,'[^']+',\$,'[^']+',#\d+,#(\d+),'[^']+',\.STRIP_FOOTING\.\);",raw)}
    # All seven footings directly carry a rectangular extrusion, metre units.
    assert "#15=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);" in raw
    expected={}
    with localcontext() as ctx:
        ctx.prec=60
        for product,rep in footings.items():
            s=body[shape[rep]];profile,depth=solids[s]
            x,y=profiles[profile]
            expected[product]=(s,profile,x*y*depth)
        assert len(expected)==7
        total=sum((r[2] for r in expected.values()),Decimal(0))
    db=run_ingest(root,[p])
    try:
        ctl=SimpleNamespace(db=db,active_project_id="offline",orchestrator=None)
        answer=run_mounted_chat_query(ctl,f'Review IFC solid volume for IfcFooting in "{p.name}"')
        result=answer["ifc_solid_review"]
        assert len(result["measured"])==7 and not result["held"]
        assert abs(Decimal(result["complete_class_solid_sum_m3"])-total)<Decimal("0.000000001")
        for row in result["measured"]:
            solid,profile,value=expected[row["product_step"]]
            assert row["solid_step"]==solid and row["profile_step"]==profile and row["unit_step"]==15
            assert abs(Decimal(row["solid_volume_m3"])-value)<Decimal("0.000000001")
        assert not result["material_or_net_quantity_verified"]
        wall=review_ifc_solid_volume(db,"offline",p.name,"IfcWallStandardCase")
        assert len(wall["measured"])==34 and len(wall["held"])==22 and wall["complete_class_solid_sum_m3"] is None
        db_path=db.db_path;db.close_all_connections()
        dest=tmp_path/"backup";dest.mkdir()
        backup=create_backup(root,db_path,dest)
        root.rename(tmp_path/"displaced");restore_backup(backup,root)
        restored=DatabaseManager(str(root/".serapeum"),project_id="offline")
        try:assert review_ifc_solid_volume(restored,"offline",p.name,"IfcFooting")==result
        finally:restored.close_all_connections()
    finally:db.close_all_connections()
