"""Exact occurrence quantity evidence from actual IFC intake, archive and mounted chat."""
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
from types import SimpleNamespace
import pytest

from src.application.services.ifc_quantity_review import review_ifc_quantity
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.project_backup import create_backup,restore_backup
from src.infra.persistence.database_manager import DatabaseManager
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_engineering_document_workflow import run_ingest

ifcopenshell=pytest.importorskip("ifcopenshell")


def fixture(path):
    from ifcopenshell.guid import new
    f=ifcopenshell.file(schema="IFC4")
    unit=f.create_entity("IfcSIUnit",UnitType="AREAUNIT",Prefix="MILLI",Name="SQUARE_METRE")
    metres=f.create_entity("IfcSIUnit",UnitType="AREAUNIT",Name="SQUARE_METRE")
    units=f.create_entity("IfcUnitAssignment",Units=[unit])
    f.create_entity("IfcProject",GlobalId=new(),UnitsInContext=units)
    for index in range(4):
        wall=f.create_entity("IfcWall",GlobalId=new(),Name=f"Wall {index+1}")
        if index==2:
            # Type-only values must not be counted as occurrences.
            q=f.create_entity("IfcQuantityArea",Name="NetArea",AreaValue=999,Unit=metres)
            qs=f.create_entity("IfcElementQuantity",GlobalId=new(),Name="Qto_WallBaseQuantities",Quantities=[q])
            wt=f.create_entity("IfcWallType",GlobalId=new(),HasPropertySets=[qs])
            f.create_entity("IfcRelDefinesByType",GlobalId=new(),RelatedObjects=[wall],RelatingType=wt)
            continue
        q=f.create_entity("IfcQuantityArea",Name="NetArea",AreaValue=2000000 if index==0 else 3,
                          Unit=None if index==0 else metres)
        qs=f.create_entity("IfcElementQuantity",GlobalId=new(),Name="Qto_WallBaseQuantities",Quantities=[q])
        f.create_entity("IfcRelDefinesByProperties",GlobalId=new(),RelatedObjects=[wall],RelatingPropertyDefinition=qs)
        if index==3:
            duplicate=f.create_entity("IfcQuantityArea",Name="NetArea",AreaValue=99,Unit=metres)
            other=f.create_entity("IfcElementQuantity",GlobalId=new(),Name="Qto_WallBaseQuantities",Quantities=[duplicate])
            f.create_entity("IfcRelDefinesByProperties",GlobalId=new(),RelatedObjects=[wall],RelatingPropertyDefinition=other)
    f.write(str(path))


def test_explicit_units_and_partial_total_and_tamper(tmp_path):
    p=tmp_path/"model.ifc";fixture(p)
    db=run_ingest(tmp_path,[p])
    try:
        result=review_ifc_quantity(db,"offline",p.name,"IfcWall","Qto_WallBaseQuantities","NetArea")
        assert (len(result["measured"]),len(result["held"]))==(2,2)
        assert {q["reason"] for q in result["held"]}=={"DIRECT_QUANTITY_NOT_PRESENT","DUPLICATE_OR_CONFLICTING_DIRECT_QUANTITY"}
        assert result["complete_class_authored_total"] is None
        assert Decimal(result["covered_subtotal"])==Decimal("5")
        assert result["normalized_unit"]=="m²"
        assert {q["unit_basis"] for q in result["measured"]}=={"EXPLICIT_QUANTITY_UNIT","IFC_PROJECT_UNIT"}
        assert not result["geometry_independently_verified"]
        row=db.execute("SELECT raw_properties_json FROM ifc_elements WHERE file_version_id=? AND element_id=?",
                       (result["file_version_id"],result["measured"][0]["element_id"])).fetchone()
        data=json.loads(row[0])
        evidence=next(x["native_quantity_evidence"] for x in data.values() if "native_quantity_evidence" in x)
        evidence["occurrence_quantities"][0]["normalized_value"]="999"
        db.execute("UPDATE ifc_elements SET raw_properties_json=? WHERE file_version_id=? AND element_id=?",
                   (json.dumps(data),result["file_version_id"],result["measured"][0]["element_id"]));db.commit()
        with pytest.raises(ValueError,match="differs"):
            review_ifc_quantity(db,"offline",p.name,"IfcWall","Qto_WallBaseQuantities","NetArea")
    finally:db.close_all_connections()


@pytest.mark.skipif(not os.environ.get("SERAPEUM_PUBLIC_IFC_QUANTITY"),reason="Pinned publisher model")
def test_publisher_space_areas_and_restore(tmp_path):
    root=tmp_path/"project";root.mkdir()
    p=root/"Duplex_A_20110907.ifc";shutil.copy2(os.environ["SERAPEUM_PUBLIC_IFC_QUANTITY"],p)
    assert sha256_file(p)=="8355749520aa37e6b7596870b2ea92bc534a0f144c016d197c89946e19f7da34"
    # Independent literal STEP source record and relation oracle.
    raw=p.read_text(encoding="latin-1")
    areas={int(i):Decimal(v) for i,v in re.findall(r"#(\d+)=IFCQUANTITYAREA\('GSA BIM Area',\$,\$,([\d.E+-]+)\);",raw)}
    sets={int(s):int(q) for s,q in re.findall(r"#(\d+)=IFCELEMENTQUANTITY\('[^']+',#\d+,'GSA Space Areas',\$,'GSA BIM Area',\(#(\d+)\)\);",raw)}
    relations={int(s):(int(rel),int(product)) for rel,product,s in re.findall(
        r"#(\d+)=IFCRELDEFINESBYPROPERTIES\('[^']+',#\d+,\$,\$,\(#(\d+)\),#(\d+)\);",raw) if int(s) in sets}
    assert len(areas)==len(sets)==len(relations)==21
    assert "#16=IFCSIUNIT(*,.AREAUNIT.,$,.SQUARE_METRE.);" in raw.replace(" ","")
    expected=sum(areas.values(),Decimal(0))
    db=run_ingest(root,[p])
    try:
        query='Review IFC quantity "GSA BIM Area" set "GSA Space Areas" for IfcSpace in "Duplex_A_20110907.ifc"'
        ctl=SimpleNamespace(db=db,active_project_id="offline",orchestrator=None)
        response=run_mounted_chat_query(ctl,query)
        assert response["output_classification"]["category"]=="SOURCE_RECORDED_QUANTITY"
        assert not response["output_classification"]["can_govern_truth"]
        result=response["ifc_quantity_review"]
        natural=run_mounted_chat_query(ctl,'Show the authored IFC quantity "GSA BIM Area" from "GSA Space Areas" for spaces in the model.')
        assert natural["ifc_quantity_review"]==result
        assert natural["task_interpretation"]["selection"]["quantity_name"]=="GSA BIM Area"
        wrong=run_mounted_chat_query(ctl,'Show authored IFC quantity "Wrong area" in "GSA Space Areas" for spaces in the model.')
        assert wrong["compliance_status"]=="CONSEQUENTIAL_CLARIFICATION_REQUIRED"
        assert result["instance_count"]==21 and len(result["measured"])==21 and not result["held"]
        assert abs(Decimal(result["complete_class_authored_total"])-expected)<Decimal("0.000000001")
        for measured in result["measured"]:
            step=measured["quantity_step"];_,product=relations[measured["set_step"]]
            assert measured["relationship_step"]==relations[measured["set_step"]][0]
            assert measured["product_step"]==product and step==sets[measured["set_step"]]
            assert measured["unit_step"]==16 and abs(Decimal(measured["normalized_value"])-areas[step])<Decimal("0.000000001")
        missing=review_ifc_quantity(db,"offline",p.name,"IfcWall","BaseQuantities","NetVolume")
        assert not missing["measured"] and missing["complete_class_authored_total"] is None
        from src.application.services.engineering_context import set_engineering_context
        from src.tests.test_drawing_quantity_workflow import setup_reference
        from src.application.services.engineering_quantity_workflow import review_quantity_workflow
        from src.application.services.engineering_review_state import saved_review_currentness
        from openpyxl import load_workbook
        gd=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Fixture")
        ctl.global_db=gd
        prepare=query.replace("Review","Prepare",1)
        held=run_mounted_chat_query(ctl,prepare)["engineering_work_run"]
        assert held["state"]=="HOLD" and "adopted" in held["reason"]
        setup_reference(db,gd,tmp_path)
        work=run_mounted_chat_query(ctl,prepare)["engineering_work_run"]
        assert work["state"]=="PROPOSED",work
        assert work["result"]["computed_result"]==result["complete_class_authored_total"]
        assert len(work["inputs"])==21 and len(work["tool_results"])==1 and not work["can_govern_truth"]
        assert work["model_proposal"] is None
        assert saved_review_currentness(db,gd,"offline",work["run_id"])["can_export"]
        export=run_mounted_chat_query(ctl,"Export latest engineering review as Word and Excel")
        assert "artifact_receipt" in export,export
        folder=root/export["artifact_receipt"]["relative_path"]
        assert (folder/"review.docx").is_file()
        wb=load_workbook(folder/"review.xlsx",read_only=True)
        try:
            rows=list(wb["IFC Quantity Schedule"].values)
            assert len(rows)==22 and rows[1][0]==work["inputs"][0]["field"]
            assert rows[1][6]==work["inputs"][0]["normalized_value"]
            assert rows[1][8]==result["source_sha"]
        finally:wb.close()
        import copy
        forged=copy.deepcopy(work);forged["result"]["computed_result"]="999"
        db.execute("UPDATE engineering_work_runs SET payload_json=? WHERE run_id=?",(json.dumps(forged),work["run_id"]));db.commit()
        with pytest.raises(ValueError,match="recomputed"):
            review_quantity_workflow(db,gd,"offline",work["run_id"],"APPROVE","Must reject changed value")
        db.execute("UPDATE engineering_work_runs SET payload_json=? WHERE run_id=?",(json.dumps(work),work["run_id"]));db.commit()
        db_path=db.db_path;db.close_all_connections()
        target=tmp_path/"backup";target.mkdir()
        backup=create_backup(root,db_path,target)
        root.rename(tmp_path/"displaced");restore_backup(backup,root)
        restored=DatabaseManager(str(root/".serapeum"),project_id="offline")
        try:
            assert review_ifc_quantity(restored,"offline",p.name,"IfcSpace","GSA Space Areas","GSA BIM Area")==result
            assert saved_review_currentness(restored,gd,"offline",work["run_id"])["can_export"]
            assert review_quantity_workflow(restored,gd,"offline",work["run_id"],"APPROVE","Stage review only")["decision"]=="APPROVE"
            ctl.db=restored
            from src.tests.review_decision_contract import assert_decisions
            assert_decisions(restored,gd,work["run_id"],lambda:run_mounted_chat_query(ctl,prepare)["engineering_work_run"],
                 lambda rid,decision,note:review_quantity_workflow(restored,gd,"offline",rid,decision,note))
            pending=run_mounted_chat_query(ctl,prepare)["engineering_work_run"]
            d=ifcopenshell.open(str(p));q=d.by_id(result["measured"][0]["quantity_step"]);q.AreaValue+=1.0;d.write(str(p))
            from src.tests.test_engineering_boq_workflow import reingest
            reingest(restored,p)
            past=saved_review_currentness(restored,gd,"offline",work["run_id"])
            assert past["state"]=="REVIEW_REQUIRED" and past["historical_decision"]=="APPROVE" and not past["can_export"]
            with pytest.raises(ValueError,match="differs|revision|changed"):
                review_quantity_workflow(restored,gd,"offline",pending["run_id"],"APPROVE","Obsolete quantity source")
            revised=run_mounted_chat_query(ctl,prepare)["engineering_work_run"]
            assert revised["state"]=="PROPOSED" and abs(Decimal(revised["result"]["computed_result"])-Decimal(work["result"]["computed_result"])-Decimal(1))<Decimal("0.000000001")
        finally:restored.close_all_connections();gd.close_all_connections()
    finally:db.close_all_connections()
