"""Application-owned review authority; source truth and engineering inference never merge."""
def classify_output(work,envelope,state,classification,holds):
    context=work.get("engineering_context") or envelope.get("context") or {}
    stage=context.get("stage")
    category="UNRESOLVED" if state!="PROPOSED" else (
        "PROVISIONAL_CALCULATION" if classification in ("PROVISIONAL_CALCULATION","IFC_RECTANGULAR_SOLID_REVIEW_ONLY") else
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
