"""Exact source rectangular sweep geometry; volume is not authored quantity or net takeoff."""
from decimal import Decimal, localcontext
import re

from src.application.services.ifc_quantity_review import _verified_native_class

COMMAND=re.compile(r'^\s*review\s+IFC\s+solid\s+volume\s+for\s+(Ifc[A-Za-z0-9]+)\s+in\s+"([^"\r\n]+\.ifc)"\s*\.?\s*$',re.I)


def review_ifc_solid_volume(db,project_id,name,entity_type):
    row,expected=_verified_native_class(db,project_id,name,entity_type,"NativeGeometryEvidence","native_geometry_evidence")
    measured=[];held=[]
    with localcontext() as ctx:
        ctx.prec=60
        for guid,record in sorted(expected.items()):
            if record["status"]!="RECTANGULAR_EXTRUSION_SOURCE_VERIFIED":
                held.append({"element_id":guid,**record})
                continue
            factor=Decimal(record["length_factor_to_m"])
            dims=[Decimal(x)*factor for x in record["dimensions_raw"]]
            if len(dims)!=3 or not all(x.is_finite() and x>0 for x in dims):
                raise ValueError("Invalid source geometry dimensions.")
            value=dims[0]*dims[1]*dims[2]
            measured.append({"element_id":guid,**record,"dimensions_m":[str(v) for v in dims],
                             "profile_area_m2":str(dims[0]*dims[1]),"solid_volume_m3":str(value)})
        subtotal=str(sum((Decimal(r["solid_volume_m3"]) for r in measured),Decimal(0))) if measured else None
    return {"status":"IFC_RECTANGULAR_SOLID_REVIEW_ONLY",
            "source_path":row["source_path"],"file_version_id":row["file_version_id"],"source_sha":row["sha256"],
            "project_id":project_id,"entity_type":entity_type,"instance_count":len(expected),
            "scope":"SUM_OF_SINGLE_DIRECT_RECTANGULAR_EXTRUSIONS_WITH_NO_DECLARED_OPENINGS",
            "measured":measured,"held":held,"covered_subtotal_m3":subtotal,
            "complete_class_solid_sum_m3":subtotal if not held else None,
            "material_or_net_quantity_verified":False,"quantity_approved":False}


def answer_ifc_solid_volume_command(db,project_id,query):
    m=COMMAND.fullmatch(query)
    if not m:return None
    try:
        result=review_ifc_solid_volume(db,project_id,m[2],m[1])
    except (ValueError,RuntimeError,OSError,KeyError,TypeError,ImportError,ArithmeticError) as exc:
        return {"answer":f"IFC solid volume unavailable: {exc}","citations":[],"mode":"refused",
                "compliance_status":"PROJECT_SOURCE_NOT_READY"}
    lines=[f"{m[1]} in {m[2]}: {len(result['measured'])}/{result['instance_count']} direct rectangular solids, {len(result['held'])} held."]
    if result["complete_class_solid_sum_m3"] is not None:
        lines.append(f"Calculated sum of represented solid volumes: {result['complete_class_solid_sum_m3']} m³.")
    elif result["covered_subtotal_m3"] is not None:
        lines.append(f"Covered solids subtotal: {result['covered_subtotal_m3']} m³. Complete class total not established.")
    else:
        lines.append("No qualified rectangular solid volume.")
    lines.append("Geometry-derived x × y × extrusion depth, in verified units. No declared openings for counted solids; overlapping solids, material, net and contractual quantity not certified.")
    return {"answer":"\n".join(lines),"citations":[{"source":"project","file":m[2],"table":"ifc_elements","file_version_id":result["file_version_id"],
            "source_sha256":result["source_sha"],"location":f"{m[1]} / Body / rectangular extrusion"}],
            "mode":"answered","scope_authority":"PROJECT_EVIDENCE","compliance_status":"ANSWERED_WITH_PROJECT_GROUNDED_SUPPORT",
            "supporting_only":True,"ifc_solid_review":result}
