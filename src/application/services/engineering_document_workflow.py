"""Bounded read-only document revision comparison for the mounted engineer chat.

Exact same-logical-file native text revisions only. No geometric comparison,
contractual determination, original mutation, or model-generated differences.
"""
import difflib
import json
import re
from pathlib import Path

from src.application.services.engineering_request import EngineeringRequest
from src.application.services.engineering_context import get_engineering_context,validate_current_context,require_same_context
from src.application.services.engineering_quantity_workflow import project_phases
from src.application.services.file_inspector_presentation import verified_inspector_archive
from src.application.services.procedure_catalog import status as procedure_status

MAX_LINES=1500
MAX_CHARS=250000
MAX_CHANGE_LINES=300

def revision_intent(query):
    q=query.casefold()
    return bool(re.search(r"\b(compare|difference|changes|changed)\b|قارن|مقارنة|تغييرات",q) and
                 (re.search(r"\b(revision|revisions|issue|version|versions)\b|الإصدار|الاصدار|النسخة",q) or
                  (re.search(r"\b(document|drawing|specification|file)\b|مستند|لوحة|مواصفة|ملف|\.(pdf|txt)\b",q) and
                   re.search(r"\b(prior|previous|latest|current)\b|السابق|القديم|الحالي|الأحدث",q))))

def _versions(db,project_id,query):
    rows=[dict(x) for x in db.execute("""SELECT fv.*,fr.project_id AS registry_project_id FROM file_versions fv
        JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fr.project_id=?
        ORDER BY fv.imported_at DESC,fv.rowid DESC""",(project_id,)).fetchall()]
    groups={}
    for row in rows: groups.setdefault(row["file_id"],[]).append(row)
    q=query.casefold().replace("\\","/")
    exact=[v for v in groups.values() if str(v[0]["source_path"]).casefold().replace("\\","/") in q]
    named=[v for v in groups.values() if Path(str(v[0]["source_path"]).replace("\\","/")).name.casefold() in q]
    candidates=exact or named
    if not candidates:
        # An explicit filename or unsupported drawing type must not silently
        # select another document because it happens to have two revisions.
        if re.search(r"\.[a-z0-9]{2,5}\b",q):
            raise ValueError("Named source not found in this project")
        candidates=[v for v in groups.values() if len(v)>=2]
    if len(candidates)!=1:
        raise ValueError("Identify one logical document; multiple or no revision sets match.")
    versions=candidates[0]
    if len(versions)<2:
        raise ValueError("Prior revision unavailable for the selected document.")
    current,prior=versions[:2]
    if current["source_path"]!=prior["source_path"] or current["file_version_id"]==prior["file_version_id"]:
        raise ValueError("Two distinct revisions of the same logical file are required.")
    if not db.execute("""SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?""",
                      (project_id,current["source_path"],current["sha256"])).fetchone():
        raise ValueError("Latest registered revision is not current or extraction is pending.")
    return prior,current

def _read(db,row):
    status=db.execute("SELECT status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",
                      (row["file_version_id"],)).fetchone()
    if not status or status[0]!="SUCCESS":
        raise ValueError("Exact revision has missing/partial native extraction: "+row["source_path"])
    archive=verified_inspector_archive(db,row)
    ext=str(row.get("file_ext") or "").lower().lstrip(".")
    result=[]
    if ext=="txt":
        for line,text in enumerate(archive.read_text(encoding="utf-8-sig").splitlines(),1):
            result.append({"location":f"Line {line}","text":text})
    elif ext=="pdf":
        import fitz
        with fitz.open(str(archive)) as doc:
            for page_no,page in enumerate(doc,1):
                text=page.get_text("text")
                if not text.strip():
                    raise ValueError("Text-free PDF page; visual comparison not qualified.")
                for line,contents in enumerate(text.splitlines(),1):
                    result.append({"location":f"PDF page {page_no}, native text line {line}","text":contents})
    else:
        raise ValueError("Revision comparison supports native TXT and native-text PDF only; geometry/office formats not yet qualified.")
    if not result or len(result)>MAX_LINES or sum(len(r["text"]) for r in result)>MAX_CHARS:
        raise ValueError("Native comparison empty or exceeds bounded line/text limit; no truncated register.")
    return result

def _identity(row,role):
    return {"field":role,"file_version_id":row["file_version_id"],"source_path":row["source_path"],"source_sha256":row["sha256"],
            "archive_relpath":row["archive_relpath"],"quote":"Exact native text revision, see issue register","location":"Versioned original",
            "classification":"NATIVE_SOURCE_UNCERTIFIED"}

def _compare(before,after):
    old=[r["text"] for r in before];new=[r["text"] for r in after]
    opcodes=difflib.SequenceMatcher(None,old,new,autojunk=False).get_opcodes()
    changes=[];rebuilt=[];count=0
    for op,a,b,c,d in opcodes:
        if op=="equal":
            rebuilt.extend(old[a:b]);continue
        rebuilt.extend(new[c:d]);count+=(b-a)+(d-c)
        if count>MAX_CHANGE_LINES:
            raise ValueError("Change register exceeds validated bound; no truncated result.")
        changes.append({"issue_id":len(changes)+1,"change":op.upper(),"prior":before[a:b],"current":after[c:d],
                        "classification":"OBSERVED_TEXT_DIFFERENCE_REVIEW_ONLY","decision":"UNRESOLVED",
                        "hold":"Engineer check document hierarchy, applicability and impact."})
    if rebuilt!=new:
        raise ValueError("Independent full text reconstruction check failed.")
    return changes

def run_revision_workflow(db,global_db,project_id,query):
    task=EngineeringRequest(db,project_id,query,journey="U02",intent="REVISION_COMPARISON",
                            deliverable="Source-linked native text change register",allowed_tools=(),max_calls=0)
    ctx=get_engineering_context(db,project_id);inputs=[];result=None
    def finish(state,reason):
        payload={"run_id":task.run_id,"project_id":project_id,"engineering_context":ctx,"phase":(ctx or {}).get("stage"),
                 "formula_id":"U02 revision comparison","state":state,"reason":reason,"inputs":inputs,"references":[],
                 "tool_results":[],"result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,payload,classification="OBSERVED_TEXT_DIFFERENCE_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",
                    holds=[reason] if state=="HOLD" else task.data.get("authority_holds",[]))
        answer=reason
        if state=="PROPOSED":
            for issue in result["issues"]:
                answer+=f"\n\n#{issue['issue_id']} {issue['change']} — review required"
                for which in ("prior","current"):
                    source=inputs[0 if which=="prior" else 1]
                    for line in issue[which]:
                        answer+=f"\n{which}: {line['location']} | {line['text']} | {source['file_version_id']}"
            if task.data.get("authority_holds"):
                answer+="\nProfessional applicability unresolved: "+"; ".join(task.data["authority_holds"])
        return {"answer":answer,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,
                "engineering_work_run":payload,"citations":[{"source_path":x["source_path"],"file_version_id":x["file_version_id"],
                                                              "location":x["location"],"authority":"support_only"} for x in inputs]}
    if not validate_current_context(ctx):
        return finish("HOLD","Configure Engineering context before reviewing revisions.")
    phases=project_phases(query)
    if len(phases)>1 or (phases and phases[0]!=ctx["stage"]):
        return finish("HOLD","Requested stage conflicts with the saved Engineering context.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U02","algorithm":"exact native line comparison v1"})
    try:
        prior,current=_versions(db,project_id,query)
        inputs.extend((_identity(prior,"previous"),_identity(current,"current")))
        before,after=_read(db,prior),_read(db,current)
        method=procedure_status(db,global_db,project_id,"U02") if global_db else {"state":"HOLD","holds":["No professional reference library"]}
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority=method["state"],authority_holds=method["holds"])
        task.advance("EXECUTING")
        changes=_compare(before,after)
        # Re-resolve registered version identity and verify both immutable
        # archives before storing a result; unrelated same names never merge.
        p2,c2=_versions(db,project_id,query)
        if (p2["file_version_id"],c2["file_version_id"])!=(prior["file_version_id"],current["file_version_id"]) or get_engineering_context(db,project_id)!=ctx:
            raise ValueError("Source revision or engineering context changed during comparison.")
        verified_inspector_archive(db,p2);verified_inspector_archive(db,c2)
        task.advance("CHECKED",checks=[{"check":"same logical source and exact current/prior hashes","status":"PASS"},
                     {"check":"complete reconstruction of revised native text","status":"PASS"},
                     {"check":"engineering significance/visual geometry","status":"REVIEW_ONLY"}])
        result={"summary":f"{len(changes)} native text change groups","issues":changes,"prior_lines":len(before),"current_lines":len(after),
                "comparison_scope":"NATIVE_TEXT_ONLY","can_govern_truth":False,"applicability":"UNRESOLVED"}
    except (ValueError,OSError,KeyError,UnicodeError,RuntimeError) as exc:
        return finish("HOLD",str(exc))
    return finish("PROPOSED",result["summary"]+". Prior/current original hashes preserved; not a geometric or contractual approval.")

def review_revision_workflow(db,project_id,run_id,decision,note):
    if decision not in ("APPROVE","REJECT","REVISE") or not str(note).strip():
        raise ValueError("Specify review decision and reason")
    if db.project_id and db.project_id!=project_id:
        raise ValueError("Project mismatch")
    row=db.execute("SELECT state,query,payload_json FROM engineering_work_runs WHERE project_id=? AND run_id=?",(project_id,run_id)).fetchone()
    if not row or row[0]!="PROPOSED":
        raise ValueError("No proposed revision comparison to review")
    work=json.loads(row[2]);ctx=work.get("engineering_context")
    if work.get("request_envelope",{}).get("journey")!="U02":
        raise ValueError("Wrong workflow")
    if decision=="APPROVE":
        if not validate_current_context(ctx) or get_engineering_context(db,project_id)!=ctx:
            raise ValueError("Engineering context changed; compare again")
        prior,current=_versions(db,project_id,row[1])
        if [_identity(prior,"previous"),_identity(current,"current")]!=work["inputs"]:
            raise ValueError("Source revision changed; compare again")
        if _compare(_read(db,prior),_read(db,current))!=work["result"]["issues"]:
            raise ValueError("Revision comparison evidence changed")
    with db.transaction() as conn:
        if decision=="APPROVE":require_same_context(conn,project_id,ctx)
        conn.execute("INSERT INTO engineering_work_reviews(run_id,project_id,decision,note,created_at) VALUES (?,?,?,?,?)",
                     (run_id,project_id,decision,str(note).strip(),db._ts()))
    return {"run_id":run_id,"decision":decision,"note":note,"can_govern_truth":False}
