"""Source-backed, unissued inspection request and method statement drafts.

No prescribed construction steps, work-readiness claims, or professional
certification. Exact adopted method and project excerpts are observations.
"""
import json
import re
from pathlib import Path
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.engineering_context import get_engineering_context,validate_current_context,require_same_context
from src.application.services.procedure_catalog import status as method_status
from src.application.services.fact_source_review import _native_location,_normal,compare_selected_block

INTENT=re.compile(r"\s*(?:draft|prepare|create|issue|generate)\s+(?:an?\s+|the\s+)?(?:inspection request|ir|method statement)\b",re.I)
COMMAND=re.compile(r'\s*(?:draft|prepare|create|issue|generate)\s+(?:an?\s+|the\s+)?(inspection request|ir|method statement)\s+for\s+"?([^"\r\n]{2,120}?)"?\s+at\s+"?([^"\r\n]{2,120}?)"?(?:\s+from\s+"([^"\r\n]{2,200})")?\s*\.?\s*$',re.I)


def site_draft_intent(query):
    return bool(INTENT.match(query))


def _selection(query):
    match=COMMAND.fullmatch(query)
    if not match:
        raise ValueError('Specify the item and location, e.g. Draft inspection request for "Door D-01" at "Level 1" from "Spec.txt".')
    kind,item,location,source=match.groups()
    return ("U07" if kind.casefold()=="method statement" else "U06",item.strip(),location.strip(),source)


def _sources(db,project_id,item,filename):
    # Explicit item literal match preserves exact IDs and scope. A filename
    # constrains source selection, never a path outside the current project.
    needle=_normal(item).casefold()
    pattern=re.compile(r"(?<![\w-])"+re.escape(needle)+r"(?![\w-])")
    rows=db.search_current_evidence(item,project_id=project_id,limit=32,native_only=True)
    result=[]
    for row in rows:
        if filename and Path(row["source_path"].replace("\\","/")).name.casefold()!=filename.casefold():
            continue
        if not pattern.search(_normal(row["text"]).casefold()):
            continue
        raw=db.execute("SELECT p.*,fv.file_ext FROM pdf_pages p JOIN file_versions fv ON fv.file_version_id=p.file_version_id WHERE p.file_version_id=? AND p.page_no=?",
                       (row["file_version_id"],row["page_index"]+1)).fetchone()
        if not raw or not _native_location(dict(raw)):
            continue
        evidence={"field":"project requirement","doc_id":row["doc_id"],"block_id":row["block_id"],
                  "source_path":row["source_path"],"file_version_id":row["file_version_id"],
                  "source_sha256":row["sha256"],"archive_relpath":row["archive_relpath"],
                  "location":_native_location(dict(raw)),"quote":row["text"],"classification":"NATIVE_SOURCE_UNCERTIFIED"}
        compared=compare_selected_block(db,project_id,evidence)
        if compared["status"]!="REVIEW_ONLY":
            raise ValueError("Related project requirement is conflicting or incomplete; review current source evidence before drafting.")
        result.append(evidence)
        if len(result)==12:
            break
    if not result:
        raise ValueError("No exact current native project requirement matched the identified work item and source.")
    return result


def snapshot_site_draft(db,global_db,project_id,query):
    journey,item,location,filename=_selection(query)
    ctx=get_engineering_context(db,project_id)
    if not validate_current_context(ctx):
        raise ValueError("Configure Engineering context first.")
    if journey=="U06" and ctx["stage"] not in ("CONSTRUCTION","OPERATIONS_MAINTENANCE"):
        raise ValueError("An inspection request draft requires a current construction or operations/maintenance context.")
    method=method_status(db,global_db,project_id,journey)
    if method["state"]!="BOUND_REVIEW_ONLY":
        raise ValueError("Adopt current exact procedure and code-of-practice/ethics sources in Engineering Methods: "+"; ".join(method["holds"]))
    source=method["binding"]["source"]
    refs=[{**source,"standard_title":source["code"],"path":source["locator"],"method_quote":source["excerpt"]}]
    inputs=_sources(db,project_id,item,filename)
    title="DRAFT INSPECTION REQUEST — NOT ISSUED" if journey=="U06" else "DRAFT METHOD STATEMENT — NOT FOR EXECUTION"
    lines=[title,"Item: "+item,"Location: "+location+" (engineer supplied; verify)",
           f"Engineering context: {ctx['role']} | {ctx['discipline']} | {ctx['stage']} / {ctx['substage']}",
           "Status: Preliminary source review only. No work readiness, inspection acceptance or authorization implied.",
           "","Current project requirement observations:"]
    for row in inputs:
        source_name=Path(row["source_path"].replace("\\","/")).name
        lines.extend([f"- {source_name} | {row['location']} | Version {row['source_sha256']}",row["quote"]])
    lines.extend(["","Engineer-adopted method source (exact quote; applicability to this item requires review):",
                  f"{source['code']} | edition {source['edition']} | {source['locator']} | SHA-256 {source['source_sha256']}",
                  source["excerpt"],""])
    if journey=="U06":
        open_fields=["Inspection number/date/time and addressee",
                     ("Asset operating/isolation status and actual maintenance inspection readiness" if ctx["stage"]=="OPERATIONS_MAINTENANCE" else "Actual work completion/readiness status"),
                     "Issued drawing/ITP and relevant hold or witness points","Test records and actual inspection/acceptance outcome"]
    else:
        open_fields=["Verified work sequence and site constraints","Personnel, plant, materials and resources",
                     "Project-specific risk assessment, permit and safety controls","Inspection and testing plan, acceptance criteria and authorization"]
    lines.extend(["Engineer to complete and verify before issuing:",*["- "+x+" [NOT VERIFIED]" for x in open_fields],
                  "No instruction to proceed, sign off, or issue this draft is implied."])
    summary={"summary":"Preliminary unissued inspection request draft." if journey=="U06" else "Preliminary method statement draft; not for execution.",
             "draft_title":title,"item":item,"location":location,"location_authority":"ENGINEER_INPUT_UNVERIFIED",
             "draft_text":"\n".join(lines)+"\n","unverified_fields":open_fields,"can_govern_truth":False}
    return journey,inputs,refs,summary


def run_site_draft(db,global_db,project_id,query):
    guess="U07" if "method statement" in query.casefold() else "U06"
    task=EngineeringRequest(db,project_id,query,journey=guess,intent="SITE_DRAFT",
                            deliverable="Unissued site engineering draft",allowed_tools=(),max_calls=0)
    ctx=get_engineering_context(db,project_id);inputs=[];refs=[];result=None
    def finish(state,reason):
        payload={"run_id":task.run_id,"project_id":project_id,"state":state,"reason":reason,
                 "engineering_context":ctx,"inputs":inputs,"references":refs,"tool_results":[],
                 "result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,payload,classification="SITE_DRAFT_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",
                    holds=result["unverified_fields"] if state=="PROPOSED" else [reason])
        response={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,
                  "engineering_work_run":payload,"citations":[{"source_path":x["source_path"],"file_version_id":x["file_version_id"],"location":x["location"],"authority":"support_only"} for x in inputs]}
        if state=="PROPOSED":
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:
                receipt=export_engineering_dossier(db,global_db,project_id,task.run_id,project_output="Working")
                response["artifact_receipt"]=receipt;response["answer"]+=" Word draft and evidence register: "+receipt["relative_path"]
            except (ValueError,OSError,KeyError,TypeError) as exc:
                response["answer"]+=" Draft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):
        return finish("HOLD","Configure Engineering context first.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":guess,"algorithm":"Exact current native project requirement and adopted method; draft-only"})
    try:
        journey,inputs,refs,result=snapshot_site_draft(db,global_db,project_id,query)
        if journey!=guess:raise ValueError("Site draft type mismatch.")
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="BOUND_REVIEW_ONLY",
                     authority_holds=["Item location and actual execution/inspection status remain unverified."])
        task.advance("EXECUTING")
        if get_engineering_context(db,project_id)!=ctx or snapshot_site_draft(db,global_db,project_id,query)!=(journey,inputs,refs,result):
            raise ValueError("Current project requirement or adopted method changed during draft generation.")
        task.advance("CHECKED",checks=[{"check":"exact source and adopted method bindings","status":"PASS"},
                                      {"check":"actual applicability and site fields","status":"REVIEW_ONLY"}])
        return finish("PROPOSED",result["summary"])
    except (ValueError,OSError,KeyError,TypeError) as exc:
        return finish("HOLD",str(exc))


def validate_saved_site_draft(db,global_db,project_id,query,work):
    if not query:
        query=db.execute("SELECT query FROM engineering_work_runs WHERE run_id=? AND project_id=?",
                         (work["run_id"],project_id)).fetchone()[0]
    journey,inputs,refs,result=snapshot_site_draft(db,global_db,project_id,query)
    if (journey,inputs,refs,result)!=(work["request_envelope"]["journey"],work["inputs"],work["references"],work["result"]):
        raise ValueError("Project requirement or adopted site method changed; regenerate draft.")


def review_site_draft(db,global_db,project_id,run_id,decision,note):
    if decision not in ("APPROVE","REJECT","REVISE") or not str(note).strip() or db.project_id!=project_id:
        raise ValueError("Specify current project review decision and reason.")
    row=db.execute("SELECT state,payload_json,query FROM engineering_work_runs WHERE project_id=? AND run_id=?",(project_id,run_id)).fetchone()
    if not row or row[0]!="PROPOSED":raise ValueError("No proposed site draft.")
    work=json.loads(row[1])
    if work.get("request_envelope",{}).get("journey") not in ("U06","U07"):raise ValueError("Wrong site draft route.")
    from src.application.services.engineering_review_state import validate_current_work,require_approval_eligible
    with db.transaction() as conn:
        if decision=="APPROVE":
            require_approval_eligible(conn,project_id,run_id)
            validate_current_work(db,global_db,project_id,row[2],work)
            require_same_context(conn,project_id,work["engineering_context"])
        conn.execute("INSERT INTO engineering_work_reviews(run_id,project_id,decision,note,created_at) VALUES (?,?,?,?,?)",
                     (run_id,project_id,decision,str(note).strip(),db._ts()))
    return {"run_id":run_id,"decision":decision,"note":note,"can_govern_truth":False}
