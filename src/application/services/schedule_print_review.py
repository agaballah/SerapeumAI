"""Source-bound printed programme versus native XML label review.

Printed row numbers are not MSPDI task IDs. Exact unique names are candidates,
not proof of timing, relationship, or contractual equivalence.
"""
import re
from collections import defaultdict,Counter
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_document_workflow import _identity
from src.application.services.engineering_boq_workflow import _source
from src.application.services.pdfium_raw_text_review import read_page
from src.application.services.engineering_schedule_workflow import _current_schedule,_read,_verify
from src.infra.persistence.original_archive import current_mounted_source_matches

COMMAND=re.compile(r'^Compare printed programme "([^"\r\n]+\.pdf)" page ([1-9]\d*) with native programme "([^"\r\n]+\.xml)"( with printed week-band evidence)?\.?$',re.I)

def intent(query):return bool(COMMAND.fullmatch(query.strip()))

def norm(s):return " ".join((s or "").split())

def lines(receipt):
    if receipt.get("status")!="NATIVE_TEXT_CAPTURED" or receipt["manifest"].get("unresolved_native_characters"):raise ValueError("Exact positioned native PDF text unavailable.")
    # Normalize native user-space coordinates to displayed left/right and top/down.
    m=receipt["manifest"];x0,y0,x1,y1=m["page_bbox"];rot=m["rotation"]
    if rot not in (0,90,180,270):raise ValueError("Unsupported PDF rotation.")
    def pos(x,y):
        return {0:(x-x0,y1-y),90:(y-y0,x-x0),180:(x1-x,y-y0),270:(y1-y,x1-x)}[rot]
    out=[];current=[]
    def flush():
        if not current:return
        text=norm("".join(c.get("text") or "" for c in current))
        glyphs=[c for c in current if norm(c.get("text")) and c.get("pdfium_generated_flag")==0]
        if text and glyphs and all(c.get("bbox_user_points") for c in glyphs):
            boxes=[c["bbox_user_points"] for c in glyphs]
            pts=[pos(x,y) for a,b,c,d in boxes for x in (a,c) for y in (b,d)]
            bbox=[min(v[0] for v in pts),min(v[1] for v in pts),max(v[0] for v in pts),max(v[1] for v in pts)]
            out.append({"text":text,"char_start":current[0]["char_index"],"char_end_exclusive":current[-1]["char_index"]+1,
                        "display_bbox":bbox,"native_bbox":[min(v[0] for v in boxes),min(v[1] for v in boxes),max(v[2] for v in boxes),max(v[3] for v in boxes)]})
        current.clear()
    for c in receipt["characters"]:
        if c.get("text") in ("\r","\n","\r\n"):flush()
        else:current.append(c)
    flush()
    return out,(y1-y0 if rot in (90,270) else x1-x0)

def printed_rows(receipt):
    # A unique, contiguous, increasing, left-side number column and exact
    # same-row nearest label. No chart-time reading or fuzzy matching.
    ls,width=lines(receipt)
    cy=lambda r:(r["display_bbox"][1]+r["display_bbox"][3])/2
    cx=lambda r:(r["display_bbox"][0]+r["display_bbox"][2])/2
    height=lambda r:r["display_bbox"][3]-r["display_bbox"][1]
    nums=[r for r in ls if re.fullmatch(r"[1-9]\d{0,2}",r["text"]) and cx(r)<width*.15]
    cols=[]
    for a in nums:
        if a["text"]!="1":continue
        band=sorted([r for r in nums if abs(cx(r)-cx(a))<=max(height(a),height(r))*1.8 and cy(r)>=cy(a)-height(a)*.5],key=cy)
        run=[]
        for r in band:
            if int(r["text"])!=len(run)+1:break
            run.append(r)
        if len(run)>=3:cols.append(run)
    if not cols:raise ValueError("No complete numbered print column found.")
    cols.sort(key=lambda c:len(c),reverse=True)
    chosen=cols[0]
    if any(len(c)==len(chosen) and c!=chosen for c in cols[1:]):raise ValueError("Ambiguous numbered print columns.")
    rows=[]
    for number in chosen:
        b=number["display_bbox"]
        candidates=[r for r in ls if re.search(r"[^\W\d_]",r["text"]) and r["display_bbox"][0]>b[2] and abs(cy(r)-cy(number))<=max(height(r),height(number))*.58]
        candidates.sort(key=lambda r:r["display_bbox"][0])
        if not candidates:raise ValueError("Missing printed label at row "+number["text"])
        rows.append((int(number["text"]),number,candidates[0]))
    # Every selected row should start in the same description column. If
    # a missing caption would make a distant Gantt label the nearest text,
    # fail closed instead of silently mapping it as an activity description.
    from statistics import median
    left=median(label["display_bbox"][0] for _,_,label in rows)
    if any(abs(label["display_bbox"][0]-left)>max(height(label),height(number))*2 for _,number,label in rows):
        raise ValueError("Printed description column is ambiguous or incomplete.")
    return rows,ls

def snapshot(db,project,query):
    m=COMMAND.fullmatch(query.strip())
    if not m:raise ValueError("Select exact PDF page and native XML programme.")
    pdf,page,xml,week_mode=m.groups();page=int(page)
    p,archive=_source(db,project,pdf,"pdf",allow_partial_pdf_review=True)
    q=f'Review current programme "{xml}"'
    c=_current_schedule(db,project,q);source=_read(db,c)
    if not current_mounted_source_matches(db.root_dir,c["source_path"],c["sha256"]):raise ValueError("Native programme source changed; finish intake.")
    if source[4]!="MSPDI_SOURCE":raise ValueError("Native Microsoft Project XML required.")
    receipt=read_page(db,p["file_version_id"],page)
    rows,ls=printed_rows(receipt)
    from src.infra.services.document_reader_process import execute_document_review
    recaptured,_,_=execute_document_review(archive,p["sha256"],{"kind":"pdf_native_text_set","page":page,"backend":"pdfium","pages":[page],"mode":"bid"})
    if norm(recaptured["pages"][0]["text"])!=norm("".join(ch.get("text") or "" for ch in receipt["characters"])):
        raise ValueError("Archived PDF text differs from persisted native character receipt.")
    # Native project title must appear as an exact line on the selected print.
    # GUIDs are not normally printed. Compare the source-authored Name/Title,
    # which were independently reconciled with the exact XML archive by _read.
    import json
    head=db.execute("SELECT raw_json FROM mspdi_records WHERE file_version_id=? AND record_kind='project' AND run_id=(SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1) ORDER BY rowid DESC LIMIT 1",(c["file_version_id"],c["file_version_id"])).fetchone()
    fields=json.loads(head[0])["fields"] if head else {}
    names={norm(fields.get(k)) for k in ("Name","Title") if norm(fields.get(k))}
    matched=[r for r in ls if r["text"] in names]
    if len(matched)!=1:raise ValueError("Exact unique project title not confirmed on print.")
    by=defaultdict(list)
    for uid,t in source[1].items():
        name=norm(t["name"])
        if name:by[name].append({"uid":uid,"id":t["id"],"name":name,"start":t["start"],"finish":t["finish"],"duration_iso":t["duration_iso"]})
    out=[];issues=[]
    for nr,number,label in rows:
        opts=by[label["text"]];state="UNIQUE_NAME_CANDIDATE" if len(opts)==1 else "HOLD_AMBIGUOUS_NAME" if opts else "HOLD_NO_EXACT_NAME"
        out.append({"row":nr,"printed_label":label["text"],"state":state,"candidates":opts,
                    "number_source":number,"label_source":label,"page_no":page,"native_manifest_sha256":receipt["manifest"]["chunk_set_sha256"]})
        if state!="UNIQUE_NAME_CANDIDATE":issues.append({"kind":state,"location":f"PDF page {page}, printed row {nr}","before":label["text"],"after":[v["uid"] for v in opts],"classification":"REVIEW_REQUIRED"})
    counts=dict(Counter(r["state"] for r in out))
    result={"comparison_scope":"PRINTED_NATIVE_PROGRAMME_LABEL_REVIEW","summary":f"{len(out)} printed rows; {counts.get('UNIQUE_NAME_CANDIDATE',0)} unique name candidates, {len(issues)} unresolved. Dates and chart bars not compared.",
            "printed_rows":out,"counts":counts,"issues":issues,"native_task_count":len(source[1]),"critical_path_computed":False,"can_govern_truth":False,"approval_allowed":False}
    if week_mode:
        from src.application.services.printed_programme_week_review import assess
        try:
            timeline,evidence=assess(receipt,ls,out,archive,page)
            for row in out:
                if row["row"] in timeline:row["timeline_review"]=timeline[row["row"]]
            narrowed=sum(v["status"]=="WEEK_BAND_NAME_CANDIDATES" for v in timeline.values())
            result["timeline_review"]={"status":"VISUAL_WEEK_BAND_REVIEW_ONLY","narrowed_ambiguous_rows":narrowed,
                "held_ambiguous_rows":len(timeline)-narrowed,"evidence":evidence,
                "warning":"Visible legend-colored runs only; not date, calendar, task identity, baseline or duration equivalence."}
            result["summary"]=result["summary"].replace("Dates and chart bars not compared.","Exact dates and chart durations not compared.")+f" Visual week bands narrow {narrowed} ambiguous rows; {len(timeline)-narrowed} remain held. No exact dates, task identity or duration inferred."
        except (ValueError,OSError,RuntimeError) as exc:
            result["timeline_review"]={"status":"HOLD","reason":str(exc),"narrowed_ambiguous_rows":0,"held_ambiguous_rows":counts.get("HOLD_AMBIGUOUS_NAME",0)}
            result["summary"]+=" Week-band evidence held: "+str(exc)
    inputs=[_identity(p,"Printed programme page"),_identity(c,"Native MSPDI")]
    inputs[0].update(location=f"PDF page {page}",quote="Numbered rows and source character ranges in review register.")
    inputs[1].update(location="MSPDI Task UID",quote="Exact authored names, UID and recorded date fields; candidate associations only.")
    return result,inputs

def run(db,global_db,project,query):
    ctx=get_engineering_context(db,project)
    task=EngineeringRequest(db,project,query,global_db=global_db,journey="U05",intent="PRINTED_NATIVE_PROGRAMME_LABEL_REVIEW",deliverable="Printed/native programme reconciliation",allowed_tools=(),max_calls=0)
    result=None;inputs=[]
    def finish(state,reason):
        w={"run_id":task.run_id,"project_id":project,"phase":(ctx or {}).get("stage"),"engineering_context":ctx,
           "formula_id":"U05 printed/native programme review","state":state,"reason":reason,"inputs":inputs,"references":[],"tool_results":[],"result":result,"can_govern_truth":False}
        task.finish(state,w,classification="REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",holds=[reason] if state=="HOLD" else ["Printed timeline and native task equivalence not established."])
        response={"answer":reason+("\n"+result["summary"] if result else ""),"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":w,
                  "citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"]} for i in inputs]}
        if state=="PROPOSED":
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project,task.run_id,project_output="Working")
            except (ValueError,OSError,KeyError,TypeError) as exc:response["answer"]+="\nDraft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Set engineering context first.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U05","algorithm":"Exact positioned print row and unique native name matching; no identity inference" if not COMMAND.fullmatch(query.strip()).group(4) else "Exact positioned print rows and optional visible week-band candidate review; no identity inference"})
    try:
        result,inputs=snapshot(db,project,query)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY")
        task.advance("EXECUTING")
        if snapshot(db,project,query)!=(result,inputs):raise ValueError("Programme source changed during review.")
        save_facts(db,project,query,result,inputs)
        task.advance("CHECKED",checks=[{"check":"Printed and XML source records and exact source hashes","status":"PASS"}])
    except (ValueError,OSError,KeyError,TypeError) as exc:
        result=None
        return finish("HOLD",str(exc))
    return finish("PROPOSED","Source-linked label comparison; review candidates and unresolved labels before use.")


FACT_TYPE="project.observation.printed_programme_label"
METHOD="printed_native_programme_label_review_v1"

def _facts(db,project,query,result,inputs):
    from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
    from hashlib import sha256
    import json
    for row in result["printed_rows"]:
        val={k:row[k] for k in ("row","printed_label","state","candidates")}
        evidence={"query":query,"page":row["page_no"],"snippet":row["printed_label"],"number_source":row["number_source"],"label_source":row["label_source"],"native_manifest_sha256":row["native_manifest_sha256"]}
        if "timeline_review" in row:
            val["timeline_review"]=row["timeline_review"]
            evidence["timeline_review"]=row["timeline_review"]
            evidence["timeline_render_sha256"]=result["timeline_review"]["evidence"]["render_sha256"]
            evidence["timeline_axis_sha256"]=sha256(json.dumps(result["timeline_review"]["evidence"]["axis"],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        fid="fact_print_"+sha256(json.dumps([project,[i["source_sha256"] for i in inputs],val,evidence],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        yield Fact(fid,project,FACT_TYPE,"printed_programme_row",str(row["row"]),{"file_version_id":inputs[0]["file_version_id"]},
            {"authority":"WEEK_BAND_REVIEW_ONLY" if "timeline_review" in row else "NAME_ONLY_REVIEW"},ValueType.JSON,val,None,FactStatus.CANDIDATE,1.0,METHOD,
            [FactInput(inputs[0]["file_version_id"],evidence,"deterministic"),FactInput(inputs[1]["file_version_id"],{"query":query,"location_label":"MSPDI exact name candidate UIDs","candidates":row["candidates"]},"deterministic")],db._ts(),db._ts())

def save_facts(db,project,query,result,inputs):
    from src.domain.facts.repository import FactRepository
    FactRepository(db).save_facts(list(_facts(db,project,query,result,inputs)))

def verify_facts(db,project,query,result,inputs):
    import json
    for f in _facts(db,project,query,result,inputs):
        row=db.execute("SELECT status,fact_type,method_id,value_json FROM facts WHERE project_id=? AND fact_id=?",(project,f.fact_id)).fetchone()
        loc=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(f.fact_id,)).fetchall()
        if (not row or tuple(row[:3])!=("CANDIDATE",FACT_TYPE,METHOD) or json.loads(row[3])!=f.value or
            {(v[0],json.dumps(json.loads(v[1]),sort_keys=True),v[2]) for v in loc}!={(i.file_version_id,json.dumps(i.location,sort_keys=True),i.input_kind) for i in f.inputs}):
            raise ValueError("Programme label candidate or lineage changed; regenerate.")

def validate_saved(db,project,query,work):
    result,inputs=snapshot(db,project,query)
    if result!=work["result"] or inputs!=work["inputs"]:raise ValueError("Printed/native programme evidence changed.")
    verify_facts(db,project,query,result,inputs)

def review_fact(db,fact,result):
    import json
    try:
        inp=db.execute("SELECT location_json FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        queries={json.loads(r[0])["query"] for r in inp}
        if len(queries)!=1:raise ValueError("Candidate source scope ambiguous.")
        query=queries.pop()
        snapshot_result,inputs=snapshot(db,db.project_id,query)
        verify_facts(db,db.project_id,query,snapshot_result,inputs)
        expected=next(f for f in _facts(db,db.project_id,query,snapshot_result,inputs) if f.fact_id==fact["fact_id"])
        row=next(r for r in snapshot_result["printed_rows"] if str(r["row"])==expected.subject_id)
        result.update(status="REVIEW_ONLY",reason="WEEK_BAND_PROGRAMME_CANDIDATES" if "timeline_review" in row else "NAME_ONLY_PROGRAMME_CANDIDATE",unique_matching_hashes=2 if row["candidates"] else 1,matches=[{"relation":"PRINTED_LABEL_OBSERVATION","source_path":inputs[0]["source_path"],"file_version_id":inputs[0]["file_version_id"],"page_no":row["page_no"],"location_label":"Printed row "+str(row["row"]),"literal":row["printed_label"],"record":row["label_source"]},
                {"relation":"NATIVE_XML_NAME_CANDIDATES","source_path":inputs[1]["source_path"],"file_version_id":inputs[1]["file_version_id"],"page_no":None,"location_label":"MSPDI Task UID","literal":json.dumps(row["candidates"],ensure_ascii=False),"candidates":row["candidates"]}])
        if "timeline_review" in row:
            result["matches"][0]["timeline_review"]=row["timeline_review"]
            result["matches"][1]["literal"]+= "\nVisual week-band review: "+json.dumps(row["timeline_review"],ensure_ascii=False)
    except (ValueError,KeyError,OSError,TypeError,StopIteration):result["reason"]="PROGRAMME_SOURCE_OR_CANDIDATE_CHANGED"
    return result
