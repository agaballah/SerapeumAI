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
        workspace_chat_mode=mode())


def is_engineering_chat_query(query: str) -> bool:
    from src.application.services.engineering_document_workflow import revision_intent,requirement_intent
    from src.application.services.engineering_boq_workflow import boq_intent
    from src.application.services.engineering_schedule_workflow import schedule_revision_intent,schedule_current_intent
    from src.application.services.engineering_quantity_workflow import calculation_intent
    from src.application.services.engineering_dossier import saved_review_export_intent
    from src.application.services.engineering_scope_workflow import scope_report_intent
    from src.application.services.engineering_site_draft_workflow import site_draft_intent
    from src.application.services.ifc_quantity_review import is_ifc_report_request
    from src.application.services.task_interpretation import potential_alias,model_candidate_intent,bounded_review_alias_intent
    from src.application.services.earthwork_review_skill import intent as earthwork_intent
    from src.application.services.bid_addendum_review import addendum_intent
    from src.application.services.schedule_print_review import intent as printed_programme_intent
    from src.application.services.cobie_space_review import intent as cobie_space_intent
    from src.application.services.related_evidence_review import intent as related_intent
    from src.application.services.payment_basis_review import intent as payment_intent
    from src.application.services.structured_register_review import intent as register_intent
    if related_intent(query) or payment_intent(query) or register_intent(query):return True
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
        from src.application.services.structured_register_review import intent as register_intent
        paired_revision=drawing_inputs is None and bool(explicit_revision_pair(query) or register_intent(query))
        from src.application.services.requirement_limit_review import intent as limit_intent
        selected_limit=drawing_inputs is None and limit_intent(query)
        from src.application.services.drawing_view_review import KIND as VIEW_CHAIN_KIND
        from src.application.services.drawing_schedule_review import KIND as DRAWING_SCHEDULE_KIND
        selected_schedule=isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==DRAWING_SCHEDULE_KIND
        selected_view_chain=isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==VIEW_CHAIN_KIND
        from src.application.services.linked_evidence_review import KIND as LINKED_KIND
        selected_linked=isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==LINKED_KIND
        from src.application.services.raster_dimension_review import KIND as RASTER_CHAIN_KIND,dimension_chain_intent
        selected_raster_chain=(drawing_inputs is None and dimension_chain_intent(query)) or (isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==RASTER_CHAIN_KIND)
        from src.application.services.engineering_site_draft_workflow import selected_native_site_draft_intent
        selected_site=drawing_inputs is None and selected_native_site_draft_intent(query)
        from src.application.services.authoritative_schedule_skill import selected_logic_method
        selected_xer_logic=drawing_inputs is None and schedule_current_intent(query) and selected_logic_method(db,scope_global,project_id)
        reason = explicit_project_source_hold(
            db, project_id, project_root, query, getattr(controller, "intake_observed_paths", ()), resolved_paths=scoped_paths,
            reference_sources=reference_sources,resolved_reference_paths=scoped_references,
            allow_partial_pdf_review=bool(ocr_review and ocr_review[2].casefold().endswith(".pdf")),
            allow_partial_schedule_review=drawing_inputs is None and (schedule_current_intent(query) or schedule_revision_intent(query) or printed_programme_intent(query)),
            allow_partial_workbook_review=drawing_inputs is None and (earthwork_intent(query) or cobie_space_intent(query)),
            allow_partial_ifc_space_review=drawing_inputs is None and cobie_space_intent(query),
            allow_partial_bid_review=drawing_inputs is None and addendum_intent(query),
            allow_partial_positioned_pdf_review=selected_linked or selected_schedule or selected_view_chain or (drawing_inputs is None and (printed_programme_intent(query) or selected_limit or selected_site)),
            allow_partial_native_revision=paired_revision,allow_partial_xer_logic=selected_xer_logic,allow_partial_raster_chain=selected_raster_chain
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
            if not ((bounded and scoped_paths) or selected_dimension or selected_view_chain or selected_schedule or selected_linked or selected_vector_rectangle or dimension_chain_intent(query)):
                return {"answer":"Only partially read sources are available. Open an exact source in File Inspector or request a supported source-specific review. General project answers and quantities are held until a usable source has been read.",
                        "citations":[],"support_facts":[],"mode":"refused","compliance_status":"PROJECT_REVIEW_ONLY"}

    if project_id and db is not None:
        from src.application.services.linked_evidence_review import KIND as LINKED_KIND,run_review as run_linked
        if isinstance(drawing_inputs,dict) and drawing_inputs.get("kind")==LINKED_KIND:
            from src.application.services.engineering_request import engineering_control,EngineeringWorkCancelled
            try:
                with engineering_control(cancel,progress):
                    return run_linked(db,getattr(controller,"global_db",None),project_id,query,drawing_inputs)
            except EngineeringWorkCancelled as exc:
                return {"answer":str(exc),"citations":[],"mode":"refused","engineering_work_run":exc.payload}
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


def run_mounted_chat_query(controller: Any, query: str, *, cancel=None, progress=None, governing_reference=None,drawing_inputs=None) -> Dict[str, Any]:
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
        if getattr(controller,"project_root",None) and getattr(controller,"workspace_chat_mode",None)=="WAITING":
            if project and db:try_record_event(db,project,"chat","refused",request_id=request_id,value=time.monotonic()-started,unit="seconds")
            return {"answer":"Wait for the initial project intake to finish or review file status. Engineering tasks are not ready yet.","mode":"refused","compliance_status":"PROJECT_INTAKE_WAITING","citations":[],"trial_request_id":request_id}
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
            if payment_intent(query):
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
        from src.application.services.task_interpretation import interpret_request,interpret_bounded_review_request,interpretation_context,select_bounded_model_route
        from src.application.services.bid_addendum_review import addendum_intent
        from src.application.services.raster_dimension_review import dimension_chain_intent
        from src.application.services.earthwork_review_skill import intent as earthwork_intent
        from src.application.services.schedule_print_review import intent as printed_programme_intent
        from src.application.services.cobie_space_review import intent as cobie_space_intent
        from src.application.services.requirement_limit_review import intent as limit_intent
        targeted_addendum=(limit_intent(query) or getattr(controller,"workspace_chat_mode",None)=="REVIEW_ONLY" or
            (drawing_inputs is None and (addendum_intent(query) or dimension_chain_intent(query) or earthwork_intent(query) or printed_programme_intent(query) or cobie_space_intent(query))))
        review_only=getattr(controller,"workspace_chat_mode",None)=="REVIEW_ONLY"
        interpretation=interpret_bounded_review_request(db,project,query,review_only=review_only,global_db=getattr(controller,"global_db",None)) if drawing_inputs is None else None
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
