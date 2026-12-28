"""Application-owned review authority; source truth and engineering inference never merge."""
def classify_output(work,envelope,state,classification,holds):
    context=work.get("engineering_context") or envelope.get("context") or {}
    stage=context.get("stage")
    category="UNRESOLVED" if state!="PROPOSED" else (
        "PROVISIONAL_CALCULATION" if classification in ("PROVISIONAL_CALCULATION","IFC_RECTANGULAR_SOLID_REVIEW_ONLY","IFC_SPACE_PROFILE_DRAFT_ONLY") else
        "PROVISIONAL_ESTIMATE" if classification=="PROVISIONAL_ESTIMATE_REVIEW_ONLY" else
        "SOURCE_RECORDED_QUANTITY" if classification=="AUTHORED_QUANTITY_REVIEW_ONLY" else
        "UNISSUED_DRAFT" if classification=="SITE_DRAFT_REVIEW_ONLY" else "SOURCE_EVIDENCE_REVIEW")
    stage_use={
        "TENDER":"Provisional tender review; not an adopted price, final estimate or certified quantity.",
        "DESIGN":"Design-stage check; not an approved design or design certification.",
        "CONSTRUCTION":"Review the current issued evidence; not an instruction to construct.",
        "OPERATIONS_MAINTENANCE":"Review current asset evidence; not an instruction to operate or maintain equipment."
    }.get(stage,"Project role/stage must be confirmed before engineering use.")
    recorded=work.get("assumptions") or (work.get("result") or {}).get("assumptions") or []
    assumptions=[str(x) for x in recorded] if isinstance(recorded,(list,tuple)) else [str(recorded)]
    scope=work.get("geometry_basis") or {}
    if scope.get("shape"):assumptions.append("Exact item-coded outline is the proposed measurement boundary; coverage and gross/net scope require engineer review.")
    if any(r.get("input_kind")=="DRAWING_MEASUREMENT" for r in work.get("inputs",[])):
        assumptions.append("Engineer-selected adjacent drawing sides form the proposed rectangle; verify scope and gross/net applicability.")
    if classification=="IFC_RECTANGULAR_SOLID_REVIEW_ONLY":
        assumptions.append("Represented rectangular solids only; no net, material or overlap certification.")
    if work.get("batch_review") is not None:
        assumptions.append("Only individually qualified item-coded outlines were calculated; held rows are not zero quantities.")
    stage_use_category={"TENDER":"TENDER_ESTIMATE_INPUT_ONLY","DESIGN":"DESIGN_REVIEW_NOT_DESIGN_RESULT",
                        "CONSTRUCTION":"CONSTRUCTION_REVIEW_NOT_EXECUTION","OPERATIONS_MAINTENANCE":"ASSET_REVIEW_NOT_OPERATION"}.get(stage,"UNRESOLVED_STAGE")
    return {"category":category,"stage_use_category":stage_use_category,"workflow_classification":classification,"source_basis":"ARCHIVED_SOURCE_EVIDENCE_NOT_CERTIFIED_FACTS",
            "stage":stage,"stage_use":stage_use,"quantity_use_basis":work.get("quantity_use_basis") or envelope.get("quantity_use_basis"),
            "assumptions":list(dict.fromkeys(assumptions)),"unresolved":list(holds),"can_govern_truth":False,
            "partial_categories":["PROVISIONAL_CALCULATION","UNRESOLVED"] if state=="HOLD" and work.get("batch_review") else [],
            "model_output_is_authority":False}


def classify_mounted_answer(result,context):
    """Explicit category for direct observations and mixed evidence, never a blanket certification."""
    lanes=result.get("source_lanes") or {}
    mode=result.get("mode")
    if mode in ("refused","error"):
        kind="UNRESOLVED"
    elif mode=="informational":
        kind="INFORMATIONAL"
    elif result.get("ifc_quantity_review"):
        kind="SOURCE_RECORDED_QUANTITY"
    elif result.get("ifc_solid_review") or result.get("cad_edge_review"):
        kind="PROVISIONAL_CALCULATION"
    elif lanes.get("trusted_facts"):
        kind="MIXED_EVIDENCE_REVIEW" if any(lanes.get(k) for k in ("extracted_evidence","linked_support","ai_analysis_support","ai_generated_synthesis")) else "VERIFIED_FACTS_LANE"
    elif lanes or result.get("supporting_only") or result.get("citations"):
        kind="SOURCE_EVIDENCE_REVIEW"
    else:return None
    state="HOLD" if kind=="UNRESOLVED" else "PROPOSED"
    authority=classify_output({"engineering_context":context},{},state,kind,[])
    authority["category"]=kind
    authority["source_lanes"]=dict(lanes)
    authority["source_basis"]="CLASSIFIED_SOURCE_LANES" if lanes else "DIRECT_REVIEW_NOT_CERTIFIED"
    if lanes.get("ai_generated_synthesis") or lanes.get("ai_analysis_support"):
        authority["assumptions"].append("Model interpretation is non-governing; do not treat it as an evidenced fact.")
    if result.get("ifc_solid_review"):authority["assumptions"].append("Represented solids only; no certified net, overlap or material quantity.")
    if result.get("cad_edge_review"):authority["assumptions"].append("Parallel edges are geometric candidates, not confirmed engineering elements.")
    return authority
