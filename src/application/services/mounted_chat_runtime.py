from __future__ import annotations

from typing import Any, Dict
from types import SimpleNamespace

from src.application.services.cad_chat_service import (
    answer_cad_question,
    is_cad_intent,
)


def capture_mounted_controller(controller: Any):
    """Capture the same live mount for chat and Inspector workflows.

    MainApp's readiness is a method, not a workspace_chat_mode attribute.
    A panel passing MainApp directly must not bypass the chat intake gate.
    Already captured callers/test fixtures retain their explicit contract.
    """
    mode=getattr(controller,"project_chat_mode",None)
    if not callable(mode):return controller
    intake=getattr(controller,"_last_intake_result",None) or {}
    return SimpleNamespace(active_project_id=getattr(controller,"active_project_id",None),
        db=getattr(controller,"db",None),global_db=getattr(controller,"global_db",None),
        orchestrator=getattr(controller,"orchestrator",None),job_manager=getattr(controller,"job_manager",None),
        project_root=getattr(controller,"project_root",None),intake_observed_paths=tuple(intake.get("inventory",())),
        intake_inventory=dict(intake.get("inventory",{})),intake_enumerated=bool(intake.get("enumerated",False)),
        initially_chat_ready=bool(getattr(controller,"_initial_chat_ready",False)),workspace_chat_mode=mode())


def is_engineering_chat_query(query: str) -> bool:
    from src.application.services.engineering_document_workflow import revision_intent,requirement_intent
    from src.application.services.engineering_boq_workflow import boq_intent
    from src.application.services.engineering_schedule_workflow import schedule_revision_intent,schedule_current_intent
    from src.application.services.engineering_quantity_workflow import calculation_intent
    from src.application.services.engineering_dossier import saved_review_export_intent
    from src.application.services.engineering_scope_workflow import scope_report_intent
    from src.application.services.engineering_site_draft_workflow import site_draft_intent
    from src.application.services.ifc_quantity_review import is_ifc_report_request
    from src.application.services.task_interpretation import potential_alias,model_candidate_intent,bounded_review_alias_intent,drawing_scenario_intent,payment_scenario_intent,bid_chain_scenario_intent,programme_scenario_intent,site_scenario_intent,door_workgroup_scenario_intent
    from src.application.services.earthwork_review_skill import intent as earthwork_intent
    from src.application.services.bid_addendum_review import addendum_intent
    from src.application.services.schedule_print_review import intent as printed_programme_intent
    from src.application.services.cobie_space_review import intent as cobie_space_intent
    from src.application.services.related_evidence_review import intent as related_intent
    from src.application.services.payment_basis_review import intent as payment_intent
    from src.application.services.structured_register_review import intent as register_intent
    from src.application.services.tender_schedule_reconciliation import intent as tender_schedule_intent
    from src.application.services.roadway_boq_review import intent as roadway_boq_intent
    from src.application.services.estimate_basis_review import intent as estimate_intent
    if tender_schedule_intent(query) or roadway_boq_intent(query) or estimate_intent(query):return True
    if related_intent(query) or payment_intent(query) or register_intent(query) or drawing_scenario_intent(query) or payment_scenario_intent(query) or bid_chain_scenario_intent(query) or programme_scenario_intent(query) or site_scenario_intent(query) or door_workgroup_scenario_intent(query):return True
    if earthwork_intent(query) or addendum_intent(query) or printed_programme_intent(query) or cobie_space_intent(query):return True
    if is_ifc_report_request(query) or potential_alias(query) or model_candidate_intent(query) or bounded_review_alias_intent(query):return True
    return any(test(query) for test in (revision_intent,requirement_intent,boq_intent,schedule_revision_intent,schedule_current_intent,calculation_intent,saved_review_export_intent,scope_report_intent,site_draft_intent))

def _run_mounted_chat_query(controller: Any, query: str, *, cancel=None, progress=None, governing_reference=None,drawing_inputs=None) -> Dict[str, Any]:
    """
    Canonical mounted Expert Chat runtime path.

    Rules:
    - uses the active project only
    - ignores informational imported-date selectors / snapshot widgets
    - calls the orchestrator's sourced multi-lane answer path directly
    - routes CAD-shaped questions (layers / annotations / blocks /
      dimensions / entity counts on a layer) to a deterministic
      project-scoped CAD answer service
    - returns the orchestrator result unchanged apart from a minimal shape fallback
    """
    project_id = getattr(controller, "active_project_id", None)
    db = getattr(controller, "db", None)

    from src.application.services.engineering_dossier import saved_review_export_intent,export_latest_review_from_chat
    if saved_review_export_intent(query):
        if cancel is not None and cancel.is_set():
            return {"answer":"Export cancelled.","mode":"refused","citations":[]}
        return export_latest_review_from_chat(db,getattr(controller,"global_db",None),project_id,query)

    project_root = getattr(controller, "project_root", None)
    scoped_paths=[];scoped_references=[]
    if query.strip().casefold().rstrip("!.") in {"hi", "hello", "hey", "مرحبا", "أهلا", "السلام عليكم"}:
        return {"answer": ("Hello. I can help you review project files, compare revisions, check requirements or calculate quantities. What would you like to work on?"
                           if project_id else "Hello. Open a project folder to get started."),
                "citations": [], "support_facts": [], "mode": "informational",
                "compliance_status": "WORKSPACE_GUIDANCE"}
    if project_id and db is not None and project_root:
        from src.application.services.request_source_readiness import explicit_project_source_hold,selected_reference_source_paths
        scope_global=getattr(controller,"global_db",None) or getattr(getattr(controller,"orchestrator",None),"global_db",None)
        reference_sources=selected_reference_source_paths(db,scope_global,project_id)
        from src.application.services.raster_observation_review import COMMAND as OCR_REVIEW_COMMAND
        ocr_review=OCR_REVIEW_COMMAND.fullmatch(query) if drawing_inputs is None else None
        from src.application.services.bid_addendum_review import addendum_intent
        from src.application.services.engineering_schedule_workflow import schedule_current_intent,schedule_revision_intent
        from src.application.services.earthwork_review_skill import intent as earthwork_intent
        from src.application.services.schedule_print_review import intent as printed_programme_intent
        from src.application.services.cobie_space_review import intent as cobie_space_intent
        from src.application.services.engineering_document_workflow import explicit_revision_pair
        from src.application.services.structured_register_review import intent as register_intent,AUTHORED_COMMAND as AUTHORED_REGISTER
        paired_revision=drawing_inputs is None and bool(explicit_revision_pair(query) or register_intent(query))
        from src.application.services.requirement_limit_review import intent as limit_intent
        selected_limit=drawing_inputs is None and limit_intent(query)
        from src.application.services.drawing_view_review import KIND as VIEW_CHAIN_KIND
        from src.application.services.drawing_schedule_review import KIND as DRAWING_SCHEDULE_KIND
        selected_schedule=isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==DRAWING_SCHEDULE_KIND
        from src.application.services.door_workgroup_review import KIND as DOOR_WORKGROUP_KIND
        selected_workgroup=isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==DOOR_WORKGROUP_KIND
        from src.application.services.tender_schedule_reconciliation import KIND as TENDER_KIND,BASIS as TENDER_BASIS
        from src.application.services.task_interpretation import current_interpretation
        from src.application.services.roadway_boq_review import KIND as ROADWAY_KIND,BASIS as ROADWAY_BASIS
        from src.application.services.partial_tender_review import KIND as PARTIAL_TENDER_KIND,BASIS as PARTIAL_TENDER_BASIS
        selected_tender=isinstance(drawing_inputs,dict) and (drawing_inputs.get("kind"),(current_interpretation() or {}).get("basis")) in ((TENDER_KIND,TENDER_BASIS),(ROADWAY_KIND,ROADWAY_BASIS),(PARTIAL_TENDER_KIND,PARTIAL_TENDER_BASIS))
        selected_view_chain=isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==VIEW_CHAIN_KIND
        from src.application.services.linked_evidence_review import KIND as LINKED_KIND
        selected_linked=isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==LINKED_KIND
        from src.application.services.raster_dimension_review import KIND as RASTER_CHAIN_KIND,dimension_chain_intent
        selected_raster_chain=(drawing_inputs is None and dimension_chain_intent(query)) or (isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==RASTER_CHAIN_KIND)
        from src.application.services.engineering_site_draft_workflow import selected_native_site_draft_intent
        selected_site=drawing_inputs is None and selected_native_site_draft_intent(query)
        from src.application.services.authoritative_schedule_skill import selected_logic_method
        selected_xer_logic=drawing_inputs is None and schedule_current_intent(query) and selected_logic_method(db,scope_global,project_id)
        selected_xer_revision=drawing_inputs is None and schedule_revision_intent(query) and ".xer" in query.casefold()
        reason = explicit_project_source_hold(
            db, project_id, project_root, query, getattr(controller, "intake_observed_paths", ()), resolved_paths=scoped_paths,
            reference_sources=reference_sources,resolved_reference_paths=scoped_references,
            allow_partial_pdf_review=bool(ocr_review and ocr_review[2].casefold().endswith(".pdf")),
            allow_partial_schedule_review=drawing_inputs is None and (schedule_current_intent(query) or schedule_revision_intent(query) or printed_programme_intent(query)),
            allow_partial_workbook_review=drawing_inputs is None and (earthwork_intent(query) or cobie_space_intent(query) or bool(AUTHORED_REGISTER.fullmatch(query))),
            allow_partial_ifc_space_review=drawing_inputs is None and cobie_space_intent(query),
            allow_partial_bid_review=drawing_inputs is None and addendum_intent(query),
            allow_partial_positioned_pdf_review=selected_tender or selected_linked or selected_schedule or selected_workgroup or selected_view_chain or (drawing_inputs is None and (printed_programme_intent(query) or selected_limit or selected_site)),
            allow_partial_native_revision=paired_revision,allow_partial_xer_logic=selected_xer_logic or selected_xer_revision,allow_partial_raster_chain=selected_raster_chain
        )
        if reason:
            return {"answer": reason, "citations": [], "support_facts": [],
                    "mode": "refused", "compliance_status": "PROJECT_SOURCE_NOT_READY"}
        if getattr(controller,"workspace_chat_mode",None)=="REVIEW_ONLY":
            from src.application.services.raster_dimension_review import KIND,dimension_chain_intent
            bounded=bool(selected_site or selected_limit or paired_revision or ocr_review or earthwork_intent(query) or schedule_current_intent(query) or schedule_revision_intent(query) or addendum_intent(query) or printed_programme_intent(query) or cobie_space_intent(query))
            selected_dimension=isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==KIND
            from src.application.services.engineering_quantity_workflow import intended_formula
            selected_vector_rectangle=(isinstance(drawing_inputs,dict) and set(drawing_inputs)=={"length","width"}
                and intended_formula(query)=="rectangle_area" and all(isinstance(v,dict) and v.get("source_manifest_sha256") for v in drawing_inputs.values()))
            if not ((bounded and scoped_paths) or selected_dimension or selected_view_chain or selected_schedule or selected_workgroup or selected_tender or selected_linked or selected_vector_rectangle or dimension_chain_intent(query)):
                return {"answer":"Only partially read sources are available. Open an exact source in File Inspector or request a supported source-specific review. General project answers and quantities are held until a usable source has been read.",
                        "citations":[],"support_facts":[],"mode":"refused","compliance_status":"PROJECT_REVIEW_ONLY"}

    if project_id and db is not None:
        from src.application.services.roadway_boq_review import KIND as ROADWAY_KIND,run as run_roadway
        if isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==ROADWAY_KIND:
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):return run_roadway(db,getattr(controller,"global_db",None),project_id,query,drawing_inputs)
            except EngineeringWorkCancelled as exc:return {"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
        from src.application.services.partial_tender_review import KIND as PARTIAL_TENDER_KIND,run as run_partial_tender
        if isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==PARTIAL_TENDER_KIND:
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):return run_partial_tender(db,getattr(controller,"global_db",None),project_id,query,drawing_inputs)
            except EngineeringWorkCancelled as exc:return {"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
        from src.application.services.tender_schedule_reconciliation import KIND as TENDER_KIND,run as run_tender
        if isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==TENDER_KIND:
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):return run_tender(db,getattr(controller,"global_db",None),project_id,query,drawing_inputs)
            except EngineeringWorkCancelled as exc:return {"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
        from src.application.services.linked_evidence_review import KIND as LINKED_KIND,run_review as run_linked
        if isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==LINKED_KIND:
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_linked(db,getattr(controller,"global_db",None),project_id,query,drawing_inputs)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"mode":"refused","engineering_work_run":exc.payload}
        from src.application.services.door_workgroup_review import KIND as DOOR_WORKGROUP_KIND,run_review as run_door_workgroup
        if isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==DOOR_WORKGROUP_KIND:
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            from src.application.services.task_interpretation import current_interpretation
            if (current_interpretation() or {}).get("basis")!="MODEL_SELECTED_APPROVED_DOOR_WORKGROUP_SCENARIO":
                return {"answer":"Select the approved door workgroup scenario and exact source first.","mode":"refused","citations":[]}
            try:
                with engineering_control(cancel,progress):return run_door_workgroup(db,getattr(controller,"global_db",None),project_id,query,drawing_inputs)
            except EngineeringWorkCancelled as exc:return {"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
        from src.application.services.drawing_schedule_review import KIND as DRAWING_SCHEDULE_KIND,run_review as run_schedule
        if isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==DRAWING_SCHEDULE_KIND:
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_schedule(db,getattr(controller,"global_db",None),project_id,query,drawing_inputs)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        from src.application.services.drawing_view_review import KIND as VIEW_CHAIN_KIND,run_review as run_view_chain
        if isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==VIEW_CHAIN_KIND:
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_view_chain(db,getattr(controller,"global_db",None),project_id,query,drawing_inputs)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        from src.application.services.raster_dimension_review import KIND,dimension_chain_intent,run_review
        if isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==KIND:
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_review(db,getattr(controller,"global_db",None),project_id,query,drawing_inputs)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        if drawing_inputs is None and dimension_chain_intent(query):
            return {"answer":"Open the scanned drawing in File Inspector → Original Source → Check written dimension chain. Select the overall label and each segment, inspect the crops and confirm the same extent; then I can calculate the difference without guessing unreadable numbers.",
                    "mode":"refused","citations":[],"supporting_only":True,"compliance_status":"SOURCE_SELECTION_REQUIRED"}
    if project_id and db is not None and drawing_inputs is None:
        from src.application.services.requirement_limit_review import intent as limit_intent,run as run_limit
        if limit_intent(query):
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_limit(db,getattr(controller,"global_db",None),project_id,query,governing_reference=governing_reference)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        from src.application.services.structured_register_review import intent as register_intent,run as run_register
        if register_intent(query):
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_register(db,getattr(controller,"global_db",None),project_id,query)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"supporting_only":True,"mode":"refused","citations":[],"engineering_work_run":exc.payload}
        from src.application.services.engineering_document_workflow import explicit_revision_pair,run_revision_workflow
        if explicit_revision_pair(query):
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_revision_workflow(db,getattr(controller,"global_db",None),project_id,query)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        from src.application.services.cobie_space_review import intent as cobie_space_intent,run as run_cobie
        if cobie_space_intent(query):
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_cobie(db,getattr(controller,"global_db",None),project_id,query)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        from src.application.services.schedule_print_review import intent as printed_programme_intent,run as run_printed_programme
        if printed_programme_intent(query):
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_printed_programme(db,getattr(controller,"global_db",None),project_id,query)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        from src.application.services.earthwork_review_skill import intent as earthwork_intent,run as run_earthwork
        if earthwork_intent(query):
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_earthwork(db,getattr(controller,"global_db",None),project_id,query,governing_reference=governing_reference)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        from src.application.services.bid_addendum_review import addendum_intent,run_bid_addendum_review
        if addendum_intent(query):
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_bid_addendum_review(db,getattr(controller,"global_db",None),project_id,query)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        from src.application.services.raster_observation_review import answer_raster_review_command
        raster = answer_raster_review_command(db,project_id,query)
        if raster is not None:
            return raster
        from src.application.services.cad_parallel_review import answer_cad_edge_command
        edge_answer=answer_cad_edge_command(db,project_id,query)
        if edge_answer is not None:
            return edge_answer
        from src.application.services.ifc_quantity_review import answer_ifc_quantity_command,is_ifc_report_request,prepare_ifc_quantity_report
        if is_ifc_report_request(query):
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return prepare_ifc_quantity_report(db,getattr(controller,"global_db",None),project_id,query,governing_reference=governing_reference)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"supporting_only":True,"mode":"refused","engineering_work_run":exc.payload}
        ifc_answer=answer_ifc_quantity_command(db,project_id,query)
        if ifc_answer is not None:
            return ifc_answer
        from src.application.services.ifc_geometry_review import answer_ifc_solid_volume_command
        geometry_answer=answer_ifc_solid_volume_command(db,project_id,query)
        if geometry_answer is not None:
            return geometry_answer

    engineering_request = drawing_inputs is not None or is_engineering_chat_query(query)
    if project_id and db is not None and project_root and engineering_request:
        from src.application.services.engineering_context import get_engineering_context, validate_current_context
        context = get_engineering_context(db, project_id)
        if not validate_current_context(context):
            return {"answer": "Set Project Context: role, discipline, stage and substage before starting engineering work.",
                    "citations": [], "support_facts": [], "mode": "refused",
                    "compliance_status": "ENGINEERING_CONTEXT_REQUIRED"}

    # ── CAD intent shortcut (Iter-4 desktop wiring) ─────────────────
    # CAD questions are answered deterministically from project
    # `cad_*` tables; we never invent structural facts in the LLM.
    if not engineering_request and is_cad_intent(query) and project_id and db is not None:
        from src.application.services.fact_source_review import answer_project_assertions
        relevant=answer_project_assertions(db,project_id,query)
        if relevant is not None:
            return relevant
        result = answer_cad_question(db, project_id, query,source_paths=scoped_paths)
        if isinstance(result, dict) and result.get("answer"):
            return result

    orchestrator = getattr(controller, "orchestrator", None)
    if not orchestrator:
        return {
            "answer": "Expert Brain not initialized for this project.",
            "citations": [],
            "support_facts": [],
            "mode": "error",
            "compliance_status": "ORCHESTRATOR_UNAVAILABLE",
        }

    if not project_id:
        return {
            "answer": "No active project is loaded for this chat.",
            "citations": [],
            "support_facts": [],
            "mode": "error",
            "compliance_status": "PROJECT_UNAVAILABLE",
        }

    # Mounted imported-date selector is informational only by contract.
    # Do not pass snapshot-like UI state into the mounted sourced answer path.
    job_manager = getattr(controller, "job_manager", None)
    from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
    def answer():
        args = {"query": query, "project_id": project_id, "snapshot_id": None}
        if governing_reference is not None:
            args["governing_reference"] = governing_reference
        if drawing_inputs is not None:
            args["drawing_inputs"] = drawing_inputs
        from src.application.services.request_source_readiness import explicit_source_scope
        with explicit_source_scope(scoped_paths,scoped_references):
            return orchestrator.answer_question(**args)
    try:
        with engineering_control(cancel,progress):
            if job_manager and hasattr(job_manager, "interactive_session"):
                with job_manager.interactive_session():
                    result=answer()
            else:
                result=answer()
    except EngineeringWorkCancelled as exc:
        result={"answer":str(exc),"citations":[],"supporting_only":True,
                "mode":"refused","engineering_work_run":exc.payload}

    if not isinstance(result, dict):
        return {
            "answer": str(result),
            "citations": [],
            "support_facts": [],
            "mode": "answered",
            "compliance_status": "ANSWERED_WITH_PROVENANCE",
        }

    if not result.get("answer"):
        result = dict(result)
        result["answer"] = "No response from brain."
    return result


def run_mounted_chat_query(controller: Any, query: str, *, cancel=None, progress=None, governing_reference=None,drawing_inputs=None,selected_paths=None,inspector_selection=None,focus=None) -> Dict[str, Any]:
    # Protect the complete interactive sequence, including approved model
    # selection, protected reader and deterministic engineering tool calls.
    # The existing JobManager counter is re-entrant for the inner RAG path.
    from contextlib import nullcontext
    mounted=capture_mounted_controller(controller)
    manager=getattr(mounted,"job_manager",None)
    phase=manager.interactive_session() if manager is not None and hasattr(manager,"interactive_session") else nullcontext()
    with phase:
        if focus is not None:
            return _run_directory_focus_query(mounted,query,focus,cancel=cancel,conflicting=bool(selected_paths or inspector_selection is not None or drawing_inputs is not None))
        return _run_mounted_chat_query_impl(mounted,query,cancel=cancel,progress=progress,governing_reference=governing_reference,
             drawing_inputs=drawing_inputs,selected_paths=selected_paths,inspector_selection=inspector_selection)

def _run_directory_focus_query(controller,query,focus,*,cancel=None,conflicting=False):
    import re
    from src.application.services.directory_focus import discover_focus_evidence,verify_focus
    from src.application.services.project_readiness import read_intake_readiness,workspace_chat_mode
    def refused(status,answer):
        return {"answer":answer,"mode":"refused","compliance_status":status,"citations":[],"can_govern_truth":False}
    if conflicting:return refused("FOCUS_CONFLICT","Use one focus or one exact review selection, not both.")
    db=getattr(controller,"db",None);pid=getattr(controller,"active_project_id",None);root=getattr(controller,"project_root",None)
    try:
        if db is None or not pid or not root:raise ValueError("No project mounted")
        verify_focus(db,pid,root,focus)
        inventory=getattr(controller,"intake_inventory",None)
        mode=getattr(controller,"workspace_chat_mode",None)
        if isinstance(inventory,dict):
            mode=workspace_chat_mode(read_intake_readiness(db,pid,inventory,enumerated=bool(getattr(controller,"intake_enumerated",False))),bool(getattr(controller,"initially_chat_ready",False)))
        if mode=="WAITING":return refused("PROJECT_INTAKE_WAITING","Wait for initial project intake.")
        match=re.fullmatch(r"(?:find|show) (?:source )?evidence (?:for|about) (.+)",query.strip(),re.I)
        if not match:return refused("FOCUS_WORKFLOW_UNQUALIFIED","This focus currently qualifies source candidate discovery only; the requested engineering workflow is not qualified.")
        if cancel and cancel.is_set():raise ValueError("Cancelled")
        result=discover_focus_evidence(db,pid,root,focus,match.group(1),global_db=getattr(controller,"global_db",None))
        if cancel and cancel.is_set():raise ValueError("Cancelled")
        citations=[dict(r,lane=lane,supporting_only=True) for lane,rows in (("FOCUS",result["selected"]),("RELATED_CANDIDATE",result["related_candidates"]),("PINNED_REFERENCE_CANDIDATE",result["pinned_reference_candidates"])) for r in rows]
        return {"answer":f"Found {len(result['selected'])} focused and {len(result['related_candidates'])} related project candidates; not complete engineering review.","mode":"answered","compliance_status":"FOCUS_CANDIDATE_DISCOVERY_ONLY","citations":citations,"focus_evidence":result,"can_govern_truth":False}
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as exc:
        return refused("FOCUS_NOT_CURRENT",str(exc))


def _run_mounted_chat_query_impl(controller: Any, query: str, *, cancel=None, progress=None, governing_reference=None,drawing_inputs=None,selected_paths=None,inspector_selection=None) -> Dict[str, Any]:
    """Record the actual mounted request without persisting the query or response."""
    import time,uuid
    from src.infra.telemetry.trial_events import try_record_event
    controller=capture_mounted_controller(controller)
    project=getattr(controller,"active_project_id",None)
    db=getattr(controller,"db",None)
    request_id=uuid.uuid4().hex
    started=time.monotonic()
    if project and db:
        try_record_event(db,project,"chat","started",request_id=request_id)
    try:
        # The UI snapshot can pre-date a newly queued fact job. Re-read the
        # same inventoried current source/run state in the request thread.
        inventory=getattr(controller,"intake_inventory",None)
        if isinstance(inventory,dict) and project and db is not None and getattr(controller,"project_root",None):
            from src.application.services.project_readiness import read_intake_readiness,workspace_chat_mode
            current=read_intake_readiness(db,project,inventory,enumerated=bool(getattr(controller,"intake_enumerated",False)))
            controller.workspace_chat_mode=workspace_chat_mode(current,bool(getattr(controller,"initially_chat_ready",False)))
            unresolved={"PENDING","RUNNING","DEFERRED","FAILED","CANCELLED","MISSING_OR_STALE","SOURCE_DISPOSITION_HOLD","SOURCE_RECOVERY_PENDING"}
            if any(s.fact_stage_status in unresolved for s in current.sources) and not selected_paths and inspector_selection is None:
                try_record_event(db,project,"chat","refused",request_id=request_id,value=time.monotonic()-started,unit="seconds")
                return {"answer":"Current project fact construction is pending or needs review. Wait for completion or select a ready source for a bounded review.","mode":"refused","compliance_status":"PROJECT_FACT_STAGE_NOT_READY","citations":[],"trial_request_id":request_id}
        if getattr(controller,"project_root",None) and getattr(controller,"workspace_chat_mode",None)=="WAITING":
            if project and db:try_record_event(db,project,"chat","refused",request_id=request_id,value=time.monotonic()-started,unit="seconds")
            return {"answer":"Wait for the initial project intake to finish or review file status. Engineering tasks are not ready yet.","mode":"refused","compliance_status":"PROJECT_INTAKE_WAITING","citations":[],"trial_request_id":request_id}
        if inspector_selection is not None:
            from src.application.services.inspector_selection_handoff import select
            from src.application.services.task_interpretation import interpretation_context
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            if selected_paths or drawing_inputs is not None:
                return {"answer":"Choose either selected files or one exact Inspector review selection, not both.","mode":"refused","citations":[],"compliance_status":"CONSEQUENTIAL_CLARIFICATION_REQUIRED","trial_request_id":request_id}
            receipt=select(db,project,getattr(controller,"project_root",None),query,getattr(getattr(controller,"orchestrator",None),"llm",None),inspector_selection)
            if receipt["status"]!="RESOLVED":
                result={"answer":receipt["answer"],"mode":"refused","citations":[],"compliance_status":"CONSEQUENTIAL_CLARIFICATION_REQUIRED"}
            else:
                try:
                    with interpretation_context(receipt),engineering_control(cancel,progress):
                        result=_run_mounted_chat_query(controller,receipt["canonical_request"],cancel=cancel,progress=progress,governing_reference=governing_reference,drawing_inputs=receipt["inspector_selection"]["drawing_inputs"])
                    work=result.get("engineering_work_run") or {}
                    if work.get("state")=="PROPOSED" and not result.get("artifact_receipt"):
                        from src.application.services.engineering_dossier import export_engineering_dossier
                        try:result["artifact_receipt"]=export_engineering_dossier(db,getattr(controller,"global_db",None),project,work["run_id"],project_output="Working")
                        except (ValueError,OSError,TypeError,KeyError,ImportError) as exc:result["answer"]+=" Draft export held: "+str(exc)
                except EngineeringWorkCancelled as exc:result={"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
                except (ValueError,OSError,TypeError,KeyError,RuntimeError) as exc:result={"answer":"Selected Inspector review held: "+str(exc),"mode":"refused","citations":[]}
            result["task_interpretation"]=receipt
            if result.get("engineering_work_run",{}).get("output_classification"):result["output_classification"]=result["engineering_work_run"]["output_classification"]
            if project and db:try_record_event(db,project,"chat",result.get("mode","refused"),request_id=request_id,value=time.monotonic()-started,unit="seconds")
            return {**result,"trial_request_id":request_id}
        if selected_paths:
            from src.application.services.selected_source_workflow import select,RELATED,SHEET,RECOVERED_SHEET,NATIVE_REINSPECTION,SHX_SOURCE,RASTER_REVIEW,EMBEDDED_RASTER_REVIEW,RENDER_COMMAND_REVIEW,WORKBOOK_DEFINITION_REVIEW,PICTURE_CUSTODY_REVIEW,DISTRIBUTION,SPACE_TAKEOFF,MATERIAL_ASSIGNMENT,XER_INVENTORY
            from src.application.services.task_interpretation import interpretation_context
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            receipt=select(db,getattr(controller,"global_db",None),project,getattr(controller,"project_root",None),query,selected_paths,getattr(getattr(controller,"orchestrator",None),"llm",None))
            if receipt["status"]!="RESOLVED" or drawing_inputs is not None:
                result={"answer":receipt.get("answer","Choose either exact source attachments or the Inspector's selected geometry, not both."),"mode":"refused","citations":[],"compliance_status":"CONSEQUENTIAL_CLARIFICATION_REQUIRED"}
            else:
                try:
                    with interpretation_context(receipt),engineering_control(cancel,progress):
                        if receipt.get("scenario_id")==RELATED:
                            from src.application.services.related_evidence_review import answer
                            result=answer(db,project,receipt["canonical_request"],getattr(controller,"global_db",None),source_ids=receipt["selection"]["file_version_ids"])
                        elif receipt.get("scenario_id")=="SELECTED_AUTHORED_REGISTER":
                            # A partial workbook can contain exact source-bound
                            # authored register fields; no blanket source-readiness waiver.
                            from src.application.services.structured_register_review import review_authored_register
                            result=review_authored_register(db,project,receipt["canonical_request"],selected_version=receipt["selection"]["file_version_id"])
                        elif receipt.get("scenario_id")==SPACE_TAKEOFF:
                            from src.application.services.ifc_space_takeoff_review import run
                            selection=receipt["selection"]
                            result=run(db,getattr(controller,"global_db",None),project,receipt["canonical_request"],selection["ifc_version"],selection["workbook_version"])
                        elif receipt.get("scenario_id")==XER_INVENTORY:
                            from src.application.services.xer_source_inventory import run
                            result=run(db,getattr(controller,"global_db",None),project,receipt["canonical_request"],receipt["selection"]["file_version_id"])
                        elif receipt.get("scenario_id")==MATERIAL_ASSIGNMENT:
                            from src.application.services.ifc_material_review import run
                            result=run(db,getattr(controller,"global_db",None),project,receipt["canonical_request"],receipt["selection"]["file_version_id"])
                        elif receipt.get("scenario_id")==DISTRIBUTION:
                            from src.application.services.ifc_distribution_review import run
                            result=run(db,getattr(controller,"global_db",None),project,receipt["canonical_request"],receipt["selection"]["file_version_id"])
                        elif receipt.get("scenario_id")==PICTURE_CUSTODY_REVIEW:
                            from src.application.services.source_recovery import _source,queue_affected_native_rebuild
                            from src.application.services.office_picture_source_review import read_pictures
                            selection=receipt["selection"];vid=selection["file_version_id"]
                            ident,archive,meta=_source(db,vid)
                            v=read_pictures(db,{"file_version_id":vid,"sha256":ident["source_sha256"]},{"status":ident["extraction_status"],"run_id":ident["extraction_run_id"]},archive,meta)
                            queued=bool(selection.get("new_receipt") and queue_affected_native_rebuild(controller,vid))
                            result={"answer":f"Native embedded picture custody: {v['status']}; {sum(x['kind']=='PICTURE' for x in v['records'])} occurrences and {sum(x['kind']=='MEDIA' for x in v['records'])} archived media identities. Visual content and engineering meaning remain unverified.","mode":"refused" if v["status"]=="HOLD" else "answered","supporting_only":True,"citations":[{"source_path":ident["source_path"],"file_version_id":vid,"location":"Native Office embedded picture custody"}],"office_picture_custody":v,"can_govern_truth":False,"affected_native_fact_rebuild_queued":queued}
                        elif receipt.get("scenario_id")==WORKBOOK_DEFINITION_REVIEW:
                            from src.application.services.workbook_definition_review import view
                            selection=receipt["selection"]
                            from src.application.services.source_recovery import queue_affected_native_rebuild
                            queued=bool(selection.get("new_receipt") and queue_affected_native_rebuild(controller,selection["file_version_id"]))
                            if selection.get("recovery_status") and selection["recovery_status"]!="RAW_RECOVERY_REVIEW_ONLY":
                                result={"answer":"Approved workbook native source recovery held: "+selection["recovery_status"]+". No original formula value or definition is promoted.","mode":"refused","supporting_only":True,"citations":[],"can_govern_truth":False,"affected_native_fact_rebuild_queued":queued,"source_recovery_receipt_id":selection.get("recovery_receipt_id")}
                            else:
                                v=view(db,selection["file_version_id"],selection.get("sheet"),selection.get("cell"))
                                if v.get("exact_formula_descriptor"):
                                    f=v["exact_formula_descriptor"];text=f["formula_text"];at=f["formula_attributes"]
                                    answer=f"Original {v['sheet']}!{v['cell']} formula descriptor: "+("no authored expression (shared follower)" if text is None and at.get("t")=="shared" else repr(text))+". Saved value is unverified; expanded reader formula is separate."
                                    loc=f["part"]+" | "+v["sheet"]+"!"+v["cell"]
                                else:
                                    answer=f"Original workbook definition source: {v['receipt']['counts']}. Names, relationships, validations and native formula records are source review only, not calculated/approved values."
                                    loc="Native workbook definition source inventory"
                                result={"answer":answer,"mode":"answered","supporting_only":True,"citations":[{"source_path":v["source"]["source_path"],"file_version_id":selection["file_version_id"],"location":loc}], "workbook_definition_source":v,"can_govern_truth":False,"affected_native_fact_rebuild_queued":queued,"source_recovery_receipt_id":selection.get("recovery_receipt_id")}
                        elif receipt.get("scenario_id")==RENDER_COMMAND_REVIEW:
                            from src.application.services.pdf_render_command_review import read_current,queue_render_fact_rebuild
                            selected=receipt["selection"];v=read_current(db,selected["file_version_id"],selected["page"])
                            try:queued=queue_render_fact_rebuild(controller,v)
                            except (ValueError,OSError,RuntimeError,TypeError,KeyError):queued=False
                            counts=v["render_command_spans"]["counts"]
                            answer=f"Native PDF page {v['page']} includes {counts.get('3',0)} invisible-command and {counts.get('7',0)} clip-only characters; {counts.get('-1',0)} unresolved. These are source text, not verified visible words or facts. Painted commands are not proof of visibility."
                            excerpts="\n".join(x["literal"] for x in v["nonpainted_or_unknown"])
                            if excerpts:answer+="\n"+excerpts[:12000]
                            result={"answer":answer,"mode":"answered","supporting_only":True,"citations":[{"source_path":v["source"]["source_path"],"file_version_id":selected["file_version_id"],"location":f"Physical page {v['page']}, native rendering-command spans"}],"render_command_review":v,"visible_text_complete":False,"can_govern_truth":False,"affected_native_fact_rebuild_queued":queued}
                        elif receipt.get("scenario_id")==EMBEDDED_RASTER_REVIEW:
                            from src.application.services.embedded_raster_review import read_review,STATUSES
                            selected=receipt["selection"];rr=read_review(db,selected["file_version_id"],selected["receipt_id"]);body=rr["payload"]["body"]
                            data=body.get("result");entry=body["entry"];words=data.get("ocr_regions",{}).get("words",[]) if data else []
                            answer=(f"{len(words)} unverified primary OCR word observations from the exact embedded picture {entry['picture_key']}. No visible-text completeness or engineering facts certified." if rr["status"]!=STATUSES[2] else "Embedded image OCR review held: "+str(body.get("reason") or ((data or {}).get("ocr_regions") or {}).get("reason") or "source text/locations remain unverified"))
                            if words:answer+="\n"+data["text"][:12000]
                            result={"answer":answer,"mode":"refused" if rr["status"]==STATUSES[2] else "answered","supporting_only":True,"citations":[{"source_path":rr["payload"]["source"]["source_path"],"file_version_id":selected["file_version_id"],"location":entry["picture"]["part"]+" native picture "+entry["picture_key"]+", media "+entry["media"]["part"]}],"source_recovery_receipt_id":rr["receipt_id"],"source_recovery_status":rr["status"],"embedded_ocr_candidate":data,"can_govern_truth":False,"visible_text_complete":False}
                        elif receipt.get("scenario_id")==RASTER_REVIEW:
                            from src.application.services.source_recovery import read_independent_raster_review
                            selected=receipt["selection"];rr=read_independent_raster_review(db,selected["file_version_id"],selected["receipt_id"])
                            body=rr["payload"]["body"];result=body.get("result");candidate=result["candidate"] if result else None
                            rows=candidate["lines"] if candidate else []
                            answer=(f"{len(rows)} independent OCR candidate lines from exact original image frame {rr['page_no']}. All readings unverified; no facts, dimensions, quantities or extraction completeness certified." if candidate else "Independent OCR review held: "+str(body.get("reason")))
                            if rows:answer+="\n"+"\n".join(x["text"] for x in rows[:100])+("\nAdditional candidate lines retained in full source receipt." if len(rows)>100 else "")
                            result={"answer":answer,"mode":"answered" if candidate else "refused","supporting_only":True,"citations":[{"source_path":rr["payload"]["source"]["source_path"],"file_version_id":selected["file_version_id"],"location":f"Image frame {rr['page_no']}, independent OCR source receipt {rr['receipt_id']}"}],"source_recovery_receipt_id":rr["receipt_id"],"source_recovery_status":rr["status"],"independent_ocr_candidate":candidate,"can_govern_truth":False,"visible_text_complete":False}
                        elif receipt.get("scenario_id")==SHX_SOURCE:
                            from src.application.services.pdf_shx_source_lookup import read_current
                            from src.engine.extractors.pdfium_vector_evidence import digest
                            s=receipt["selection"];r=read_current(db,s["file_version_id"],s["page"])
                            if digest(r)!=s["primary_lookup_sha256"]:raise ValueError("Stored authored SHX source changed during lookup.")
                            records=r["records"]
                            answer=f"{len(records)} exact stored authored AutoCAD SHX annotation literals. These are original annotation comments, not verified visible drawing text, dimensions or quantities. No secondary extraction or model-created text."
                            answer+="\n"+"\n".join(f"{x['location']}: {x['literal']}" for x in records)
                            result={"answer":answer,"mode":"answered","supporting_only":True,"citations":[{"source_path":x["source_path"],"file_version_id":x["file_version_id"],"location":x["location"]} for x in records],
                                    "native_literal_records":records,"primary_source_lookup_status":r["status"],"primary_source_assessment_id":r["primary_source_assessment_id"],"secondary_reinspection":False,"visible_text_complete":False,"can_govern_truth":False}
                        elif receipt.get("scenario_id")==NATIVE_REINSPECTION:
                            from src.application.services.source_recovery import read_native_reinspection
                            s=receipt["selection"];rr=read_native_reinspection(db,s["file_version_id"],s["receipt_id"]);body=rr["payload"]["body"]
                            records=body["records"];exact=rr["status"]=="EXACT_NATIVE_LITERAL_REINSPECTED"
                            answer=("Exact selected native original reopened and persisted source records verified. " if records or rr["status"]=="NO_LITERAL_MATCH_NOT_ABSENCE" else "Native original reinspection held. ")
                            answer+="Literal source only; no coverage or engineering certification."
                            if records:answer+="\n"+"\n".join(f"{x['location']}: {x['original_native_span']['exact_text']}" for x in records)
                            else:answer+="\n"+(body.get("reason") or "No qualifying literal occurrence; absence is not established.")
                            result={"answer":answer,"mode":"answered" if exact else "refused","citations":[{"source_path":x["source_path"],"file_version_id":x["file_version_id"],"location":x["location"]} for x in records],"source_recovery_receipt_id":s["receipt_id"],"source_recovery_status":rr["status"],"native_literal_records":records,"can_govern_truth":False,"affected_native_fact_rebuild_queued":False}
                        elif receipt.get("scenario_id")==RECOVERED_SHEET:
                            from src.application.services.source_recovery import read_current_receipt,queue_affected_native_rebuild
                            from src.application.services.drawing_sheet_review import classify_navigation_literal
                            s=receipt["selection"];rr=read_current_receipt(db,s["file_version_id"],s["receipt_id"]);body=rr["payload"]["body"];raw=body.get("result") or {}
                            lines=raw.get("lines",[])
                            shown=lines if s["raw_text_request"] else [x for x in lines if classify_navigation_literal(x["literal"])]
                            font_review=raw.get("status")=="EMBEDDED_FONT_CANDIDATES_REVIEW_ONLY"
                            dgn_review=rr["payload"]["source"]["file_ext"]==".dgn"
                            queued=bool(not font_review and not dgn_review and rr["status"]=="RAW_RECOVERY_REVIEW_ONLY" and s["new_receipt"] and queue_affected_native_rebuild(controller,s["file_version_id"]))
                            # No raw OCR is a fact or a verified caption.
                            native_budget_review=body.get("selected_skill")=="PDF_NATIVE_PAGE_BUDGET_RECOVERY"
                            label="embedded-font literal candidate spans" if font_review else "exact native source-line observations" if native_budget_review else "OCR source-line candidates"
                            answer=f"Exact original reopened: physical page {s['page']}. {len(lines)} {label} recorded separately. No reading is certified; original extraction coverage remains held."
                            if rr["status"]!="RAW_RECOVERY_REVIEW_ONLY":
                                answer="Approved source recovery held: "+rr["status"]+". "+str(body.get("reason") or "No qualifying recovery was executed.")
                            elif dgn_review:
                                answer=f"Exact original DGN reopened. {len(lines)} native type-33 escaped literal marker occurrences across {raw['dimension_record_count']} raw dimensions. Displayed numeric values, overrides, style and measurements HELD."
                            if font_review:
                                c=raw["candidate"];answer+=f" {c['unique_candidate_codes']} singleton, {c['ambiguous_codes']} ambiguous, {c['unmapped_codes']} unmapped font codes; display text not verified."
                            if shown:answer+="\n"+"\n".join((x["native_record_id"]+f" bytes {x['literal_offset_bytes']}–{x['literal_end_exclusive_bytes']}: " if dgn_review else "")+x["literal"] for x in shown[:25])
                            else:answer+="\nNo qualifying source candidate; absence is not established."
                            result={"answer":answer,"mode":"answered" if shown else "refused","citations":[{"source_path":rr["payload"]["source"]["source_path"],"file_version_id":s["file_version_id"],"location":"Native DGN source records" if dgn_review else f"PDF page {s['page']}"}],"source_recovery_receipt_id":s["receipt_id"],"source_recovery_status":rr["status"],"source_recovery_line_count":len(lines),"affected_native_fact_rebuild_queued":queued,"can_govern_truth":False}
                        elif receipt.get("scenario_id")==SHEET:
                            from src.application.services.drawing_sheet_review import review_sheet,save_review
                            s=receipt["selection"];r=review_sheet(db,s["file_version_id"],s["page"])
                            fid=save_review(db,r) if r["candidate_labels"] else None
                            result={"answer":f"{len(r['candidate_labels'])} exact native caption/scale label candidates on physical page {r['page']}. View boundaries, visual completeness and scale association remain unverified. Open File Inspector to select a view or written dimension before measurement.","mode":"answered" if fid else "refused","citations":[{"source_path":r["source_path"],"file_version_id":r["file_version_id"],"location":f"PDF page {r['page']}"}],"sheet_navigation":r,"sheet_candidate_fact_id":fid,"can_govern_truth":False}
                        else:
                            result=_run_mounted_chat_query(controller,receipt["canonical_request"],cancel=cancel,progress=progress,governing_reference=governing_reference)
                except EngineeringWorkCancelled as exc:result={"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
                except (ValueError,OSError,TypeError,KeyError,RuntimeError) as exc:result={"answer":"Selected source review held: "+str(exc),"mode":"refused","citations":[]}
            result["task_interpretation"]=receipt
            if result.get("engineering_work_run") and result["engineering_work_run"].get("output_classification"):
                result["output_classification"]=result["engineering_work_run"]["output_classification"]
            if project and db:try_record_event(db,project,"chat",result.get("mode","refused"),request_id=request_id,value=time.monotonic()-started,unit="seconds")
            return {**result,"trial_request_id":request_id}
        # Scope is a bounded read of exact authored sections, not a blanket
        # override of REVIEW_ONLY or a model-generated project conclusion.
        # Run only when the mounted workspace has an accounted-for intake.
        from src.application.services.scope_evidence import is_scope_overview
        from src.application.services.engineering_scope_workflow import bounded_scope_report_command,authored_scope_answer,run_scope_report
        from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
        scope_mode=getattr(controller,"workspace_chat_mode",None)
        verified_scope=None
        if drawing_inputs is None and db is not None and project and getattr(db,"project_id",None)==project and getattr(controller,"project_root",None) and scope_mode in ("READY","UPDATING","REVIEW_ONLY"):
            from src.application.services.source_quantity_observations import intent as written_intent,answer as written_answer
            from src.application.services.related_evidence_review import intent as related_intent,answer as related_answer
            from src.application.services.payment_basis_review import intent as payment_intent,run as payment_review
            from src.application.services.task_interpretation import payment_scenario_intent,select_payment_scenario,interpretation_context
            from src.application.services.estimate_basis_review import intent as estimate_intent,run as estimate_review
            from src.application.services.task_interpretation import select_estimate_scenario
            if estimate_intent(query):
                receipt=select_estimate_scenario(db,getattr(controller,"global_db",None),project,query,getattr(getattr(controller,"orchestrator",None),"llm",None))
                if receipt.get("status")!="RESOLVED":
                    verified_scope={"answer":receipt["answer"],"mode":"refused","citations":[],"compliance_status":"CONSEQUENTIAL_CLARIFICATION_REQUIRED","task_interpretation":receipt}
                else:
                    try:
                        with engineering_control(cancel,progress),interpretation_context(receipt):
                            verified_scope=estimate_review(db,getattr(controller,"global_db",None),project,receipt["canonical_request"])
                    except EngineeringWorkCancelled as exc:
                        verified_scope={"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
                    verified_scope["task_interpretation"]=receipt
            elif payment_scenario_intent(query):
                receipt=select_payment_scenario(db,getattr(controller,"global_db",None),project,query,getattr(getattr(controller,"orchestrator",None),"llm",None))
                if receipt.get("status")!="RESOLVED":
                    verified_scope={"answer":receipt["answer"],"mode":"refused","citations":[],"compliance_status":"CONSEQUENTIAL_CLARIFICATION_REQUIRED","task_interpretation":receipt}
                else:
                    try:
                        with engineering_control(cancel,progress),interpretation_context(receipt):
                            verified_scope=payment_review(db,getattr(controller,"global_db",None),project,receipt["canonical_request"])
                    except EngineeringWorkCancelled as exc:
                        verified_scope={"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
                    verified_scope["task_interpretation"]=receipt
            elif payment_intent(query):
                try:
                    with engineering_control(cancel,progress):
                        verified_scope=payment_review(db,getattr(controller,"global_db",None),project,query)
                except EngineeringWorkCancelled as exc:
                    verified_scope={"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
            elif related_intent(query):
                try:
                    with engineering_control(cancel,progress):
                        verified_scope=related_answer(db,project,query,getattr(controller,"global_db",None))
                except EngineeringWorkCancelled as exc:
                    verified_scope={"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
                except (ValueError,OSError,TypeError,KeyError,RuntimeError):
                    verified_scope={"answer":"Related evidence could not be verified; inspect current originals.","mode":"refused","citations":[]}
            elif written_intent(query):
                try:verified_scope=written_answer(db,project,query)
                except (ValueError,OSError,TypeError,KeyError,RuntimeError):verified_scope={"answer":"Written source evidence could not be verified; inspect current originals.","mode":"refused","citations":[]}
            elif is_scope_overview(query):
                try:
                    verified_scope=authored_scope_answer(db,project)
                except (ValueError,OSError):
                    verified_scope={"answer":"Exact scope evidence changed or is unavailable. Refresh intake and review the original sources.","mode":"refused","citations":[]}
            elif bounded_scope_report_command(query):
                # Explicit existing report route; validates role, scope and
                # exact original eligibility itself, including review holds.
                try:
                    with engineering_control(cancel,progress):
                        from src.application.services.task_interpretation import _mapped,interpretation_context
                        canonical=bounded_scope_report_command(query)
                        with interpretation_context(_mapped(query,canonical,"SCOPE") if canonical!=query else None):
                            verified_scope=run_scope_report(db,getattr(controller,"global_db",None),project,canonical)
                except EngineeringWorkCancelled as exc:
                    verified_scope={"answer":str(exc),"mode":"refused","citations":[],"engineering_work_run":exc.payload}
        if verified_scope is not None:
            mode=verified_scope.get("mode","other")
            try_record_event(db,project,"chat",mode,request_id=request_id,value=time.monotonic()-started,unit="seconds")
            if verified_scope.get("engineering_work_run"):
                authority=verified_scope["engineering_work_run"].get("output_classification")
                if authority:verified_scope["output_classification"]=authority
            return {**verified_scope,"trial_request_id":request_id}
        from src.application.services.task_interpretation import interpret_request,interpret_bounded_review_request,interpretation_context,select_bounded_model_route,select_drawing_scenario,select_bid_chain_scenario,select_programme_scenario,select_site_scenario,select_door_workgroup_scenario
        from src.application.services.bid_addendum_review import addendum_intent
        from src.application.services.raster_dimension_review import dimension_chain_intent
        from src.application.services.earthwork_review_skill import intent as earthwork_intent
        from src.application.services.schedule_print_review import intent as printed_programme_intent
        from src.application.services.cobie_space_review import intent as cobie_space_intent
        from src.application.services.requirement_limit_review import intent as limit_intent
        targeted_addendum=(limit_intent(query) or getattr(controller,"workspace_chat_mode",None)=="REVIEW_ONLY" or
            (drawing_inputs is None and (addendum_intent(query) or dimension_chain_intent(query) or earthwork_intent(query) or printed_programme_intent(query) or cobie_space_intent(query))))
        review_only=getattr(controller,"workspace_chat_mode",None)=="REVIEW_ONLY"
        from src.application.services.tender_schedule_reconciliation import select as select_tender
        from src.application.services.roadway_boq_review import select as select_roadway
        interpretation=select_roadway(db,project,query,getattr(getattr(controller,"orchestrator",None),"llm",None),drawing_inputs)
        from src.application.services.partial_tender_review import select as select_partial_tender
        if interpretation is None:interpretation=select_partial_tender(db,project,query,getattr(getattr(controller,"orchestrator",None),"llm",None),drawing_inputs)
        if interpretation is None:interpretation=select_tender(db,project,query,getattr(getattr(controller,"orchestrator",None),"llm",None),drawing_inputs)
        if interpretation is None:interpretation=select_door_workgroup_scenario(db,getattr(controller,"global_db",None),project,query,getattr(getattr(controller,"orchestrator",None),"llm",None),drawing_inputs)
        if interpretation is None:interpretation=select_drawing_scenario(db,project,query,getattr(getattr(controller,"orchestrator",None),"llm",None),drawing_inputs)
        if interpretation is None and drawing_inputs is None:
            interpretation=select_bid_chain_scenario(db,project,query,getattr(getattr(controller,"orchestrator",None),"llm",None))
        if interpretation is None and drawing_inputs is None:
            interpretation=select_programme_scenario(db,getattr(controller,"global_db",None),project,query,getattr(getattr(controller,"orchestrator",None),"llm",None))
        if interpretation is None and drawing_inputs is None:
            interpretation=select_site_scenario(db,getattr(controller,"global_db",None),project,query,getattr(getattr(controller,"orchestrator",None),"llm",None))
        if interpretation is None and drawing_inputs is None:
            interpretation=interpret_bounded_review_request(db,project,query,review_only=review_only,global_db=getattr(controller,"global_db",None))
        if interpretation is None and drawing_inputs is None and not targeted_addendum:
            interpretation=interpret_request(db,project,query)
        if interpretation is None and drawing_inputs is None and db is not None and project and not targeted_addendum:
            from src.application.services.engineering_document_workflow import revision_intent
            from src.application.services.engineering_schedule_workflow import schedule_revision_intent,schedule_current_intent
            if not revision_intent(query) and not schedule_revision_intent(query) and not schedule_current_intent(query):
                interpretation=select_bounded_model_route(db,project,query,getattr(getattr(controller,"orchestrator",None),"llm",None))
        if interpretation and interpretation["status"]=="GUIDANCE":
            result={"answer":interpretation["answer"],"mode":"informational","citations":[],
                    "compliance_status":"BOUNDED_REVIEW_GUIDANCE","task_interpretation":interpretation}
        elif interpretation and interpretation["status"]=="CLARIFICATION_REQUIRED":
            result={"answer":interpretation["answer"],"mode":"refused","citations":[],
                    "compliance_status":"CONSEQUENTIAL_CLARIFICATION_REQUIRED","task_interpretation":interpretation}
        else:
            with interpretation_context(interpretation):
                result=_run_mounted_chat_query(controller,interpretation["canonical_request"] if interpretation else query,
                            cancel=cancel,progress=progress,governing_reference=governing_reference,drawing_inputs=drawing_inputs)
            if interpretation:
                selected=interpretation.get("selection",{}).get("file_version_id")
                direct=result.get("ifc_quantity_review") or result.get("ifc_solid_review") or result.get("cad_edge_review")
                if selected and direct and direct.get("file_version_id")!=selected:
                    result={"answer":"Selected source revision changed during task interpretation; retry.","mode":"refused","citations":[],
                            "compliance_status":"PROJECT_SOURCE_NOT_READY"}
                result["task_interpretation"]=interpretation
                work=result.get("engineering_work_run") or {}
                if (interpretation.get("basis")=="MODEL_SELECTED_APPROVED_DRAWING_SCENARIO"
                    and work.get("state")=="PROPOSED" and not result.get("artifact_receipt")):
                    from src.application.services.engineering_dossier import export_engineering_dossier
                    try:
                        result["artifact_receipt"]=export_engineering_dossier(db,getattr(controller,"global_db",None),project,work["run_id"],project_output="Working")
                    except (ValueError,OSError,TypeError,KeyError,ImportError) as exc:
                        result["answer"]+=" Draft export held: "+str(exc)
        if result.get("engineering_work_run"):
            authority=result["engineering_work_run"].get("output_classification")
        else:
            from src.application.services.engineering_output_classification import classify_mounted_answer
            from src.application.services.engineering_context import get_engineering_context,validate_current_context
            context=None
            if project and db and getattr(db,"project_id",None)==project and hasattr(db,"execute") and result.get("mode")!="informational":
                try:context=get_engineering_context(db,project)
                except ValueError:pass # unregistered/unconfigured project cannot imply a stage
            if not validate_current_context(context):context=None
            authority=classify_mounted_answer(result,context)
            if authority and authority["category"] not in ("INFORMATIONAL","UNRESOLVED"):
                note=authority["category"].replace("_"," ").title()+": "+authority["stage_use"]
                if result.get("answer_presentation"):
                    presentation=result["answer_presentation"]
                    presentation["source_basis_banner"]=(presentation.get("source_basis_banner") or "")+" | "+note
                elif result.get("ifc_quantity_review") or result.get("ifc_solid_review") or result.get("cad_edge_review"):
                    result["answer"]+="\n"+note
        if authority:result["output_classification"]=authority
        mode=result.get("mode","other")
        if mode not in {"answered","refused","error","informational"}:mode="other"
        if project and db:
            try_record_event(db,project,"chat",mode,request_id=request_id,
                             value=time.monotonic()-started,unit="seconds")
        return {**result,"trial_request_id":request_id}
    except Exception:
        if project and db:
            try_record_event(db,project,"chat","error",request_id=request_id,
                             value=time.monotonic()-started,unit="seconds")
        raise
