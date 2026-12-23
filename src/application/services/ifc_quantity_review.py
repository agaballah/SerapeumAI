"""Read explicitly authored occurrence quantities from verified IFC source evidence."""
from decimal import Decimal, localcontext
import json
import re

from src.application.services.engineering_boq_workflow import _source
from src.engine.extractors.ifc_extractor import IFCExtractor
from src.infra.persistence.original_archive import sha256_file

COMMAND=re.compile(r'^\s*review\s+IFC\s+quantity\s+"([^"\r\n]+)"\s+set\s+"([^"\r\n]+)"\s+for\s+(Ifc[A-Za-z0-9]+)\s+in\s+"([^"\r\n]+\.ifc)"\s*\.?\s*$',re.I)


def review_ifc_quantity(db,project_id,name,entity_type,set_name,quantity_name):
    if db.project_id!=project_id:
        raise ValueError("IFC project mismatch.")
    row,archive=_source(db,project_id,name,"ifc")
    # Use the incumbent app-owned isolated reader in frozen builds, never an
    # import into the GUI process of the native IFC package.
    source=IFCExtractor().extract(str(archive))
    if not source.success or sha256_file(archive)!=row["sha256"]:
        raise ValueError("Exact IFC source cannot be verified.")
    expected={}
    for record in source.records:
        data=record["data"]
        if record["type"]=="ifc_element_metadata" and data["EntityType"].casefold()==entity_type.casefold() and "NativeQuantityEvidence" in data:
            guid=data["ElementId"]
            if guid in expected:
                raise ValueError("Duplicate source IFC GlobalId or quantity evidence record.")
            expected[guid]=data["NativeQuantityEvidence"]
    if not expected or len(expected)>10000:
        raise ValueError("Exact IFC instance class missing or exceeds bounded review.")
    persisted=db.execute("SELECT element_id,raw_properties_json FROM ifc_elements WHERE file_version_id=? AND lower(entity_type)=?",
                         (row["file_version_id"],entity_type.casefold())).fetchall()
    if set(r[0] for r in persisted)!=set(expected):
        raise ValueError("Stored IFC element identities do not match exact source.")
    for r in persisted:
        psets=json.loads(r[1])
        evidence=[p["native_quantity_evidence"] for p in psets.values() if "native_quantity_evidence" in p]
        if len(evidence)!=1 or evidence[0]!=expected[r[0]]:
            raise ValueError("Stored native IFC quantity evidence missing or differs; re-extract the current source.")
    measured=[];held=[]
    for guid,record in sorted(expected.items()):
        qs=record["occurrence_quantities"]
        matched=[q for q in qs if q.get("set_name")==set_name and q.get("quantity_name")==quantity_name]
        reason=None
        if any(q["status"]=="UNSUPPORTED_QUANTITY_RELATIONSHIP" for q in qs):
            reason="UNSUPPORTED_OCCURRENCE_RELATIONSHIP"
        elif not matched:
            reason="DIRECT_QUANTITY_NOT_PRESENT"
        elif len(matched)!=1:
            reason="DUPLICATE_OR_CONFLICTING_DIRECT_QUANTITY"
        elif matched[0]["status"]!="AUTHORED_VALUE_UNIT_VERIFIED":
            reason="DIRECT_QUANTITY_UNIT_OR_VALUE_UNVERIFIED"
        if reason:
            held.append({"element_id":guid,"product_step":record["product_step"],"reason":reason})
        else:
            measured.append({"element_id":guid,"product_step":record["product_step"],**matched[0]})
    units={q["normalized_unit"] for q in measured}
    total=None;subtotal=None
    if len(units)==1:
        with localcontext() as ctx:
            ctx.prec=60
            subtotal=str(sum((Decimal(r["normalized_value"]) for r in measured),Decimal(0)))
        if not held:
            total=subtotal
    return {"status":"IFC_AUTHORED_QUANTITY_REVIEW_ONLY","source_path":row["source_path"],
            "source_sha":row["sha256"],"file_version_id":row["file_version_id"],"project_id":project_id,
            "entity_type":entity_type,"set_name":set_name,"quantity_name":quantity_name,
            "scope":"EXACT_INSTANCE_CLASS_DIRECT_AUTHORED_QUANTITY_ONLY","instance_count":len(expected),
            "measured":measured,"held":held,"normalized_unit":next(iter(units)) if len(units)==1 else None,
            "covered_subtotal":subtotal,"complete_class_authored_total":total,
            "geometry_independently_verified":False,"quantity_approved":False}


def answer_ifc_quantity_command(db,project_id,query):
    m=COMMAND.fullmatch(query)
    if not m:
        return None
    try:
        result=review_ifc_quantity(db,project_id,m[4],m[3],m[2],m[1])
    except (ValueError,RuntimeError,OSError,KeyError,TypeError,ImportError) as exc:
        return {"answer":f"IFC authored quantity review unavailable: {exc}","citations":[],"mode":"refused",
                "compliance_status":"PROJECT_SOURCE_NOT_READY"}
    lines=[f"{m[3]} · {m[2]} / {m[1]} · {m[4]}",
           f"Direct authored quantities verified for {len(result['measured'])}/{result['instance_count']} exact-class instances; {len(result['held'])} held."]
    if result["complete_class_authored_total"] is not None:
        lines.append(f"Authored quantity total: {result['complete_class_authored_total']} {result['normalized_unit']}.")
    elif result["covered_subtotal"] is not None:
        lines.append(f"Partial authored subtotal: {result['covered_subtotal']} {result['normalized_unit']}. No complete class total.")
    else:
        lines.append("No complete compatible authored quantity total.")
    lines.append("Native authored values only, not an independent geometry measurement or approved takeoff.")
    return {"answer":"\n".join(lines),"citations":[{"source":"project","file":m[4],
            "table":"ifc_elements","file_version_id":result["file_version_id"],"source_sha256":result["source_sha"],
            "location":f"{m[3]} / {m[2]} / {m[1]}"}],"mode":"answered","scope_authority":"PROJECT_EVIDENCE",
            "compliance_status":"ANSWERED_WITH_PROJECT_GROUNDED_SUPPORT","supporting_only":True,"ifc_quantity_review":result}
