"""Bounded preliminary project scope report from exact current native clauses.

Same engineering request, review and dossier pipeline as U01–U05.
No inference of contract hierarchy or scope completeness.
"""
import hashlib
import json
import re
from pathlib import Path
from src.application.services.scope_evidence import retrieve_scope_candidates, _score
from src.application.services.fact_source_review import _native_location, _normal
from src.application.services.engineering_context import get_engineering_context,validate_current_context,require_same_context
from src.application.services.engineering_request import EngineeringRequest

COMMAND=re.compile(r"\s*(?:create|prepare|generate|draft|export)\s+(?:a\s+|the\s+)?(?:preliminary\s+)?(?:project\s+)?scope(?:\s+of\s+work)?\s+(?:report|summary|register)(?:\s+(?:as|in)\s+(?:word(?:\s+and\s+excel)?|excel(?:\s+and\s+word)?))?\s*[.!]?\s*$",re.I)


def scope_report_intent(query):
    return bool(COMMAND.fullmatch(query))

def bounded_scope_report_command(query):
    """Exact harmless wording only; do not drop named source or extra actions."""
    if scope_report_intent(query):return query
    q=re.sub(r"^\s*please\s+","",query,flags=re.I).strip()
    if scope_report_intent(q):return q
    if re.fullmatch(r"(?:give me|prepare|create) (?:a |the )?(?:word and excel|excel and word) (?:scope report|report (?:on|of) (?:the )?(?:scope of work|project scope))[.!]?",q,re.I):
        return "Create project scope report as Word and Excel."
    return None


def snapshot_scope_report(db,project_id,*,legacy=False,authored_only=False):
    if db.project_id!=project_id:
        raise ValueError("Exact mounted project is required.")
    inventory=[dict(r) for r in db.execute("""
        SELECT d.abs_path,d.file_hash,er.status
        FROM documents d LEFT JOIN file_versions fv
          ON fv.source_path=d.abs_path AND fv.sha256=d.file_hash
        LEFT JOIN file_registry fr ON fr.file_id=fv.file_id AND fr.project_id=d.project_id
        LEFT JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs
                                                  WHERE file_version_id=fv.file_version_id)
        WHERE d.project_id=? AND (fv.file_id IS NULL OR fr.project_id=d.project_id)
        ORDER BY d.abs_path,d.file_hash
        """,(project_id,))]
    # Exact current project inventory changes invalidate this selected-scope
    # report even if a previously selected document is unchanged.
    digest=hashlib.sha256(json.dumps(inventory,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    if not legacy:
        from src.application.services.scope_evidence import authored_scope_sections
        authored,holds=authored_scope_sections(db,project_id)
        if authored:
            # Explicitly include the registered-file coverage and nonselected
            # sources. This is never an exhaustive cross-document obligation
            # or a conflict-resolution decision.
            from src.infra.persistence.original_archive import current_mounted_source_matches
            selected={i["source_path"] for i in authored}
            coverage=[]
            for r in inventory:
                state=r["status"] or "NOT_READ"
                if not current_mounted_source_matches(db.root_dir,r["abs_path"],r["file_hash"]):
                    state="LIVE_SOURCE_CHANGED_OR_UNAVAILABLE"
                coverage.append({"source":Path(r["abs_path"].replace("\\","/")).name,
                                 "source_sha256":r["file_hash"],"intake_status":state,
                                 "scope_evidence":"SELECTED_SECTION_ONLY" if r["abs_path"] in selected and state in ("SUCCESS","PARTIAL") else "NOT_ESTABLISHED"})
            if any(r["source_path"] in selected and not current_mounted_source_matches(db.root_dir,r["source_path"],r["source_sha256"]) for r in authored):
                raise ValueError("Selected scope source changed before review.")
            return authored,{"summary":"Preliminary authored scope excerpts. Completeness and governing document status are not established; verify other documents, exclusions, contradictions and addenda.",
                "comparison_scope":"AUTHORED_SCOPE_SECTION_REVIEW_V1","inventory_sha256":digest,
                "current_document_count":len(inventory),"successful_extraction_count":sum(c["intake_status"]=="SUCCESS" for c in coverage),
                "selected_statement_count":len(authored),"selected_document_count":len(selected),
                "coverage":coverage,"source_holds":holds,"can_govern_truth":False,
                "statements":[{"source":Path(r["source_path"].replace("\\","/")).name,"location":r["location"],
                               "status":r["classification"],"statement":r["quote"],"section_boundary":r["section_boundary"]} for r in authored]}
        if authored_only:
            return [],None
    inputs=[]
    for row in retrieve_scope_candidates(db,project_id,limit=60,native_only=True,report=True):
        if _score(row)[0]==0:
            continue
        raw=db.execute("SELECT p.*,fv.file_ext FROM pdf_pages p JOIN file_versions fv ON fv.file_version_id=p.file_version_id WHERE p.file_version_id=? AND p.page_no=?",
                       (row["file_version_id"],row["page_index"]+1)).fetchone()
        if not raw:
            continue
        raw=dict(raw);location=_native_location(raw)
        if not location or not _normal(row["text"]) or _normal(row["text"]) not in _normal(raw["text_content"]):
            continue
        name=Path(row["source_path"].replace("\\","/")).name
        text=row["text"]
        label="POSSIBLE_EXCLUSION_OR_DRAFT" if re.search(r"\b(?:draft|exclude|exclusion)\b|استبعاد|غير مشمول|لا يشمل|مسودة",name+" "+text,re.I) else "SOURCE_STATEMENT_NOT_GOVERNING"
        inputs.append({"field":"scope statement","doc_id":row["doc_id"],"block_id":row["block_id"],
                       "source_path":row["source_path"],"file_version_id":row["file_version_id"],
                       "source_sha256":row["sha256"],"archive_relpath":row["archive_relpath"],
                       "location":location,"quote":text,"classification":label})
    if not inputs:
        raise ValueError("No current native operative scope clauses were identified; no scope report generated.")
    summary={"summary":"Preliminary selected scope evidence only. Completeness and governing document status are not established; verify issued scope and addenda.",
             "inventory_sha256":digest,"current_document_count":len(inventory),
             "successful_extraction_count":sum(r["status"]=="SUCCESS" for r in inventory),
             "selection_limit":60,"selected_statement_count":len(inputs),"selected_document_count":len({r["source_path"] for r in inputs}),
             "statements":[{"source":Path(r["source_path"].replace("\\","/")).name,"location":r["location"],"status":r["classification"],"statement":r["quote"]} for r in inputs],
             "can_govern_truth":False}
    return inputs,summary


def authored_scope_answer(db,project_id):
    inputs,result=snapshot_scope_report(db,project_id,authored_only=True)
    if not inputs:return None
    lines=[result["summary"],""]
    for statement in result["statements"][:4]:
        lines.append(statement["source"]+" | "+statement["location"]+":")
        lines.append(statement["statement"].replace("\r\n","\n").replace("\r","\n"))
        if statement["status"]=="POSSIBLE_EXCLUSION_OR_DRAFT":
            lines.append("Possible exclusion, condition or draft — verify before use.")
    if len(inputs)>4:lines.append("Additional selected scope excerpts are available in the scope report.")
    lines.extend(["","Registered file coverage:"]+[f"- {c['source']}: {c['intake_status']} / {c['scope_evidence']}" for c in result["coverage"][:20]])
    if len(result["coverage"])>20:lines.append("Additional registered files are listed in the scope report.")
    if result["source_holds"]:lines.append("Some candidate source excerpts could not be checked; see scope report.")
    lines.append("No conclusion that unlisted work is excluded. Conflicting requirements and contractual priority remain for engineer review.")
    answer="\n".join(lines)
    # Use the existing answer/evidence UI with exact source buttons rather
    # than treating selected native text as model synthesis or certified facts.
    items=[{"chip":"Authored scope excerpt","text":r["quote"],"details":r["location"]+" | "+r["source_sha256"],
            "source":{k:r[k] for k in ("source_path","file_version_id","source_sha256")},
            "page_no":(r.get("source_locator") or {}).get("page_no")} for r in inputs]
    presentation={"main_answer_text":answer,"summary_block":{"text":answer},
                  "source_basis_banner":"Verified native source sections; scope review only.",
                  "details_copy_text":answer,"copy_text":answer,
                  "sections":[{"title":"Exact authored scope evidence","kind":"extracted","items":items}]}
    return {"answer":answer,"answer_presentation":presentation,"mode":"answered","supporting_only":True,
            "compliance_status":"AUTHORED_SCOPE_REVIEW_ONLY","scope_review":result,
            "citations":[{"source_path":r["source_path"],"file_version_id":r["file_version_id"],"location":r["location"],
                          "authority":"support_only",**({"page_no":r["source_locator"]["page_no"],"source_locator":r["source_locator"]} if r.get("source_locator") else {})} for r in inputs]}


def run_scope_report(db,global_db,project_id,query):
    task=EngineeringRequest(db,project_id,query,global_db=global_db,journey="SCOPE",intent="SCOPE_REPORT",
                            deliverable="Preliminary source-linked project scope report",allowed_tools=(),max_calls=0)
    ctx=get_engineering_context(db,project_id)
    inputs=[];result=None
    def finish(state,reason):
        payload={"run_id":task.run_id,"project_id":project_id,"state":state,"reason":reason,
                 "engineering_context":ctx,"inputs":inputs,"references":[],"tool_results":[],
                 "result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,payload,classification="SOURCE_SCOPE_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",
                    holds=["Completeness and governing scope not established."] if state=="PROPOSED" else [reason])
        answer=reason
        response={"answer":answer,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,
                  "engineering_work_run":payload,"citations":[{"source_path":r["source_path"],"file_version_id":r["file_version_id"],"location":r["location"],"authority":"support_only"} for r in inputs]}
        if state=="PROPOSED":
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:
                receipt=export_engineering_dossier(db,global_db,project_id,task.run_id,project_output="Working")
                response["artifact_receipt"]=receipt
                response["answer"]+=" Word and Excel scope draft: "+receipt["relative_path"]+"."
            except (ValueError,OSError,TypeError,KeyError) as exc:
                response["answer"]+=" Saved review retained; draft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):
        return finish("HOLD","Configure Engineering context first.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"SCOPE","algorithm":"bounded bilingual exact current native source retrieval"})
    try:
        inputs,result=snapshot_scope_report(db,project_id)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,authority_holds=["No contractual hierarchy or full coverage established."])
        task.advance("EXECUTING")
        if get_engineering_context(db,project_id)!=ctx or snapshot_scope_report(db,project_id)!=(inputs,result):
            raise ValueError("Project scope evidence changed during report creation.")
        task.advance("CHECKED",checks=[{"check":"current archive, scope excerpts and inventory","status":"PASS"},
                                      {"check":"scope completeness and hierarchy","status":"REVIEW_ONLY"}])
        return finish("PROPOSED",result["summary"])
    except (ValueError,OSError,KeyError,TypeError) as exc:
        return finish("HOLD",str(exc))


def validate_saved_scope(db,project_id,work):
    inputs,result=snapshot_scope_report(db,project_id,legacy=work["result"].get("comparison_scope")!="AUTHORED_SCOPE_SECTION_REVIEW_V1")
    if inputs!=work["inputs"] or result!=work["result"]:
        raise ValueError("Project scope evidence or inventory changed; regenerate the report.")


def review_scope_workflow(db,global_db,project_id,run_id,decision,note):
    from src.application.services.engineering_review_state import record_engineering_review
    return record_engineering_review(db,global_db,project_id,run_id,decision,note,
                                     journeys=('SCOPE',),missing_message='No proposed scope review.')

