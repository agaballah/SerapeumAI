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


def snapshot_scope_report(db,project_id):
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


def run_scope_report(db,global_db,project_id,query):
    task=EngineeringRequest(db,project_id,query,journey="SCOPE",intent="SCOPE_REPORT",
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
    inputs,result=snapshot_scope_report(db,project_id)
    if inputs!=work["inputs"] or result!=work["result"]:
        raise ValueError("Project scope evidence or inventory changed; regenerate the report.")


def review_scope_workflow(db,global_db,project_id,run_id,decision,note):
    if decision not in ("APPROVE","REJECT","REVISE") or not str(note).strip() or db.project_id!=project_id:
        raise ValueError("Specify current project review decision and reason.")
    row=db.execute("SELECT state,payload_json FROM engineering_work_runs WHERE project_id=? AND run_id=?",(project_id,run_id)).fetchone()
    if not row or row[0]!="PROPOSED":raise ValueError("No proposed scope review.")
    work=json.loads(row[1])
    if work.get("request_envelope",{}).get("journey")!="SCOPE":raise ValueError("Wrong review route.")
    from src.application.services.engineering_review_state import validate_current_work,require_approval_eligible
    with db.transaction() as conn:
        if decision=="APPROVE":
            require_approval_eligible(conn,project_id,run_id)
            validate_current_work(db,global_db,project_id,"",work)
            require_same_context(conn,project_id,work["engineering_context"])
        conn.execute("INSERT INTO engineering_work_reviews(run_id,project_id,decision,note,created_at) VALUES (?,?,?,?,?)",
                     (run_id,project_id,decision,str(note).strip(),db._ts()))
    return {"run_id":run_id,"decision":decision,"note":note,"can_govern_truth":False}
