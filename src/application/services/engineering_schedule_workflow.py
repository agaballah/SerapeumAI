"""U05 bounded, read-only evidence comparison for two revisions of one XER."""
from collections import Counter
from decimal import Decimal,InvalidOperation
import json
import re
from pathlib import Path

from src.application.services.engineering_context import get_engineering_context,validate_current_context,require_same_context
from src.application.services.engineering_document_workflow import _versions,_identity
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.file_inspector_presentation import verified_inspector_archive
from src.application.services.procedure_catalog import status as procedure_status
from src.engine.extractors.p6_extractor import P6Extractor

def schedule_revision_intent(query):
    return bool(re.search(r"\b(?:compare|review|difference)\b",query,re.I) and
        re.search(r"\b(?:revision|revisions|baseline|prior|previous)\b",query,re.I) and
        re.search(r"\b(?:programme|schedule)\b|\.(?:xer|mpp)\b",query,re.I))

CURRENT_COMMAND=re.compile(r'^Review current programme "(?P<name>[^"\r\n]+)"\.?$',re.I)

def _current_name(query):
    match=CURRENT_COMMAND.fullmatch(query.strip())
    if match:return match["name"]
    if schedule_revision_intent(query) or re.search(r"\b(?:not|don't|never|instead)\b",query,re.I):
        return None
    names=re.findall(r'"([^"\r\n]+\.(?:mpp|xer|xml))"',query,re.I)
    if (len(names)==1 and re.search(r"\b(?:review|check|audit)\b",query,re.I)
            and re.search(r"\b(?:programme|schedule|predecessor|activities|float|calendars?)\b",query,re.I)):
        return names[0]
    return None

def schedule_current_intent(query):
    return bool(_current_name(query))

def _current_schedule(db,project_id,query):
    from src.application.services.task_interpretation import _pick_file
    from src.application.services.file_inspector_presentation import resolve_inspector_version
    name=_current_name(query)
    if not name:raise ValueError("Identify the current programme.")
    source,_=_pick_file(db,project_id,name,{"xer","mpp","xml"})
    if not source or source["name"].casefold()!=name.casefold():
        raise ValueError("Identify one exact current programme.")
    row=resolve_inspector_version(db,file_version_id=source["file_version_id"])
    if not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",
                      (project_id,row["source_path"],row["sha256"])).fetchone():
        raise ValueError("Latest programme is not current or extraction is pending.")
    return row

def _current_issues(source):
    # Native issue checks shared with revision route; no artificial prior version.
    issues=_compare(source,source)
    tasks=source[1]
    def add(kind,location,evidence):
        issues.append({"kind":kind,"location":location,"before":None,"after":evidence,"classification":"REVIEW_REQUIRED"})
        if len(issues)>500:raise ValueError("Issue register exceeds bound; no truncated result.")
    if source[4]=="XER":
        for uid,t in sorted(tasks.items()):
            value=t.get("total_float_hr_cnt")
            if _number_status(value)=="RECORDED" and Decimal(value)<0:
                add("NEGATIVE_RECORDED_FLOAT","TASK "+uid,{"float_hours_raw":value})
        if source[2] and not source[5]:
            add("LAG_CALENDAR_BASIS_UNKNOWN","SCHEDOPTIONS sched_calendar_on_relationship_lag",None)
    else:
        for uid,t in sorted(tasks.items()):
            value=t["total_slack_tenths_minute"]
            if value is not None and value<0:
                add("NEGATIVE_RECORDED_FLOAT","Task UID "+uid,{"total_slack_tenths_minute":value,"source_status":t["float_status"]})
    return issues

def _read(db,row,*,exact_xer_logic=False):
    status=db.execute("SELECT status,run_id,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",
                      (row["file_version_id"],)).fetchone()
    ext=Path(row["source_path"]).suffix.lower()
    if not status:raise ValueError("Exact programme extraction incomplete.")
    if ext in (".mpp",".xml"):return _read_project(db,row,status,ext)
    if (status[0]!="SUCCESS" and not (exact_xer_logic and status[0]=="PARTIAL")) or ext!=".xer":raise ValueError("Exact native programme extraction incomplete or unsupported.")
    archive=verified_inspector_archive(db,row)
    if archive.stat().st_size>25*1024*1024:raise ValueError("Programme exceeds bounded comparison size.")
    raw=[]
    tables=P6Extractor()._parse_xer(archive.read_text(encoding="latin-1"),raw_rows=raw if exact_xer_logic else None)
    if exact_xer_logic:
        persisted_raw=[{"source_line":r[0],"source_table":r[1],"field_names":json.loads(r[2]),"field_values":json.loads(r[3])}
            for r in db.execute("SELECT source_line,source_table,field_names_json,field_values_json FROM p6_raw_rows WHERE file_version_id=? ORDER BY source_line",(row["file_version_id"],))]
        if not raw or raw!=persisted_raw:raise ValueError("Exact XER raw source row inventory differs from persisted evidence; refresh extraction.")
    projects=tables.get("PROJECT",[])
    tasks=tables.get("TASK",[])
    rels=tables.get("TASKPRED",[])
    calendars=tables.get("CALENDAR",[])
    if len(projects)!=1 or not projects[0].get("proj_id") or not tasks or len(tasks)+len(rels)+len(calendars)>10000:
        raise ValueError("Programme must contain one identified project and bounded nonempty activity evidence.")
    pid=projects[0]["proj_id"]
    def indexed(rows,key):
        result={}
        for r in rows:
            v=r.get(key)
            if not v or v in result:raise ValueError("Missing or duplicated native "+key)
            result[v]=r
        return result
    a=indexed(tasks,"task_id");c=indexed(calendars,"clndr_id")
    if any(r.get("proj_id")!=pid for r in tasks):raise ValueError("Activity scope differs from the single programme project.")
    persisted=db.execute("SELECT activity_id FROM p6_activities WHERE file_version_id=?",(row["file_version_id"],)).fetchall()
    if {r[0] for r in persisted}!=set(a):raise ValueError("Archived and persisted activity identities disagree.")
    # Relationship-lag calendar basis is a schedule option, not a
    # CALENDAR table change and not an independently verified calculation.
    options=[r for r in tables.get("SCHEDOPTIONS",[]) if r.get("proj_id")==pid]
    if len(options)>1:raise ValueError("Native programme scheduling options are ambiguous.")
    lag_calendar=(options[0].get("sched_calendar_on_relationship_lag") or None) if options else None
    project_guid=(projects[0].get("guid") or "").strip() or None
    result=(pid,a,rels,c,"XER",lag_calendar,project_guid)
    if exact_xer_logic:
        task_lines={};task_raw_fields={};relation_lines=[];control_calendar_lines={};control_calendar_fields={};control_relation_fields=[];control_project_line=None;control_project={};control_options_line=None;control_options={}
        for r in raw:
            if r["source_table"]=="TASK":
                v=dict(zip(r["field_names"],r["field_values"]));key=v.get("task_id")
                if not key or key in task_lines:raise ValueError("Ambiguous XER activity source line.")
                task_lines[key]=r["source_line"];task_raw_fields[key]=v
            elif r["source_table"]=="TASKPRED":
                relation_lines.append(r["source_line"]);control_relation_fields.append(dict(zip(r["field_names"],r["field_values"])))
            elif r["source_table"]=="CALENDAR":
                v=dict(zip(r["field_names"],r["field_values"]));control_calendar_lines[v.get("clndr_id")]=r["source_line"];control_calendar_fields[v.get("clndr_id")]=v
            elif r["source_table"]=="PROJECT":
                control_project_line=r["source_line"];control_project=dict(zip(r["field_names"],r["field_values"]))
            elif r["source_table"]=="SCHEDOPTIONS":
                v=dict(zip(r["field_names"],r["field_values"]))
                if v.get("proj_id")==pid:control_options_line=r["source_line"];control_options=v
        if task_lines.keys()!=a.keys() or len(relation_lines)!=len(rels):raise ValueError("Exact XER logic source scope mismatch.")
        result+=({"raw_rows_verified":len(raw),"task_lines":task_lines,"task_raw_fields":task_raw_fields,"relation_lines":relation_lines,"control_project":control_project,"control_project_line":control_project_line,"control_options":control_options,"control_options_line":control_options_line,"control_calendar_lines":control_calendar_lines,"control_calendar_fields":control_calendar_fields,"control_relation_fields":control_relation_fields},)
    return result

def _read_project(db,row,status,ext):
    from src.engine.extractors.mpxj_wrapper import decode_schedule
    from src.infra.persistence.original_archive import resolve_archive,sha256_file
    meta=json.loads(status[2] or "{}")
    kind="MPP_DERIVATIVE" if ext==".mpp" else "MSPDI_SOURCE"
    if status[0] not in ("SUCCESS","PARTIAL") or meta.get("schedule_status")!="REVIEW_ONLY" or meta.get("source_kind")!=kind:
        raise ValueError("Exact Microsoft Project schedule extraction unavailable.")
    source=verified_inspector_archive(db,row)
    if meta.get("original_sha256")!=row["sha256"]:raise ValueError("Microsoft Project original lineage differs.")
    if kind=="MPP_DERIVATIVE":
        digest=meta.get("derivative_sha256")
        rel=meta.get("derivative_archive_relpath")
        if not digest or not rel:raise ValueError("Exact MPP derivative identity missing.")
        source=resolve_archive(db.root_dir,digest,rel)
        if not source.is_file() or sha256_file(source)!=digest:raise ValueError("Exact MPP derivative archive missing or changed.")
    decoded,diagnostics=decode_schedule(source,kind)
    persisted=[(r[0],r[1],json.loads(r[2])) for r in db.execute(
        "SELECT record_kind,source_uid,raw_json FROM mspdi_records WHERE file_version_id=? AND run_id=? AND source_kind=? ORDER BY ordinal",
        (row["file_version_id"],status[1],kind)).fetchall()]
    if decoded!=persisted or diagnostics.get("missing_or_duplicate_task_uids") or len(decoded)>10000:
        raise ValueError("Microsoft Project persisted record lineage or coverage is incomplete.")
    heads=[v["fields"] for k,_,v in decoded if k=="project"]
    if len(heads)!=1:raise ValueError("Microsoft Project project record is unavailable.")
    head=heads[0]
    identity=head.get("GUID") or head.get("Name") or head.get("Title")
    if not identity:raise ValueError("Microsoft Project identity unspecified; no assumed matching.")
    tasks={uid:v for k,uid,v in decoded if k=="task"}
    calendars={uid:v for k,uid,v in decoded if k=="calendar"}
    if not tasks or len(calendars)!=sum(k=="calendar" for k,_,_ in decoded) or "" in calendars:
        raise ValueError("Microsoft Project tasks or calendar identities incomplete.")
    result=(identity,tasks,[v for k,_,v in decoded if k=="relation"],calendars,kind)
    if kind=="MSPDI_SOURCE":
        from src.engine.builders.mspdi_source_facts import verify_current_register
        native_facts=verify_current_register(db,row,status[1],decoded)
        return result+({"project_fields":head,"native_mspdi_fact_register":native_facts},)
    return result

FIELDS=("task_code","task_name","wbs_id","target_start_date","target_end_date","act_start_date","act_end_date",
        "status_code","target_drtn_hr_cnt","remain_drtn_hr_cnt","total_float_hr_cnt","clndr_id")
def _number_status(raw):
    if not raw:return "UNKNOWN"
    try:return "RECORDED" if Decimal(raw).is_finite() else "INVALID"
    except InvalidOperation:return "INVALID"

def _compare(prior,current):
    if prior[4]!=current[4]:raise ValueError("Programme formats differ; no inferred equivalence.")
    if current[4]!="XER":return _compare_project(prior,current)
    if prior[0]!=current[0]:raise ValueError("Native programme project ID changed; no assumed matching.")
    # Project IDs are local to the publishing database. Preserve the case
    # of native identifiers (some exporters use a case-sensitive encoding).
    if prior[6]!=current[6]:
        raise ValueError("Native programme project GUID changed or is missing in one revision; no assumed matching.")
    issues=[]
    def add(kind,locator,before,after,classification):
        issues.append({"kind":kind,"location":locator,"before":before,"after":after,"classification":classification})
        if len(issues)>500:raise ValueError("Issue register exceeds bound; no truncated result.")
    before_basis,after_basis=prior[5],current[5]
    if before_basis!=after_basis:
        add("RELATION_LAG_CALENDAR_BASIS_CHANGED",
            "SCHEDOPTIONS sched_calendar_on_relationship_lag",before_basis,after_basis,
            "OBSERVED_NATIVE_CHANGE" if before_basis and after_basis else "REVIEW_REQUIRED")
    a,b=prior[1],current[1]
    for ident in sorted(a.keys()|b.keys()):
        p=a.get(ident);q=b.get(ident)
        old={k:p.get(k) or None for k in FIELDS} if p else None
        new={k:q.get(k) or None for k in FIELDS} if q else None
        if old!=new:add("ACTIVITY_ADDED" if p is None else "ACTIVITY_REMOVED" if q is None else "ACTIVITY_CHANGED","TASK "+ident,old,new,"OBSERVED_NATIVE_CHANGE")
        if q:
            status=_number_status(q.get("total_float_hr_cnt"))
            if status!="RECORDED":add("FLOAT_"+status,"TASK "+ident,None,q.get("total_float_hr_cnt") or None,"REVIEW_REQUIRED")
            cal=q.get("clndr_id")
            if not cal or cal not in current[3]:add("CALENDAR_UNRESOLVED","TASK "+ident,None,cal or None,"REVIEW_REQUIRED")
    def keys(rows):
        return Counter((r.get("pred_task_id",""),r.get("task_id",""),r.get("pred_type",""),
                        r.get("lag_hr_cnt") or r.get("lag") or "") for r in rows)
    old,new=keys(prior[2]),keys(current[2])
    for edge in sorted(old.keys()|new.keys()):
        pred,succ,kind,lag=edge
        loc=f"TASKPRED {pred} → {succ} {kind}"
        if old[edge]!=new[edge]:add("RELATION_COUNT_CHANGED",loc,{"count":old[edge],"lag_hours_raw":lag or None},{"count":new[edge],"lag_hours_raw":lag or None},"OBSERVED_NATIVE_CHANGE")
        if new[edge] and (pred not in b or succ not in b or pred==succ or kind.removeprefix("PR_") not in ("FS","SS","FF","SF") or _number_status(lag)!="RECORDED"):
            add("RELATION_UNRESOLVED",loc,None,{"lag_hours_raw":lag or None},"REVIEW_REQUIRED")
    for ident in sorted(prior[3].keys()|current[3].keys()):
        x,y=prior[3].get(ident),current[3].get(ident)
        if x!=y:
            def summary(r):
                if r is None:return None
                import hashlib
                return {"name":r.get("clndr_name"),"native_record_sha256":hashlib.sha256(json.dumps(r,sort_keys=True).encode()).hexdigest()}
            add("CALENDAR_RECORD_CHANGED","CALENDAR "+ident,summary(x),summary(y),"OBSERVED_NATIVE_CHANGE")
    return issues

def _compare_project(prior,current):
    if prior[0]!=current[0]:raise ValueError("Microsoft Project identity changed; no assumed matching.")
    fields=("name","wbs","outline_number","summary","start","finish","duration_iso","duration_format_code",
            "calendar_uid","total_slack_tenths_minute","free_slack_tenths_minute","float_status")
    issues=[]
    def add(kind,location,before,after,classification):
        issues.append({"kind":kind,"location":location,"before":before,"after":after,"classification":classification})
        if len(issues)>500:raise ValueError("Issue register exceeds bound; no truncated result.")
    a,b=prior[1],current[1]
    for uid in sorted(a.keys()|b.keys()):
        p=a.get(uid);q=b.get(uid)
        old={k:p[k] for k in fields} if p else None
        new={k:q[k] for k in fields} if q else None
        loc="Task UID "+uid
        if old!=new:add("ACTIVITY_ADDED" if p is None else "ACTIVITY_REMOVED" if q is None else "ACTIVITY_CHANGED",loc,old,new,"OBSERVED_RECORDED_CHANGE")
        if q and q["float_status"]=="UNKNOWN":add("FLOAT_UNKNOWN",loc,None,None,"REVIEW_REQUIRED")
        if q and (not q["calendar_uid"] or q["calendar_uid"] not in current[3]):
            add("CALENDAR_UNRESOLVED",loc,None,q["calendar_uid"],"REVIEW_REQUIRED")
    def keys(rows):
        return Counter(tuple(r[k] for k in ("predecessor_uid","successor_uid","type_code","lag_raw","lag_format_code","cross_project")) for r in rows)
    p,q=keys(prior[2]),keys(current[2])
    for edge in sorted(p.keys()|q.keys(),key=repr):
        pred,succ,typ,lag,fmt,cross=edge
        loc=f"PredecessorLink {pred} → {succ}, type {typ}"
        attrs={"lag_raw":lag,"lag_format_code":fmt,"cross_project":cross}
        if p[edge]!=q[edge]:add("RELATION_COUNT_CHANGED",loc,{"count":p[edge],**attrs},{"count":q[edge],**attrs},"OBSERVED_RECORDED_CHANGE")
        if q[edge] and (pred not in b or succ not in b or pred==succ or typ not in (0,1,2,3) or lag is None or fmt is None or cross not in (None,"0","false")):
            add("RELATION_UNRESOLVED",loc,None,attrs,"REVIEW_REQUIRED")
    for uid in sorted(prior[3].keys()|current[3].keys()):
        x,y=prior[3].get(uid),current[3].get(uid)
        if x!=y:
            import hashlib
            summarize=lambda r:None if r is None else {"name":r["fields"].get("Name"),"record_sha256":hashlib.sha256(json.dumps(r,sort_keys=True).encode()).hexdigest()}
            add("CALENDAR_RECORD_CHANGED","Calendar UID "+uid,summarize(x),summarize(y),"OBSERVED_RECORDED_CHANGE")
    return issues

def native_relation_presence(source):
    """A literal MSPDI endpoint register, not professional schedule logic
    screening. No inferred dates, driving links, exceptions or compliance."""
    if source[4]!="MSPDI_SOURCE":raise ValueError("Exact original MSPDI records required.")
    from collections import defaultdict
    tasks=source[1];rels=source[2];incoming=defaultdict(list);outgoing=defaultdict(list);held_in=defaultdict(list);held_out=defaultdict(list);ordinal=defaultdict(int);links=[]
    for i,r in enumerate(rels,1):
        pred,succ=r.get("predecessor_uid"),r.get("successor_uid");ordinal[succ]+=1
        local=pred in tasks and succ in tasks and pred!=succ and r.get("cross_project") in (None,"","0","false")
        state="RECORDED_LOCAL_ENDPOINTS" if local else "HOLD_UNRESOLVED_ENDPOINT_OR_SCOPE"
        if local:incoming[succ].append(i);outgoing[pred].append(i)
        else:
            if succ in tasks:held_in[succ].append(i)
            if pred in tasks:held_out[pred].append(i)
        links.append({"occurrence":i,"source_location":f"MSPDI Task UID {succ} / PredecessorLink {ordinal[succ]}","predecessor_uid":pred,"successor_uid":succ,"type_code":r.get("type_code"),"lag_raw":r.get("lag_raw"),"lag_format_code":r.get("lag_format_code"),"cross_project":r.get("cross_project"),"state":state})
    def presence(known,held):
        return "RECORDED_LOCAL_LINK" if known else "HOLD_UNRESOLVED_RECORDED_LINK" if held else "NO_RECORDED_LOCAL_LINK"
    rows=[]
    for uid,t in sorted(tasks.items()):
        rows.append({"uid":uid,"location":f"MSPDI Task UID {uid}","name":t.get("name"),"summary_raw":t.get("summary"),"milestone_raw":(t.get("raw_fields") or {}).get("Milestone"),
                     "predecessor_presence":presence(incoming[uid],held_in[uid]),"successor_presence":presence(outgoing[uid],held_out[uid]),
                     "incoming_occurrences":incoming[uid],"outgoing_occurrences":outgoing[uid],"held_incoming":held_in[uid],"held_outgoing":held_out[uid]})
    counts={key:dict(Counter(r[key] for r in rows)) for key in ("predecessor_presence","successor_presence")}
    counts["recorded_relationships"]=dict(Counter(r["state"] for r in links))
    return {"task_count":len(tasks),"relationship_count":len(rels),"counts":counts,"task_register":rows,"link_register":links,"professional_assessment":"NOT_ESTABLISHED","can_govern_truth":False,"scope_limits":["Absence of a recorded local endpoint is not a missing-logic defect or proof of a schedule error.","Activity type, allowable exceptions, delay, dates, driving relationships, calendar and critical path not assessed.","Select the applicable professional scheduling method and review actual source context before any judgement."]}

def recorded_time_register(source):
    """Literal authored activity dates/float and calendar references, not CPM."""
    kind=source[4];rows=[]
    fields=("Start","Finish","ActualStart","ActualFinish","Duration","DurationFormat","CalendarUID","TotalSlack","FreeSlack","Critical") if kind=="MSPDI_SOURCE" else ("target_start_date","target_end_date","act_start_date","act_end_date","target_drtn_hr_cnt","remain_drtn_hr_cnt","clndr_id","total_float_hr_cnt","free_float_hr_cnt","driving_path_flag")
    for uid,task in sorted(source[1].items()):
        raw=task["raw_fields"] if kind=="MSPDI_SOURCE" else source[7]["task_raw_fields"][uid]
        calendar=raw.get("CalendarUID" if kind=="MSPDI_SOURCE" else "clndr_id")
        disposition=("TASK_CALENDAR_REFERENCE_NOT_RECORDED" if not calendar else "TASK_CALENDAR_REFERENCE_UNRESOLVED" if calendar not in source[3] else "RECORDED_CALENDAR_NOT_INTERPRETED")
        location=f"MSPDI Task UID {uid}" if kind=="MSPDI_SOURCE" else f"XER TASK source line {source[7]['task_lines'][uid]}"
        rows.append({"uid":uid,"location":location,**{f:raw.get(f) for f in fields},"calendar_disposition":disposition,"float_authority":"RECORDED_SOURCE_ONLY_NOT_COMPUTED"})
    from collections import Counter
    return {"source_kind":kind,"calendar_disposition_counts":dict(Counter(r["calendar_disposition"] for r in rows)),
            "float_unit":"MSPDI tenths of a minute" if kind=="MSPDI_SOURCE" else "XER authored hours",
            "recorded_time_rows":rows,"limits":"Blank or missing dates, calendar references or float are not inferred. Recorded critical flags are not calculated critical path. Calendar workweek, time basis and exception applicability not established."}

def run_schedule_workflow(db,global_db,project_id,query,*,revision_of=None):
    current_only=schedule_current_intent(query)
    task=EngineeringRequest(db,project_id,query,global_db=global_db,journey="U05",intent="SCHEDULE_CURRENT_REVIEW" if current_only else "SCHEDULE_REVISION_COMPARISON",
        deliverable="Source-linked programme issue register",allowed_tools=(),max_calls=0,revision_of=revision_of)
    ctx=get_engineering_context(db,project_id);items=[];result=None
    def finish(state,reason):
        w={"run_id":task.run_id,"project_id":project_id,"phase":(ctx or {}).get("stage"),"engineering_context":ctx,
           "formula_id":"U05 programme review","state":state,"reason":reason,"inputs":items,"references":[],"tool_results":[],
           "result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,w,classification="REVIEW_ONLY" if result else "UNRESOLVED",holds=[reason] if state=="HOLD" else task.data.get("authority_holds",[])+((result or {}).get("programme_controls") or {}).get("holds",[]))
        answer=reason
        if result:
            answer+="\n"+result["summary"]
            if result.get("comparison_scope")=="CURRENT_MPP_NATIVE_AND_CONVERTED_SEPARATE":
                d=result["converted_record_counts"];n=result["native_record_counts"]
                answer+=f"\nConverted review only: {d['calendar_records']} calendars, {d['total_slack_values']} TotalSlack values. Native total slack literals: {result['total_slack_source_disposition']['native_literal_count']}; duration format not captured for {result['native_duration_format_missing_count']} task records."
                if result["derivative_only_calendar_ids"]:answer+=" Converted-only calendar IDs: "+", ".join(result["derivative_only_calendar_ids"])+"."
            presence=result.get("native_relation_presence")
            if presence:
                counts=presence["counts"]
                answer+="\nSource-only dependency presence: "+str(counts["predecessor_presence"].get("NO_RECORDED_LOCAL_LINK",0))+" activities have no recorded local predecessor; "+str(counts["successor_presence"].get("NO_RECORDED_LOCAL_LINK",0))+" have no recorded local successor. Select the applicable professional method before calling these defects."
                answer+="\nExamples from exact source (all rows in the review workbook):"
                for row in [t for t in presence["task_register"] if "NO_RECORDED_LOCAL_LINK" in (t["predecessor_presence"],t["successor_presence"])][:8]:
                    answer+=f"\nUID {row['uid']} | {row['name']} | predecessor {row['predecessor_presence']} | successor {row['successor_presence']}"
                answer+=f"\n{len(result['issues'])} separate recorded-field issues are retained in the saved review; not a critical-path result."
            else:
                for x in result["issues"][:20]:answer+=f"\n{x['kind']} | {x['location']} | {x['classification']}"
                if len(result["issues"])>20:answer+="\nFull register retained in saved review."
            screen=result.get("selected_method_screening")
            if screen:
                check=screen.get("observations") or {}
                if "summary_link_count" in check:
                    answer+=f"\nSelected GAO summary-logic screening: {check['summary_link_count']} summary-linked relationships among {check['relationship_count']} recorded links; {len(check['held_relationships'])} held. Not full schedule compliance."
                elif "task_register" in check:
                    c=check["counts"];missing=lambda k:c[k].get("MISSING_REQUIRES_JUSTIFICATION",0)
                    dangling=lambda k:c[k].get("DANGLING_REVIEW",0)
                    answer+=f"\nSelected GAO logic screen: {check['task_count']} tasks, {check['relationship_count']} links. {missing('predecessor')} missing predecessor, {missing('successor')} missing successor; {dangling('start_logic')} dangling start, {dangling('finish_logic')} dangling finish. {c['link_flags'].get('START_TO_FINISH_REVIEW',0)} start-to-finish and {c['link_flags'].get('LAG_REQUIRES_JUSTIFICATION',0)+c['link_flags'].get('LEAD_REQUIRES_JUSTIFICATION',0)} nonzero lag/lead links for review. Exceptions and dates are not inferred."
                else:answer+="\nSelected method screening held: "+str(check.get("reason",screen.get("reason","source not qualified")))
        if state=="PROPOSED" and result.get("programme_controls"):
            ctrl=result["programme_controls"];co=ctrl["counts"]
            answer+=f"\nProgramme source controls: {sum(co['calendar_days'].values())} authored calendar day/exception records, {co['calendar_intervals']} work intervals, {co['task_controls']} task control rows, {co['relationships']} relationship rows. Status/data date, effective calendars and applicable governing scheduling rules remain review holds. No CPM computed."
        response={"answer":answer,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":w,
                "citations":[{"source_path":x["source_path"],"file_version_id":x["file_version_id"],"location":x["location"]} for x in items]}
        if state=="PROPOSED" and (result.get("native_revision_source_register") is not None or result.get("comparison_scope") in ("CURRENT_MPP_NATIVE_AND_CONVERTED_SEPARATE","CURRENT_NATIVE_RELATION_PRESENCE") or (result.get("selected_method_screening") or {}).get("skill_id")=="GAO_16_89G_BP2_LOGIC_REVIEW_V1"):
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project_id,task.run_id,project_output="Working")
            except (ValueError,TypeError,OSError,KeyError,ImportError) as exc:response["answer"]+="\nDraft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Configure Engineering context before reviewing programmes.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    from src.application.services.authoritative_schedule_skill import selected_logic_method,LOGIC_RULE
    logic_selected=current_only and selected_logic_method(db,global_db,project_id)
    from src.application.services.xer_revision_source_review import METHOD as XER_REVISION_METHOD,register as revision_register,bind_source_quality
    try:
        pair=None if current_only else _versions(db,project_id,query)
        exact_revision=bool(pair and all(Path(r["source_path"]).suffix.lower()==".xer" for r in pair))
        task.advance("METHOD_SELECTED",method={"procedure":"U05","algorithm":LOGIC_RULE if logic_selected else "Exact native schedule issue review" if current_only else XER_REVISION_METHOD if exact_revision else "Exact native schedule activity, relationship and calendar evidence revision comparison"})
        if current_only:
            c=_current_schedule(db,project_id,query)
            items.append(_identity(c,"current programme"))
            items[-1]["quote"]="Exact native programme source, see issue register"
            after=_read(db,c,exact_xer_logic=logic_selected);before=None
        else:
            p,c=pair
            items.extend((_identity(p,"prior programme"),_identity(c,"current programme")))
            before,after=_read(db,p,exact_xer_logic=exact_revision),_read(db,c,exact_xer_logic=exact_revision)
        method=procedure_status(db,global_db,project_id,"U05") if global_db else {"state":"HOLD","holds":["No professional reference library"]}
        task.advance("EVIDENCE_BOUND",evidence_plan=items,method_authority=method["state"],authority_holds=method["holds"])
        task.advance("EXECUTING")
        if current_only and after[4]=="MPP_DERIVATIVE":
            if logic_selected:raise ValueError("Selected native logic method requires original XML or exact XER; MPP conversion is not native proof.")
            from src.application.services.mpp_programme_review import snapshot,save_facts
            native=snapshot(db,c,after)
            _verify(db,project_id,query,ctx,items)
            if snapshot(db,c,_read(db,c))!=native:raise ValueError("Current MPP source records changed during review.")
            save_facts(db,project_id,c,native)
            task.advance("CHECKED",authority_holds=method["holds"]+native["coverage_holds"],checks=[{"check":"Original hash, archived native receipt and stored row identity","status":"PASS"},
                {"check":"Native vs converted values kept distinct; float/critical path not computed","status":"REVIEW_ONLY"}])
            result=native
            return finish("PROPOSED","Current native MPP source review; converted values are separate observations, not native or calculated truth.")
        issues=_current_issues(after) if current_only else _compare(before,after)
        _verify(db,project_id,query,ctx,items)
        result={"summary":f"{len(issues)} programme issue records; review only. No critical path computed.",
                "issues":issues,"comparison_scope":"CURRENT_"+after[4] if current_only else "SAME_LOGICAL_"+after[4]+"_REVISIONS","critical_path_computed":False,"can_govern_truth":False}
        if current_only:
            from src.application.services.authoritative_schedule_skill import execute_selected_skill
            skill=execute_selected_skill(db,global_db,project_id,after)
            if skill is not None:result["selected_method_screening"]=skill
            if (skill or {}).get("skill_id")=="GAO_16_89G_BP2_LOGIC_REVIEW_V1":
                if (skill.get("observations") or {}).get("state")!="SCREENED_REVIEW_ONLY":raise ValueError((skill.get("observations") or {}).get("reason","Selected logic screen held."))
                result["comparison_scope"]="CURRENT_NATIVE_LOGIC_REVIEW"
                from src.application.services.authoritative_schedule_skill import logic_summary,logic_limits
                obs=skill["observations"]
                result["summary"]=logic_summary(obs,len(issues),len(after[3]))
                result["scope_limits"]=logic_limits(after,obs)
                from src.application.services.task_interpretation import current_interpretation
                if (current_interpretation() or {}).get("basis")=="MODEL_SELECTED_APPROVED_PROGRAMME_SCENARIO":
                    result["recorded_time_register"]=recorded_time_register(after)
                    if (current_interpretation() or {}).get("scenario_id")=="PROGRAMME_CONTROLS":
                        from src.application.services.programme_controls import controls
                        result["programme_controls"]=controls(after)
                        # Keep literal observations source-bound and separate from computed or inferred logic.
                        if controls(_read(db,c,exact_xer_logic=True))!=result["programme_controls"]:raise ValueError("Programme controls source changed during review.")
                fresh=execute_selected_skill(db,global_db,project_id,_read(db,c,exact_xer_logic=True))
                if fresh!=skill:raise ValueError("Selected method or native dependency source changed during review.")
                from src.application.services.authoritative_schedule_skill import logic_facts
                from src.domain.facts.repository import FactRepository
                FactRepository(db).save_facts(list(logic_facts(db,project_id,query,items[0],skill["observations"])))
            result["native_record_counts"]={"activities":len(after[1]),"relationships":len(after[2]),"calendars":len(after[3])}
            if after[4]=="MSPDI_SOURCE":
                # The exact current source candidate register becomes
                # discoverable in the ordinary programme review; no new method.
                result["native_mspdi_fact_register"]=after[5]["native_mspdi_fact_register"]
            if not logic_selected and skill is None and after[4]=="MSPDI_SOURCE":
                register=native_relation_presence(after)
                result["native_relation_presence"]=register
                result["comparison_scope"]="CURRENT_NATIVE_RELATION_PRESENCE"
                result["summary"]+=f" Independent source endpoint register: {register['task_count']} activity rows and {register['relationship_count']} authored relationship rows. Professional assessment not established."
                if native_relation_presence(_read(db,c))!=register:raise ValueError("Native source relation presence changed during review.")
            if not logic_selected:result["summary"]+=f" {len(after[1])} recorded activities, {len(after[2])} relationships, {len(after[3])} calendars. No baseline variance or delay determined."
        elif after[4]=="XER":
            if exact_revision:
                field_register=revision_register(before,after)
                if revision_register(_read(db,p,exact_xer_logic=True),_read(db,c,exact_xer_logic=True))!=field_register:raise ValueError("Exact native XER field/source-line evidence changed during revision review.")
                result["native_revision_source_register"]=bind_source_quality(db,p,c,field_register)
            result["programme_identity_basis"]="MATCHING_NATIVE_GUID" if after[6] else "LOCAL_ID_AND_PATH_ONLY"
            if not after[6]:
                result["summary"]+=" Native project GUID absent from both files; same project not independently verified."
        checks=[{"check":"exact source and activity identity","status":"PASS"},
          {"check":"calendar interpretation, float applicability and critical path","status":"NOT_COMPUTED"}]
        if exact_revision:
            checks.append({"check":"exact native XER prior/current field and source-line register re-executed","status":"PASS"})
        if logic_selected:
            checks.append({"check":"exact native dependency source and selected GAO checklist re-executed","status":"PASS"})
        task.advance("CHECKED",checks=checks)
    except (ValueError,OSError,KeyError,IndexError) as exc:return finish("HOLD",str(exc))
    return finish("PROPOSED","Current recorded programme evidence only; recorded float is not independently computed." if current_only else "Recorded activity and dependency evidence only. Prior version is not an approved baseline unless confirmed by the engineer.")

def _verify(db,project_id,query,ctx,items):
    if get_engineering_context(db,project_id)!=ctx:raise ValueError("Engineering context changed; regenerate.")
    rows=(_current_schedule(db,project_id,query),) if schedule_current_intent(query) else _versions(db,project_id,query)
    if len(rows)!=len(items):raise ValueError("Programme source scope changed; regenerate.")
    for r,i in zip(rows,items):
        if (r["file_version_id"],r["sha256"])!=(i["file_version_id"],i["source_sha256"]):raise ValueError("Programme revision changed; regenerate.")
        verified_inspector_archive(db,r)
        if Path(db.root_dir).name==".serapeum" and r["file_version_id"]==rows[-1]["file_version_id"]:
            from src.application.services.project_intake import authorized_source
            from src.infra.persistence.original_archive import sha256_file
            live=authorized_source(Path(db.root_dir).parent,r["source_path"])
            if not Path(live).is_file() or sha256_file(live)!=r["sha256"]:
                raise ValueError("Live programme source changed; finish intake before review.")
        if Path(r["source_path"]).suffix.lower() in (".mpp",".xml"):_read(db,r)

def revise_saved_schedule(db,global_db,project_id,run_id):
    """Start a new, explicitly requested attempt; never rewrite the parent."""
    if db.project_id!=project_id:
        raise ValueError("Open the original project before revising.")
    row=db.execute("""SELECT w.query,w.payload_json,r.note,r.created_at FROM engineering_work_runs w
        JOIN engineering_work_reviews r ON r.run_id=w.run_id AND r.project_id=w.project_id
        WHERE w.project_id=? AND w.run_id=? AND w.state='PROPOSED' AND r.decision='REVISE'""",
        (project_id,run_id)).fetchone()
    if not row:raise ValueError("A saved request for revision is required.")
    query,raw,note,reviewed_at=row
    parent=json.loads(raw)
    if parent.get("request_envelope",{}).get("journey")!="U05" or not (schedule_revision_intent(query) or schedule_current_intent(query)):
        raise ValueError("This revision action requires a programme comparison.")
    if get_engineering_context(db,project_id)!=parent["engineering_context"]:
        raise ValueError("Engineering context changed. Submit a new request in the current context.")
    from src.application.services.file_inspector_presentation import resolve_inspector_version
    for item in parent["inputs"]:
        v=resolve_inspector_version(db,file_version_id=item["file_version_id"])
        if (v["sha256"],v["source_path"])!=(item["source_sha256"],item["source_path"]):
            raise ValueError("Prior archived source identity changed.")
        verified_inspector_archive(db,v)
    # A revision note requests review, not an override of sources or method.
    # Read current native versions again and let the engineer assess the result.
    return run_schedule_workflow(db,global_db,project_id,query,revision_of={
        "run_id":run_id,"reason":note,"reviewed_at":reviewed_at})

def review_schedule_workflow(db,project_id,run_id,decision,note,*,global_db=None):
    from src.application.services.engineering_review_state import record_engineering_review
    return record_engineering_review(db,global_db,project_id,run_id,decision,note,
                                     journeys=('U05',),missing_message='No proposed programme review.')

