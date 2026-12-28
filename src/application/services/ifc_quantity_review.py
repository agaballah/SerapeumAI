"""Read explicitly authored occurrence quantities from verified IFC source evidence."""
from decimal import Decimal, localcontext
from functools import lru_cache
import json
import re

from src.application.services.engineering_boq_workflow import _source
from src.engine.extractors.ifc_extractor import IFCExtractor
from src.infra.persistence.original_archive import sha256_file

COMMAND=re.compile(r'^\s*review\s+IFC\s+quantity\s+"([^"\r\n]+)"\s+set\s+"([^"\r\n]+)"\s+for\s+(Ifc[A-Za-z0-9]+)\s+in\s+"([^"\r\n]+\.ifc)"\s*\.?\s*$',re.I)


@lru_cache(maxsize=3)
def _source_class_receipt(archive,digest,entity_type,source_key):
    # Use the incumbent app-owned isolated reader in frozen builds, never an
    # import into the GUI process of the native IFC package.
    source=IFCExtractor().extract(str(archive))
    if not source.success or sha256_file(archive)!=digest:
        raise ValueError("Exact IFC source cannot be verified.")
    expected={}
    for record in source.records:
        data=record["data"]
        if record["type"]=="ifc_element_metadata" and data["EntityType"].casefold()==entity_type.casefold() and source_key in data:
            guid=data["ElementId"]
            if guid in expected:
                raise ValueError("Duplicate source IFC GlobalId or quantity evidence record.")
            expected[guid]=data[source_key]
    if not expected or len(expected)>10000:
        raise ValueError("Exact IFC instance class missing or exceeds bounded review.")
    return expected


def _verified_native_class(db,project_id,name,entity_type,source_key,stored_key,*,allow_partial=False):
    if db.project_id!=project_id:
        raise ValueError("IFC project mismatch.")
    row,archive=_source(db,project_id,name,"ifc",allow_partial_ifc_space_review=allow_partial)
    expected=_source_class_receipt(str(archive),row["sha256"],entity_type,source_key)
    if sha256_file(archive)!=row["sha256"]:raise ValueError("Exact IFC archive changed.")
    persisted=db.execute("SELECT element_id,raw_properties_json FROM ifc_elements WHERE file_version_id=? AND lower(entity_type)=?",
                         (row["file_version_id"],entity_type.casefold())).fetchall()
    if set(r[0] for r in persisted)!=set(expected):
        raise ValueError("Stored IFC element identities do not match exact source.")
    for r in persisted:
        psets=json.loads(r[1])
        evidence=[p[stored_key] for p in psets.values() if stored_key in p]
        if len(evidence)!=1 or evidence[0]!=expected[r[0]]:
            raise ValueError("Stored native IFC evidence missing or differs; re-extract the current source.")
    return row,expected


def review_ifc_quantity(db,project_id,name,entity_type,set_name,quantity_name):
    row,expected=_verified_native_class(db,project_id,name,entity_type,"NativeQuantityEvidence","native_quantity_evidence")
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


PREPARE_COMMAND=re.compile(COMMAND.pattern.replace("review","prepare",1),re.I)
FORMULA="ifc_authored_quantity_sum"


def _report_inputs(db,project_id,review):
    row,_=_source(db,project_id,review["source_path"],"ifc")
    if row["file_version_id"]!=review["file_version_id"] or row["sha256"]!=review["source_sha"]:
        raise ValueError("IFC source revision changed.")
    return [{"input_kind":"IFC_AUTHORED_QUANTITY","field":q["element_id"],"source_path":row["source_path"],
             "file_version_id":row["file_version_id"],"source_sha256":row["sha256"],
             "archive_relpath":row["archive_relpath"],
             "location":f"STEP #{q['product_step']} / set #{q['set_step']} / quantity #{q['quantity_step']}",
             "quote":q["raw_quantity"],"source_value":str(q["value"]),"source_unit":q["unit_raw"] or q["unit_basis"],
             "normalized_value":q["normalized_value"],"normalized_unit":q["normalized_unit"],
             "quantity_evidence":q,"classification":"NATIVE_AUTHORED_VALUE_NOT_GEOMETRY_VERIFIED"}
            for q in review["measured"]]


def _report_result(review):
    if review["complete_class_authored_total"] is None or review["held"]:
        raise ValueError(f"Complete class authored quantity unavailable: {len(review['held'])} held of {review['instance_count']} instances.")
    if len(review["measured"])>120:
        raise ValueError("Quantity report exceeds bounded evidence schedule; narrow the requested class.")
    return {"formula_id":FORMULA,"formula_or_operation":"Sum of direct authored occurrence values in compatible verified units",
            "computed_result":review["complete_class_authored_total"],"result_unit":review["normalized_unit"],
            "summary":f"{review['instance_count']} {review['entity_type']} instances: authored total {review['complete_class_authored_total']} {review['normalized_unit']}. Not an independently measured quantity.",
            "entity_type":review["entity_type"],"set_name":review["set_name"],"quantity_name":review["quantity_name"],
            "instance_count":review["instance_count"],"classification":"AUTHORED_QUANTITY_REVIEW_ONLY",
            "geometry_independently_verified":False,"can_govern_truth":False}


def _method_reference(db,global_db,project_id):
    from src.application.services.procedure_catalog import status
    method=status(db,global_db,project_id,"U03")
    if method["state"]!="BOUND_REVIEW_ONLY":
        raise ValueError("IFC quantity report requires a current adopted measurement method and professional policies: "+"; ".join(method["holds"]))
    bound=method["binding"]["source"]
    return {**bound,"path":bound["locator"],"standard_title":bound["code"],"method_quote":bound["excerpt"]}


def _report_route(query):
    from src.application.services.ifc_geometry_review import PREPARE_COMMAND as GEOMETRY_PREPARE
    match=PREPARE_COMMAND.fullmatch(query or "")
    if match:return match,False
    match=GEOMETRY_PREPARE.fullmatch(query or "")
    return match,True


def is_ifc_report_request(query):
    return bool(_report_route(query)[0])


def _bound_report(db,project_id,m,geometry):
    if geometry:
        from src.application.services.ifc_geometry_review import review_ifc_solid_volume,report_result,report_inputs
        review=review_ifc_solid_volume(db,project_id,m[2],m[1])
        return report_result(review),report_inputs(db,project_id,review)
    review=review_ifc_quantity(db,project_id,m[4],m[3],m[2],m[1])
    return _report_result(review),_report_inputs(db,project_id,review)


def prepare_ifc_quantity_report(db,global_db,project_id,query,*,governing_reference=None):
    """Use the existing durable U03 review pipeline; do not approve source quantities."""
    m,geometry=_report_route(query)
    if not m:return None
    from src.application.services.ifc_geometry_review import FORMULA as GEOMETRY_FORMULA,audit_geometry_products,close_arithmetic
    formula=GEOMETRY_FORMULA if geometry else FORMULA
    classification="IFC_RECTANGULAR_SOLID_REVIEW_ONLY" if geometry else "AUTHORED_QUANTITY_REVIEW_ONLY"
    from src.application.services.engineering_request import EngineeringRequest
    from src.application.services.engineering_context import get_engineering_context,validate_current_context,quantity_use_basis
    from src.application.services.procedure_catalog import resolve_reference_roles
    context=get_engineering_context(db,project_id)
    task=EngineeringRequest(db,project_id,query,global_db=global_db,journey="U03",intent="IFC_SOLID_VOLUME_REPORT" if geometry else "IFC_AUTHORED_QUANTITY_REPORT",
                            deliverable="Native IFC solid volume schedule, review only" if geometry else "Native authored IFC quantity schedule, review only",allowed_tools=("calculator.local",),max_calls=121 if geometry else 1)
    inputs=[];references=[];roles={};results=[];basis=None
    hold_note=("Sum of represented individual rectangular solids only; overlap, net, material and method applicability not certified." if geometry else "Authored IFC quantity values are not independently geometry-measured; method applicability, exclusions and reporting basis require engineer review.")
    def finish(state,reason,result=None):
        payload={"run_id":task.run_id,"project_id":project_id,"phase":(context or {}).get("stage"),
                 "engineering_context":context,"quantity_use_basis":basis,"formula_id":formula,
                 "state":state,"reason":reason,"inputs":inputs,"references":references,"reference_roles":roles,
                 "tool_results":results,"result":result,"model_proposal":None,"can_govern_truth":False}
        task.finish(state,payload,classification=classification if state=="PROPOSED" else "UNRESOLVED",
                    holds=[hold_note] if state=="PROPOSED" else [reason])
        return {"answer":reason+("\n"+result["summary"]+"\nSaved review can be exported as Word and Excel." if result else ""),
                "mode":"answered" if result else "refused","engineering_work_run":payload,"supporting_only":True,
                "citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"]} for i in inputs[:20]]}
    try:
        if not validate_current_context(context):
            raise ValueError("Configure Engineering context before preparing an IFC quantity report.")
        if global_db is None:
            raise ValueError("No canonical reference library is available.")
        basis,_=quantity_use_basis(context)
        task.advance("CONTEXT_RESOLVED",context=context,quantity_use_basis=basis)
        task.advance("METHOD_SELECTED",method={"formula_id":formula,"policy":"SINGLE_DIRECT_RECTANGULAR_SOLID_NO_DECLARED_OPENINGS" if geometry else "DIRECT_AUTHORED_QUANTITY_ONLY"})
        ref=_method_reference(db,global_db,project_id)
        references.append(ref)
        method={"standard_id":ref["standard_id"],"path":ref["path"]}
        roles.update(resolve_reference_roles(db,global_db,project_id,governing_reference=governing_reference or method,method_reference=method,allow_same_source=governing_reference is None))
        result,bound_inputs=_bound_report(db,project_id,m,geometry)
        inputs.extend(bound_inputs)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,reference=ref,reference_roles=roles,
                     method_authority="BOUND_REVIEW_ONLY",authority_holds=[hold_note])
        task.advance("EXECUTING")
        values=audit_geometry_products(task,inputs,results) if geometry else [i["normalized_value"] for i in inputs]
        response=task.execute("calculator.local",{"operation":"sum","inputs":values})
        results.append(response)
        calculated=response["tool_response"]["result"]
        equal=close_arithmetic(calculated["computed_result"],result["computed_result"]) if geometry else Decimal(calculated["computed_result"])==Decimal(result["computed_result"])
        if not equal or calculated["can_govern_truth"] is not False:
            raise ValueError("Independent IFC quantity sum check failed.")
        if get_engineering_context(db,project_id)!=context or _method_reference(db,global_db,project_id)!=ref:
            raise ValueError("Engineering context or adopted method changed during review.")
        task.advance("CHECKED",checks=[{"check":"source_units_and_complete_exact_class","status":"PASS"},
                                       {"check":"independent_sum","status":"PASS","computed":result["computed_result"]},
                                       {"check":"geometry_independent_measurement","status":"RECTANGULAR_EXTRUSION_ONLY" if geometry else "NOT_PERFORMED"}])
        return finish("PROPOSED","Calculated solid volume schedule recorded for stage review." if geometry else "Authored IFC quantity schedule recorded for stage review.",result)
    except (ValueError,OSError,KeyError,TypeError,ArithmeticError,RuntimeError,ImportError) as exc:
        from src.application.services.engineering_request import EngineeringWorkCancelled
        if isinstance(exc,EngineeringWorkCancelled):raise
        return finish("HOLD",str(exc))


def validate_saved_ifc_quantity_report(db,global_db,project_id,query,work):
    from src.application.services.engineering_context import get_engineering_context
    from src.application.services.procedure_catalog import resolve_reference_roles
    m,geometry=_report_route(query)
    from src.application.services.ifc_geometry_review import FORMULA as GEOMETRY_FORMULA
    if not m or work.get("formula_id")!=(GEOMETRY_FORMULA if geometry else FORMULA) or work.get("can_govern_truth") is not False:
        raise ValueError("Invalid saved native authored IFC quantity request.")
    if get_engineering_context(db,project_id)!=work["engineering_context"]:
        raise ValueError("Engineering context changed.")
    ref=_method_reference(db,global_db,project_id)
    method={"standard_id":ref["standard_id"],"path":ref["path"]}
    previous=work["reference_roles"]["governing"]
    governing=None if previous.get("state")=="HOLD_NOT_SELECTED" else (previous.get("governing_selection") or {"standard_id":previous["standard_id"],"path":previous["locator"]})
    roles=resolve_reference_roles(db,global_db,project_id,governing_reference=governing,method_reference=method,allow_same_source=governing is None or governing==method)
    # Historical method-only drafts remain review-only; reverify exact method
    # and source without promoting the previous implicit role to authority.
    saved=work["reference_roles"]
    if governing==method and previous==roles["method"]:saved={**saved,"governing":roles["governing"]}
    if work["references"]!=[ref] or saved!=roles:
        raise ValueError("Adopted IFC quantity method or source changed.")
    result,inputs=_bound_report(db,project_id,m,geometry)
    if work["inputs"]!=inputs or work["result"]!=result:
        raise ValueError("Saved IFC quantity schedule differs from independently recomputed source.")
    return True
