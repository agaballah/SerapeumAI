"""Shared source/method separation for every mounted engineering request.

Binding a source never proves that a general published method has been fully
implemented or that its applicability was independently certified.
"""
from src.application.services.procedure_catalog import PROCEDURES,POLICY_TARGETS,status,_sha,_contract,get_engineering_context

def capture(db,global_db,project_id,journey,method_descriptor,route_authority):
    ctx=get_engineering_context(db,project_id)
    targets=[journey,*POLICY_TARGETS] if journey in PROCEDURES else list(POLICY_TARGETS)
    sources={}
    for target in targets:
        actual=status(db,global_db,project_id,target,include_policies=False)
        record=actual.get("binding")
        source=(record or {}).get("source") or {}
        sources[target]={"state":actual["state"],"holds":actual["holds"],
            "binding_id":(record or {}).get("binding_id"),
            "identity":{k:source[k] for k in ("standard_id","code","edition","publisher","region","source_sha256","file_version_id","locator","clause_sha256") if k in source}}
    bound=journey in PROCEDURES and all(v["state"]=="BOUND_REVIEW_ONLY" for v in sources.values())
    return {"schema":"engineering-method-basis/v1","journey":journey,"internal_template_sha256":_sha(_contract(journey,ctx)) if journey in PROCEDURES else None,
            "actual_bounded_method":method_descriptor,"route_authority":route_authority,
            "selection_state":"EXACT_SOURCES_BOUND_REVIEW_ONLY" if bound else "SOURCES_UNBOUND_OR_STALE",
            "selected_sources":sources,"general_professional_method_compliance":"NOT_ESTABLISHED",
            "decision_authority":"HUMAN_ENGINEER","can_govern_truth":False}

def verify(db,global_db,project_id,envelope):
    old=envelope.get("method_execution_basis")
    selected=envelope.get("method_selection_authority")
    if envelope.get("contract_version") in (2,3) and any(t.get("stage")=="EVIDENCE_BOUND" for t in envelope.get("transitions",[])) and (old is None or selected is None):
        raise ValueError("Required method-selection or execution authority receipt is missing; regenerate.")
    if old is None:return # legacy records and earlier held requests retain their original gates
    if selected is not None and selected!={k:old.get(k) for k in ("internal_template_sha256","selection_state","selected_sources")}:
        raise ValueError("Recorded source authority differs from the method selected at request start; regenerate.")
    now=capture(db,global_db,project_id,envelope["journey"],envelope.get("method"),envelope.get("method_authority"))
    if old!=now:raise ValueError("Review method changed: current professional method basis or exact selected source differs; regenerate.")
