"""One currentness guard for engineer review, saved history and export.

Historical decisions are never altered by checking current sources. This
read-only guard does not call a model, create work, or certify engineering truth.
"""
import json
import sqlite3
from pathlib import Path
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.file_inspector_presentation import verified_inspector_archive,resolve_inspector_version

def validate_current_work(db,global_db,project_id,query,work):
    if db.project_id!=project_id or work.get("project_id")!=project_id:
        raise ValueError("Wrong project for saved engineering work.")
    if work.get("can_govern_truth") is not False or work.get("state")!="PROPOSED" and not can_draft_clarification(work):
        raise ValueError("No complete review-only proposal or verified clarification.")
    ctx=work["engineering_context"]
    if not validate_current_context(ctx) or get_engineering_context(db,project_id)!=ctx:
        raise ValueError("Engineering context changed. Run the task again before export.")
    envelope=work["request_envelope"]
    if "output_classification" in work:
        from src.application.services.engineering_output_classification import classify_output
        if work["output_classification"]!=classify_output(work,envelope,work["state"],envelope["classification"],envelope["holds"]):
            raise ValueError("Saved output classification differs from the recorded engineering scope.")
    journey=envelope["journey"]
    inputs=work["inputs"]
    from src.application.services.method_execution_basis import verify as verify_method_execution
    verify_method_execution(db,global_db,project_id,envelope)
    snapshot=(work.get("request_envelope") or {}).get("procedure_bindings")
    from src.application.services.procedure_catalog import review_binding_snapshot,verify_review_bindings
    if snapshot is not None:
        verify_review_bindings(db,global_db,project_id,journey,snapshot)
    elif any(review_binding_snapshot(db,project_id,journey).values()) or (work.get("request_envelope") or {}).get("method_authority")=="BOUND_REVIEW_ONLY":
        raise ValueError("Historical work did not record the full method/policy binding. Regenerate under current references.")
    if journey=="U03":
        from src.application.services.earthwork_review_skill import RULE,validate_saved
        if envelope.get("intent")==RULE:return validate_saved(db,global_db,project_id,query,work)
        if envelope.get("intent")=="PDF_NATIVE_VIEW_DIMENSION_CHAIN":
            from src.application.services.drawing_view_review import validate_saved_review
            return validate_saved_review(db,project_id,work)
        if envelope.get("intent")=="RASTER_DIMENSION_CHAIN":
            from src.application.services.raster_dimension_review import validate_saved_review
            return validate_saved_review(db,project_id,work)
        from src.application.services.engineering_quantity_workflow import validate_saved_quantity
        validate_saved_quantity(db,global_db,project_id,work,query)
        return
    if journey=="U01":
        from src.application.services.requirement_limit_review import METHOD as LIMIT_METHOD,validate_saved as validate_limit
        if envelope.get("intent")==LIMIT_METHOD:return validate_limit(db,global_db,project_id,query,work)
        from src.application.services.engineering_quantity_workflow import _validate_bound_inputs
        if not work["references"]:raise ValueError("Exact selected reference is missing.")
        _validate_bound_inputs(db,global_db,project_id,ctx,inputs,work["references"][0],target=journey)
        from src.application.services.fact_source_review import compare_selected_block
        from src.application.services.engineering_document_workflow import _requirement_issue,_review_method_role,procedure_status
        actual=compare_selected_block(db,project_id,inputs[0])
        expected=work.get("project_source_review")
        if actual!=expected:
            raise ValueError("Related project source evidence changed; run the review again before export.")
        if work["state"]=="HOLD":
            if not can_draft_clarification(work):
                raise ValueError("No complete source disagreement to clarify.")
        elif actual["status"]!="REVIEW_ONLY" or _requirement_issue(inputs[0]["quote"],work["references"][0]["method_quote"])!=work["result"]:
            raise ValueError("No current complete requirement comparison to export.")
        if work.get("reference_roles") and _review_method_role(procedure_status(db,global_db,project_id,"U01"))!=work["reference_roles"]["method"]:
            raise ValueError("Review method changed; run the review again before export.")
    elif journey=="U02":
        from src.application.services.structured_register_review import METHOD as STRUCTURED_METHOD,validate_saved as validate_structured
        if envelope.get("intent")==STRUCTURED_METHOD:return validate_structured(db,project_id,query,work)
        if envelope.get("intent")=="LINKED_EVIDENCE_REVIEW":
            from src.application.services.linked_evidence_review import validate_saved_review
            return validate_saved_review(db,project_id,work)
        if envelope.get("intent")=="PDF_NATIVE_SCHEDULE_TAG_REVIEW":
            from src.application.services.drawing_schedule_review import validate_saved_review
            return validate_saved_review(db,project_id,work)
        if envelope.get("intent")=="BID_ADDENDUM_IMPACT":
            from src.application.services.bid_addendum_review import validate_saved_bid_review
            return validate_saved_bid_review(db,project_id,query,work)
        from src.application.services.engineering_document_workflow import _versions,_identity,_compare,_compare_explicit,_read,PAIR_METHOD,PAIR_LIMIT,explicit_revision_pair,verify_revision_facts
        prior,current=_versions(db,project_id,query)
        if [_identity(prior,"previous"),_identity(current,"current")]!=inputs:
            raise ValueError("Source revision changed; compare again.")
        backend=work["result"].get("pdf_backend","pymupdf")
        explicit=bool(explicit_revision_pair(query))
        if explicit!=(envelope.get("intent")==PAIR_METHOD):raise ValueError("Saved revision selection scope changed.")
        try:
            before=_read(db,prior,pdf_backend=backend,explicit_native=explicit);after=_read(db,current,pdf_backend=backend,explicit_native=explicit)
            compared=(_compare_explicit if explicit else _compare)(before,after)
        except ImportError as exc:
            raise ValueError("Original comparison reader unavailable; compare again.") from exc
        if compared!=work["result"]["issues"]:
            raise ValueError("Revision comparison evidence changed.")
        if explicit:
            result=work["result"];count=sum(x["comparison_kind"]=="TEXT_DIFFERENCE" for x in compared)
            if (result.get("summary")!=f"{count} native text change groups; {len(compared)-count} whitespace-only groups"
                or result.get("comparison_scope")!=PAIR_METHOD or result.get("selection_basis")!="ENGINEER_EXPLICIT_PRIOR_CURRENT"
                or result.get("approval_allowed") is not False or result.get("source_limit")!=PAIR_LIMIT
                or result.get("prior_lines")!=len(before) or result.get("current_lines")!=len(after)
                or result.get("can_govern_truth") is not False or result.get("applicability")!="UNRESOLVED"):
                raise ValueError("Saved explicit revision review scope or summary changed.")
            verify_revision_facts(db,project_id,query,result,inputs)
    elif journey=="U04":
        from src.application.services.payment_basis_review import RULE as PAYMENT_RULE,validate_saved as validate_payment
        if envelope.get("intent")==PAYMENT_RULE:return validate_payment(db,global_db,project_id,query,work)
        from src.application.services.quantity_register_review import METHOD as REGISTER_METHOD,validate_saved as validate_register
        if envelope.get("intent")==REGISTER_METHOD:return validate_register(db,project_id,query,work)
        from src.application.services.engineering_boq_workflow import _current_check,validate_saved_boq,validate_saved_boq_batch
        from src.infra.persistence.original_archive import sha256_file
        _current_check(db,project_id,ctx,inputs)
        if work["request_envelope"].get("intent")=="BOQ_BATCH_RECONCILIATION":
            validate_saved_boq_batch(db,project_id,query,work)
        else:validate_saved_boq(db,project_id,work)
        root=Path(db.root_dir).resolve();p=root/work["result"]["workbook"]["relative_path"]
        if not p.resolve().is_relative_to(root) or not p.is_file() or sha256_file(p)!=work["result"]["workbook"]["sha256"]:
            raise ValueError("Separate verified BOQ workbook is missing or changed.")
    elif journey in ("U06","U07"):
        from src.application.services.engineering_site_draft_workflow import validate_saved_site_draft
        validate_saved_site_draft(db,global_db,project_id,query,work)
    elif journey=="SCOPE":
        if envelope.get("intent") in ("cobie_space_exact_identity_review_v1","cobie_door_exact_identity_review_v1"):
            from src.application.services.cobie_space_review import validate_saved
            return validate_saved(db,project_id,query,work)
        from src.application.services.engineering_scope_workflow import validate_saved_scope
        validate_saved_scope(db,project_id,work)
    elif journey=="U05":
        if envelope.get("intent")=="PRINTED_NATIVE_PROGRAMME_LABEL_REVIEW":
            from src.application.services.schedule_print_review import validate_saved
            return validate_saved(db,project_id,query,work)
        from src.application.services.engineering_schedule_workflow import (_verify,_versions,_compare,_read,
            _current_schedule,_current_issues,schedule_current_intent)
        current_only=schedule_current_intent(query)
        if len(inputs)!=(1 if current_only else 2):
            raise ValueError("Saved programme source scope incomplete.")
        _verify(db,project_id,query,ctx,inputs)
        if current_only:
            row=_current_schedule(db,project_id,query)
            from src.application.services.authoritative_schedule_skill import selected_logic_method
            logic_selected=selected_logic_method(db,global_db,project_id)
            source=_read(db,row,exact_xer_logic=logic_selected)
            if work["result"].get("comparison_scope")=="CURRENT_MPP_NATIVE_AND_CONVERTED_SEPARATE":
                from src.application.services.mpp_programme_review import snapshot,verify_facts
                result=snapshot(db,row,source)
                if result!=work["result"]:raise ValueError("Native programme evidence changed.")
                verify_facts(db,project_id,row,result)
                return
            if work["result"].get("native_record_counts")!={"activities":len(source[1]),"relationships":len(source[2]),"calendars":len(source[3])}:
                raise ValueError("Programme native record counts changed.")
            issues=_current_issues(source)
            from src.application.services.authoritative_schedule_skill import execute_selected_skill
            screening=execute_selected_skill(db,global_db,project_id,source)
            if screening!=work["result"].get("selected_method_screening"):
                raise ValueError("Selected schedule method screening changed.")
            if work["result"].get("comparison_scope")=="CURRENT_NATIVE_RELATION_PRESENCE":
                from src.application.services.engineering_schedule_workflow import native_relation_presence
                if screening is not None or native_relation_presence(source)!=work["result"].get("native_relation_presence"):
                    raise ValueError("Saved native relation presence or selected method changed.")
            elif work["result"].get("native_relation_presence") is not None:raise ValueError("Programme source-only review classification changed.")
            if (screening or {}).get("skill_id")=="GAO_16_89G_BP2_LOGIC_REVIEW_V1":
                from src.application.services.authoritative_schedule_skill import verify_logic_facts,logic_summary,logic_limits
                if (work["result"].get("comparison_scope")!="CURRENT_NATIVE_LOGIC_REVIEW"
                    or work["result"].get("summary")!=logic_summary(screening["observations"],len(issues),len(source[3]))
                    or work["result"].get("scope_limits")!=logic_limits(source,screening["observations"])):
                    raise ValueError("Saved logic review scope or summary changed.")
                verify_logic_facts(db,project_id,query,inputs[0],screening["observations"])
        else:
            prior,current=_versions(db,project_id,query)
            issues=_compare(_read(db,prior),_read(db,current))
        if issues!=work["result"]["issues"]:
            raise ValueError("Programme review evidence changed.")
    else:raise ValueError("This saved route is not qualified for dossier export.")
    for item in inputs:
        v=resolve_inspector_version(db,file_version_id=item["file_version_id"])
        if (v["sha256"],v["source_path"])!=(item["source_sha256"],item["source_path"]):
            raise ValueError("Saved source identity changed.")
        verified_inspector_archive(db,v)

def can_draft_clarification(work):
    """Only a fully source-bound U01 HOLD for an actual possible discrepancy."""
    review=work.get("project_source_review") or {}
    return (work.get("state")=="HOLD"
            and (work.get("request_envelope") or {}).get("journey")=="U01"
            and review.get("reason")=="POSSIBLE_PROJECT_SOURCE_DISAGREEMENT"
            and review.get("status")=="HOLD"
            and any(m.get("relation")=="POSSIBLE_DIFFERING_VALUE"
                    for a in review.get("assertions",[]) for m in a.get("matches",[]))
            and all(a.get("status")=="REVIEW_ONLY" and not a.get("truncated")
                    and not a.get("coverage_holds") for a in review.get("assertions",[]))
            and bool(work.get("inputs")) and bool(work.get("references")))


def require_approval_eligible(conn,project_id,run_id):
    latest=conn.execute("SELECT decision FROM engineering_work_reviews WHERE project_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1",
                        (project_id,run_id)).fetchone()
    if latest and latest[0] in ("REJECT","REVISE"):
        raise ValueError("Rejected or revision-requested work requires a new engineering request.")


def explicit_draft_approval_hold(work):
    """Known workflow authority holds; actual review also revalidates current sources."""
    intent=(work.get("request_envelope") or {}).get("intent")
    result=work.get("result") or {}
    from src.application.services.drawing_quantity_inputs import WRITTEN_STATUSES
    if any((i.get("receipt") or {}).get("status") in WRITTEN_STATUSES for i in work.get("inputs",[])):
        return "Written dimension envelope is not measured net geometry or an approved quantity; approval held."
    if intent=="AVERAGE_END_AREA_US_CY_REVIEW_V1":
        return "Unadjusted worksheet review does not establish final surveyed or payment quantities; approval held."
    if result.get("comparison_scope")=="CURRENT_NATIVE_RELATION_PRESENCE":
        return "Native dependency presence is not a professional schedule logic assessment; approval held."
    if intent=="LINKED_EVIDENCE_REVIEW":
        return "Selected evidence and written arithmetic do not establish governing scope, physical quantities or compliance; approval held."
    if intent=="PDF_NATIVE_SCHEDULE_TAG_REVIEW":
        return "Selected schedule ID and tag agreement does not establish complete scope or physical element count; approval held."
    if intent=="PDF_NATIVE_VIEW_DIMENSION_CHAIN":
        return "Candidate written dimension arithmetic is not an approved engineering determination or physical quantity."
    if intent=="RASTER_DIMENSION_CHAIN":
        return "Raster dimension chain draft has no certified physical unit or quantity; approval held."
    if intent in ("cobie_space_exact_identity_review_v1","cobie_door_exact_identity_review_v1"):
        return "Source agreement does not establish as-built asset identity or operating acceptance; approval held."
    if intent=="NATIVE_PROPOSAL_MEASUREMENT_PAYMENT_REVIEW_V1":
        return "Issued tender quantities and selected payment basis do not establish actual accepted work or payable quantity; approval held."
    if intent=="IFC_WORKBOOK_QUANTITY_REGISTER_REVIEW_V1":
        return "Authored quantity comparison is not physical measurement or contractual scope equivalence; approval held."
    if intent=="EXPLICIT_WRITTEN_LIMIT_REVIEW_V1":
        return "Selected written numerical comparison is not an applicability, physical measurement or compliance decision; approval held."
    if intent=="EXPLICIT_STRUCTURED_KEY_REVIEW_V1":
        return "Exact register matching does not establish actual work or governing source; approval held."
    if intent=="EXPLICIT_PRIOR_CURRENT_NATIVE_TEXT_REVIEW_V1":
        return "Explicit native text comparison does not establish governing revision, visual equivalence or engineering impact; approval held."
    if intent=="BID_ADDENDUM_IMPACT":
        return "Addendum impact draft does not resolve pricing authority or payment scope; approval held."
    if result.get("comparison_scope")=="AUTHORED_SCOPE_SECTION_REVIEW_V1":
        return "Selected authored scope excerpts do not establish contract completeness or authority; draft approval held."
    if result.get("comparison_scope")=="SELECTED_NATIVE_PDF_SITE_DRAFT":
        return "Selected source passage does not resolve full project requirements or method applicability; draft approval held."
    if result.get("comparison_scope")=="PRINTED_NATIVE_PROGRAMME_LABEL_REVIEW":
        return "Name-only candidates do not establish programme equivalence, timing or approved baseline; approval held."
    if result.get("comparison_scope")=="CURRENT_MPP_NATIVE_AND_CONVERTED_SEPARATE":
        return "Native programme record review does not establish scheduling calculations or approved baseline; approval held."
    screening=result.get("selected_method_screening")
    if (screening or {}).get("skill_id")=="GAO_16_89G_BP2_LOGIC_REVIEW_V1":
        return "Native dependency screening does not establish justified exceptions, schedule dates or approved programme; approval held."
    if screening and screening.get("method_policy_state")!="BOUND_REVIEW_ONLY":
        return "Selected method screening is draft only while professional policy sources remain unbound; approval held."
    return None

def saved_review_currentness(db,global_db,project_id,run_id):
    """Return explicit currentness and historical decision, never mutate it."""
    result={"state":"REVIEW_REQUIRED","reason":"Saved work unavailable in this project.",
            "historical_decision":None,"can_approve":False,"can_export":False,"can_clarify":False}
    if db.project_id!=project_id:
        return result
    row=db.execute("SELECT state,query,payload_json FROM engineering_work_runs WHERE project_id=? AND run_id=?",
                   (project_id,run_id)).fetchone()
    if not row:return result
    latest=db.execute("SELECT decision FROM engineering_work_reviews WHERE project_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1",
                      (project_id,run_id)).fetchone()
    result["historical_decision"]=latest[0] if latest else None
    if result["historical_decision"] in ("REJECT","REVISE"):
        result.update(state="HISTORICAL",reason="Rejected or revision-requested. Start a new engineering request.")
        return result
    try:
        work=json.loads(row["payload_json"])
        if work.get("state")!=row["state"]:
            raise ValueError("Saved state does not match its payload.")
        if work["state"]!="PROPOSED" and not can_draft_clarification(work):
            result.update(state="UNRESOLVED",reason=str(work.get("reason") or "Incomplete work."))
            return result
        validate_current_work(db,global_db,project_id,row["query"],work)
        if work["state"]=="HOLD":
            result.update(state="CURRENT_CLARIFICATION",reason="Current source disagreement. Draft only; no approval.",can_clarify=True)
        else:
            result.update(state="CURRENT",reason="Current recorded evidence. Stage review only; not engineering certification.",
                          can_approve=not latest,can_export=True,
                          can_save_working=not latest,can_save_deliverables=bool(latest and latest[0]=="APPROVE"))
            held=explicit_draft_approval_hold(work)
            if held:result.update(reason=held,can_approve=False,can_save_deliverables=False)
    except (ValueError,OSError,KeyError,TypeError,ArithmeticError,RuntimeError,ImportError,sqlite3.Error) as exc:
        result.update(state="REVIEW_REQUIRED",reason=str(exc) or "Current evidence could not be verified.")
    return result


def record_engineering_review(db,global_db,project_id,run_id,decision,note,*,journeys,missing_message="No proposed engineering review."):
    """Single atomic human decision path used by every saved engineering route.

    Reject/Revise never promotes a result. An approval is a stage-only receipt
    after exact currentness checks, never professional certification. One final
    decision per run; further review requires a new request.
    """
    from src.application.services.engineering_context import require_same_context
    if decision not in ("APPROVE","REJECT","REVISE") or not isinstance(note,str) or not note.strip():
        raise ValueError("Specify review decision and reason.")
    if db.project_id!=project_id:
        raise ValueError("Wrong project for engineering review.")
    with db.transaction() as conn:
        row=conn.execute("SELECT state,query,payload_json FROM engineering_work_runs WHERE project_id=? AND run_id=?",(project_id,run_id)).fetchone()
        if not row or row[0]!="PROPOSED":
            raise ValueError(missing_message)
        work=json.loads(row[2])
        if (work.get("request_envelope",{}).get("journey") not in journeys
                or work.get("run_id")!=run_id or work.get("project_id")!=project_id
                or work.get("state")!="PROPOSED" or work.get("can_govern_truth") is not False):
            raise ValueError("Wrong or inconsistent saved review route.")
        prior=conn.execute("SELECT decision FROM engineering_work_reviews WHERE project_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1",
                           (project_id,run_id)).fetchone()
        if prior and prior[0] in ("REJECT","REVISE"):
            raise ValueError("Rejected or revision-requested work requires a new engineering request.")
        if decision=="APPROVE":
            held=explicit_draft_approval_hold(work)
            if held:raise ValueError(held)
            validate_current_work(db,global_db,project_id,row[1],work)
            require_same_context(conn,project_id,work["engineering_context"])
        if prior:
            raise ValueError("A stage decision is already recorded; start a new engineering request.")
        conn.execute("INSERT INTO engineering_work_reviews(run_id,project_id,decision,note,created_at) VALUES (?,?,?,?,?)",
                     (run_id,project_id,decision,note.strip(),db._ts()))
    return {"run_id":run_id,"decision":decision,"note":note.strip(),"can_govern_truth":False}
