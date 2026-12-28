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
COMMAND=re.compile(r'\s*(?:draft|prepare|create|issue|generate)\s+(?:an?\s+|the\s+)?(inspection request|ir|method statement)\s+for\s+"?([^"\r\n]{2,120}?)"?\s+at\s+"?([^"\r\n]{2,120}?)"?(?:\s+from\s+"([^"\r\n]{2,200})"(?:\s+page\s+([1-9][0-9]{0,3})\s+note\s+"([^\r\n]{12,1800})")?)?\s*\.?\s*$',re.I)


def site_draft_intent(query):
    return bool(INTENT.match(query))

def selected_native_site_draft_intent(query):
    """Only complete explicit PDF/page/passage draft selections may use
    partially read source material; source and method are revalidated below."""
    if not isinstance(query,str) or re.match(r"\s*issue\b",query,re.I):return False
    match=COMMAND.fullmatch(query)
    return bool(match and match[4] and match[4].casefold().endswith(".pdf") and match[5] and match[6])


def _selection(query):
    match=COMMAND.fullmatch(query)
    if not match:
        raise ValueError('Specify item and location, e.g. Draft inspection request for "Door D-01" at "Level 1" from "Spec.txt". For a selected PDF passage add page number and note with the complete exact sentence in quotes.')
    kind,item,location,source,page,quote=match.groups()
    return ("U07" if kind.casefold()=="method statement" else "U06",item.strip(),location.strip(),source,
            ({"page":int(page),"quote":quote} if page else None))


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


def _selected_pdf_source(db,project_id,item,filename,selection):
    """Exact current PDF source span for a restricted, unissued draft.

    Do not waive PARTIAL document/related-source holds or feed the excerpt
    into general retrieval. A deliberately selected, complete sentence can
    support a draft only after its original positioned chars are recaptured.
    """
    from src.application.services.drawing_note_review import _current
    from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
    from src.infra.services.document_reader_process import execute_document_review
    from src.engine.extractors.pdfium_vector_evidence import canonical
    page,quote=selection["page"],selection["quote"]
    def normalized(v):return " ".join(str(v).split())
    if not filename or not 1<=page<=4096 or not quote.strip().endswith((".","?","!")):
        raise ValueError("Select complete exact source sentence(s), named PDF and physical page.")
    if not re.search(r"(?<![\w-])"+re.escape(normalized(item))+r"(?![\w-])",normalized(quote),flags=re.I):
        raise ValueError("Selected passage does not explicitly name the requested item.")
    rows=db.execute("""SELECT DISTINCT fv.file_version_id,fv.source_path FROM file_versions fv
        JOIN file_registry fr ON fr.file_id=fv.file_id
        JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
        WHERE fr.project_id=? AND lower(fv.file_ext)='.pdf'""",(project_id,)).fetchall()
    candidates=[r for r in rows if Path(r["source_path"].replace("\\","/")).name.casefold()==filename.casefold()]
    if len(candidates)!=1:raise ValueError("Selected current PDF filename is missing or ambiguous.")
    vid=candidates[0]["file_version_id"]
    row,run,archive=_current(db,vid,{".pdf"})
    stored=read_page(db,vid,page)
    if stored.get("status")!="NATIVE_TEXT_CAPTURED":
        raise ValueError("Exact native source page text capture unavailable; no OCR substitution.")
    locator=locate_native_quote(stored,quote)
    if locator.get("status")!="EXACT_NATIVE_QUOTE":
        raise ValueError("Selected exact source passage is not unique or positioned on the chosen page.")
    a,b=locator["char_start"],locator["char_end_exclusive"];chars=stored["characters"]
    before="".join(c["text"] for c in chars[:a]).rstrip()
    if before and before[-1] not in ".?!":
        raise ValueError("Select the complete sentence from its source boundary, not a fragment.")
    literal="".join(c["text"] for c in chars[a:b])
    if normalized(literal)!=normalized(quote):
        raise ValueError("Native source literal differs from the supplied passage.")
    fresh,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_source_manifests","page":page})
    def stable(m):return {k:v for k,v in m.items() if k not in ("run_id","first_ordinal")}
    if canonical(stable(fresh["text_manifest"]))!=canonical(stable(stored["manifest"])):
        raise ValueError("Stored native text differs from the exact current archived source.")
    return [{"field":"selected project requirement","doc_id":None,"block_id":None,
             "source_path":row["source_path"],"file_version_id":vid,"source_sha256":row["sha256"],
             "archive_relpath":row["archive_relpath"],"location":f"Physical PDF page {page} | native chars {a}-{b}",
             "quote":literal,"classification":"SELECTED_NATIVE_PASSAGE_REVIEW_ONLY","extraction_status":run["status"],
             "source_locator":locator,"source_scope":"SELECTED_PASSAGE_ONLY_RELATED_EVIDENCE_NOT_RESOLVED"}]


def selected_site_hold_points(db,inputs):
    """Literal complete negative/conditional source requirements only.

    Split only supported full sentences and independently locate each exact
    literal within the already selected quote; never infer approval or the
    actual condition from the selected method.
    """
    from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
    out=[]
    for source in inputs:
        loc=source["source_locator"];stored=read_page(db,source["file_version_id"],loc["page_no"])
        literal=" ".join(source["quote"].split())
        for sentence in re.split(r'(?<=[.!?])\s+(?=[A-Z])',literal):
            m=re.fullmatch(r'((?:No\s+.+?\s+shall\s+.+?|.+?\s+shall\s+not\s+.+?))\s+until\s+(.+[.!?])',sentence,re.I)
            if not m:continue
            region=locate_native_quote(stored,sentence)
            if region.get("status")!="EXACT_NATIVE_QUOTE" or not loc["char_start"]<=region["char_start"]<region["char_end_exclusive"]<=loc["char_end_exclusive"]:
                raise ValueError("Exact selected conditional passage not uniquely source-located.")
            out.append({"condition_id":len(out)+1,"file_version_id":source["file_version_id"],"source_sha256":source["source_sha256"],"page":loc["page_no"],"char_start":region["char_start"],"char_end_exclusive":region["char_end_exclusive"],"exact_sentence":sentence,"prohibited_work_literal":m[1],"until_condition_literal":m[2],"evidence_status":"HOLD_ACTUAL_INSPECTION_APPROVAL_NOT_VERIFIED","authority":"SOURCE_CONDITIONAL_REQUIREMENT_REVIEW_ONLY"})
    return out

def snapshot_site_draft(db,global_db,project_id,query):
    journey,item,location,filename,selection=_selection(query)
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
    inputs=_selected_pdf_source(db,project_id,item,filename,selection) if selection else _sources(db,project_id,item,filename)
    title="DRAFT INSPECTION REQUEST — NOT ISSUED" if journey=="U06" else "DRAFT METHOD STATEMENT — NOT FOR EXECUTION"
    lines=[title,"Item: "+item,"Location: "+location+" (engineer supplied; verify)",
           f"Engineering context: {ctx['role']} | {ctx['discipline']} | {ctx['stage']} / {ctx['substage']}",
           "Status: Preliminary source review only. No work readiness, inspection acceptance or authorization implied.",
           "","Current project requirement observations:"]
    for row in inputs:
        source_name=Path(row["source_path"].replace("\\","/")).name
        # Keep the raw native literal in inputs; normalize display line
        # endings in this new selected-passage draft so Word/TXT agree.
        displayed=row["quote"].replace("\r\n","\n").replace("\r","\n") if selection else row["quote"]
        lines.extend([f"- {source_name} | {row['location']} | Version {row['source_sha256']}",displayed])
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
    if selection:
        open_fields.append("Full project/related source coverage, conflicting requirements and reference-edition applicability")
    lines.extend(["Engineer to complete and verify before issuing:",*["- "+x+" [NOT VERIFIED]" for x in open_fields],
                  "No instruction to proceed, sign off, or issue this draft is implied."])
    summary={"summary":"Preliminary unissued inspection request draft." if journey=="U06" else "Preliminary method statement draft; not for execution.",
             "draft_title":title,"item":item,"location":location,"location_authority":"ENGINEER_INPUT_UNVERIFIED",
             "draft_text":"\n".join(lines)+"\n","unverified_fields":open_fields,"can_govern_truth":False}
    if selection:summary["comparison_scope"]="SELECTED_NATIVE_PDF_SITE_DRAFT"
    from src.application.services.task_interpretation import current_interpretation
    if selection and (current_interpretation() or {}).get("basis")=="MODEL_SELECTED_APPROVED_SITE_SCENARIO":
        register=selected_site_hold_points(db,inputs)
        summary["conditional_requirement_register"]=register
        summary["conditional_register_scope"]="Explicit selected source negative/conditional sentences only; no inferred hold point or actual approval."
        if register:
            summary["draft_text"]+="\nSelected explicit conditional requirements — actual evidence held:\n"
            for row in register:
                summary["draft_text"]+=f"- {row['exact_sentence']} | Physical page {row['page']}, native chars {row['char_start']}-{row['char_end_exclusive']} | [NOT VERIFIED]\n"
    return journey,inputs,refs,summary


def run_site_draft(db,global_db,project_id,query):
    guess="U07" if "method statement" in query.casefold() else "U06"
    task=EngineeringRequest(db,project_id,query,global_db=global_db,journey=guess,intent="SITE_DRAFT",
                            deliverable="Unissued site engineering draft",allowed_tools=(),max_calls=0)
    ctx=get_engineering_context(db,project_id);inputs=[];refs=[];result=None
    def finish(state,reason):
        payload={"run_id":task.run_id,"project_id":project_id,"state":state,"reason":reason,
                 "engineering_context":ctx,"inputs":inputs,"references":refs,"tool_results":[],
                 "result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,payload,classification="SITE_DRAFT_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",
                    holds=result["unverified_fields"] if state=="PROPOSED" else [reason])
        response={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,
                  "engineering_work_run":payload,"citations":[{"source_path":x["source_path"],"file_version_id":x["file_version_id"],"location":x["location"],"authority":"support_only",**({"page_no":x["source_locator"]["page_no"],"source_locator":x["source_locator"]} if x.get("source_locator") else {})} for x in inputs]}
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
    from src.application.services.task_interpretation import interpretation_context
    with interpretation_context(work.get("request_envelope",{}).get("task_interpretation")):
        journey,inputs,refs,result=snapshot_site_draft(db,global_db,project_id,query)
    if (journey,inputs,refs,result)!=(work["request_envelope"]["journey"],work["inputs"],work["references"],work["result"]):
        raise ValueError("Project requirement or adopted site method changed; regenerate draft.")


def review_site_draft(db,global_db,project_id,run_id,decision,note):
    from src.application.services.engineering_review_state import record_engineering_review
    return record_engineering_review(db,global_db,project_id,run_id,decision,note,
                                     journeys=('U06', 'U07'),missing_message='No proposed site draft.')

