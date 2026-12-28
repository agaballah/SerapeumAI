"""Exact-key comparison of two extracted CSV/TSV registers.
The engineer selects the keys; no fuzzy joining, schedule inference or approval.
Uses the original reader's persisted literal row records, not a second extractor.
"""
import csv,io,json,re
from collections import Counter,defaultdict
from pathlib import Path
from src.application.services.engineering_document_workflow import _explicit_current_version,_current_version_check
from src.application.services.file_inspector_presentation import verified_inspector_archive
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.engineering_boq_workflow import _identity
from src.engine.extractors.structured_source import validate_chunks,RECORD_TYPE,MAX_BYTES,select_delimited_source

METHOD="EXPLICIT_STRUCTURED_KEY_REVIEW_V1"
COMMAND=re.compile(r'^\s*(?:please\s+)?compare (?:the )?records in "([^"\r\n]+\.(?:csv|tsv))" with "([^"\r\n]+\.(?:csv|tsv))" by ([^\r\n]+?)\s*\.?\s*$',re.I)
LIMIT="Exact engineer-selected source keys and literal fields only. Missing rows are not proof of omissions in work; source status labels are not independent performance assessments."
MAX_ROWS=10000

AUTHORED_COMMAND=re.compile(r'^\s*(?:please\s+)?(?:review|show|list) (?:the )?(?:(risk|RFI|submittal|authored) )?register (?:in|from) "([^"\r\n]+\.(?:xlsx|xlsm))"\.?(?:\s*)$',re.I)
def intent(query):
    return bool(COMMAND.fullmatch(query) or AUTHORED_COMMAND.fullmatch(query))

DATE_SUFFIX=re.compile(r";\s*compare date fields (.+?) as (DMY|MDY|YMD)\s*\.?$",re.I)
DATE_LIMIT="Selected written calendar-date differences only (right minus left, calendar days). A blank or invalid date remains held. No approved baseline, actual progress, working-day delay, critical path or entitlement is inferred."
def _date_selection(query):
    match=DATE_SUFFIX.search(query)
    if not match:return query,None
    cols=[]
    for field in match[1].split(','):
        pair=field.strip().split('=')
        if len(pair) not in (1,2) or any(not x.strip() for x in pair):raise ValueError("Select exact date field mappings.")
        cols.append((pair[0].strip(),pair[-1].strip()))
    if not 1<=len(cols)<=4 or any(len({p[i] for p in cols})!=len(cols) for i in (0,1)):
        raise ValueError("Select one to four distinct date fields per source.")
    return query[:match.start()].strip(),(cols,match[2].upper())
def _selection(query):
    base,_=_date_selection(query)
    match=COMMAND.fullmatch(base)
    if not match:raise ValueError("Select two CSV/TSV registers and exact key columns, using prior=current mappings if names differ.")
    a,b,keys=match.groups()
    pairs=[]
    for key in keys.split(","):
        col=key.strip().split("=")
        if len(col) not in (1,2) or any(not v.strip() for v in col):
            raise ValueError("Select unambiguous exact key column mappings.")
        pairs.append((col[0].strip(),col[-1].strip()))
    if not 1<=len(pairs)<=5 or any(len(set(x[i] for x in pairs))!=len(pairs) for i in (0,1)):
        raise ValueError("Select one to five distinct key columns per source.")
    return a,b,pairs

def _load(db,project,selector):
    groups={}
    for r in db.execute("""SELECT fv.* FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id
          WHERE fr.project_id=? ORDER BY fv.imported_at DESC,fv.rowid DESC""",(project,)):
        row=dict(r);groups.setdefault(row["file_id"],[]).append(row)
    row=_explicit_current_version(db,groups,selector);_current_version_check(db,project,row)
    ext=row["file_ext"].lower()
    if ext not in (".csv",".tsv"):raise ValueError("Selected file is not a CSV/TSV register.")
    archive=verified_inspector_archive(db,row)
    if archive.stat().st_size>MAX_BYTES:raise ValueError("Register exceeds source reader budget.")
    run=db.execute("SELECT run_id,status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(row["file_version_id"],)).fetchone()
    if not run or run[1]!="SUCCESS":raise ValueError("Complete successful literal extraction required: "+selector)
    meta=json.loads(run[2]);manifest=meta.get("structured_literal_source",{})
    rec=[];items=[]
    for ordinal,native_id,record_type,raw,sha in db.execute("""SELECT ordinal,native_or_derivative_id,record_type,raw_json,derivative_sha256
             FROM native_reader_records WHERE run_id=? AND file_version_id=? AND record_type=? ORDER BY ordinal""",
             (run[0],row["file_version_id"],RECORD_TYPE)):
        payload=json.loads(raw);rec.append({"type":"native_reader_record","data":{"ordinal":ordinal,"record_type":record_type,"raw":payload,"derivative_sha256":sha}})
        if native_id!=f"literal-source:{ordinal}" or payload.get("extension")!=ext:raise ValueError("Literal row receipt identity differs.")
        items.extend(payload["items"])
    validate_chunks(rec,manifest,row["sha256"])
    # Independent full read of the bounded, immutable original verifies
    # cells and physical line references; no inferred schema or guessed fields.
    encoding=manifest["encoding"];bom=manifest["bom_bytes"]
    raw=archive.read_bytes();source=raw[bom:].decode(encoding)
    body,delimiter,disposition,holds=select_delimited_source(source,ext)
    if holds or delimiter is None:raise ValueError("Delimited source separator is held; exact source review required.")
    # Validate the recorded decision, then independently reconstruct exact
    # row locations. Older comma/TSV receipts may replay only if unchanged.
    if meta.get("delimiter", "\t" if ext==".tsv" else ",")!=delimiter:
        raise ValueError("Stored delimiter differs from current source evidence; complete intake first.")
    if "delimiter_policy_version" in meta and any(meta.get(k)!=disposition.get(k) for k in
            ("delimiter_policy_version","delimiter_disposition","source_data_start_line","separator_directive")):
        raise ValueError("Stored delimiter decision differs from current source evidence.")
    reader=csv.reader(io.StringIO(body,newline=""),delimiter=delimiter,strict=True)
    original=[];prev=0;offset=disposition["source_data_start_line"]-1
    for n,values in enumerate(reader,1):
        if n>MAX_ROWS+1:raise ValueError("Register exceeds bounded comparison: select a smaller source scope.")
        original.append({"row":n,"line_start":prev+1+offset,"line_end":reader.line_num+offset,"cells":values});prev=reader.line_num
    if original!=items or not items:raise ValueError("Persisted literal rows do not match exact original.")
    headers=items[0]["cells"]
    if not headers or len(set(headers))!=len(headers) or not all(headers) or len(headers)>80:
        raise ValueError("Blank or duplicate column header; explicit clean register required.")
    return row,headers,items[1:]

def reconcile(left,right,pairs):
    lh,lrows=left;rh,rrows=right
    if any(a not in lh or b not in rh for a,b in pairs):raise ValueError("Selected key column missing in original header.")
    lkeys=[lh.index(a) for a,_ in pairs];rkeys=[rh.index(b) for _,b in pairs]
    shared=[x for x in lh if x in rh and x not in {a for a,_ in pairs} and x not in {b for _,b in pairs}]
    def index(headers,rows,keycols):
        keys=defaultdict(list);held=[];empty=[]
        for r in rows:
            c=r["cells"];loc=[r["row"],r["line_start"],r["line_end"]]
            if not any(c):empty.append(loc);continue
            if len(c)!=len(headers) or any(not c[i].strip() for i in keycols):
                held.append(loc);continue
            keys[tuple(c[i] for i in keycols)].append(r)
        return keys,held,empty
    l,lheld,lempty=index(lh,lrows,lkeys);r,rheld,rempty=index(rh,rrows,rkeys)
    counts=Counter();field_counts=Counter();register=[];extra={x:Counter() for x in rh if x not in lh and x not in {b for _,b in pairs}}
    def entries(rows,headers):
        return [{"row":x["row"],"line_start":x["line_start"],"line_end":x["line_end"],"cells":dict(zip(headers,x["cells"]))} for x in rows]
    for key in sorted(set(l)|set(r)):
        old,new=l.get(key,[]),r.get(key,[])
        checks={}
        if len(old)>1 or len(new)>1:state="HOLD_DUPLICATE_KEY"
        elif not old:state="RIGHT_ONLY"
        elif not new:state="LEFT_ONLY"
        else:
            state="EXACT_KEY_MATCH"
            for col in shared:
                av,bv=old[0]["cells"][lh.index(col)],new[0]["cells"][rh.index(col)]
                check="AGREES" if av==bv else "DIFFERS"
                checks[col]=check;field_counts[col,check]+=1
        if len(new)==1:
            for col,dist in extra.items():dist[new[0]["cells"][rh.index(col)]]+=1
        counts[state]+=1
        register.append({"key":list(key),"status":state,"left":entries(old,lh),"right":entries(new,rh),"literal_checks":checks})
    summary=(f"{counts['EXACT_KEY_MATCH']} exact key matches; {counts['LEFT_ONLY']} left-only; "
             f"{counts['RIGHT_ONLY']} right-only; {counts['HOLD_DUPLICATE_KEY']} ambiguous duplicate keys.")
    return {"summary":summary,"comparison_scope":METHOD,"key_mapping":[list(x) for x in pairs],"shared_columns":shared,
            "left_headers":lh,"right_headers":rh,"left_rows":len(lrows),"right_rows":len(rrows),
            "counts":{k:counts[k] for k in ("EXACT_KEY_MATCH","LEFT_ONLY","RIGHT_ONLY","HOLD_DUPLICATE_KEY")},"field_counts":{c:{s:field_counts[c,s] for s in ("AGREES","DIFFERS")} for c in shared},
            "right_only_column_values":{k:dict(v) for k,v in extra.items()},"row_register":register,
            "held_rows":{"left":lheld,"right":rheld},"empty_rows":{"left":lempty,"right":rempty},
            "source_limit":LIMIT,"approval_allowed":False,"can_govern_truth":False}

def compare_calendar_dates(result,selection):
    """Independent literal date check over the already qualified exact-key rows.
    No date guessing, schedule scheduling, status or baseline authority.
    """
    from datetime import date
    pairs,order=selection
    if any(a not in result['left_headers'] or b not in result['right_headers'] for a,b in pairs):
        raise ValueError("Selected date field is missing from the original headers.")
    def parse(value):
        if not value:return None,"MISSING"
        m=re.fullmatch(r"(\d{1,4})([-/.])(\d{1,2})\2(\d{1,4})",value)
        if not m:return None,"INVALID"
        parts=dict(zip(order,(m[1],m[3],m[4])))
        if len(parts['Y'])!=4 or any(len(parts[k])>2 for k in ('D','M')):return None,"INVALID"
        try:return date(int(parts['Y']),int(parts['M']),int(parts['D'])),"RECORDED"
        except ValueError:return None,"INVALID"
    records=[];counts=Counter()
    for row in result['row_register']:
        for left,right in pairs:
            rec={'key':row['key'],'left_field':left,'right_field':right,'left_row':None,'right_row':None,'left_literal':None,'right_literal':None,'calendar_days':None}
            if len(row['left'])==1:
                a=row['left'][0];rec.update(left_row=a['row'],left_literal=a['cells'][left])
            if len(row['right'])==1:
                b=row['right'][0];rec.update(right_row=b['row'],right_literal=b['cells'][right])
            if row['status']!='EXACT_KEY_MATCH':status=row['status'] if row['status'].startswith('HOLD_') else 'HOLD_'+row['status']
            else:
                a,ast=parse(rec['left_literal']);b,bst=parse(rec['right_literal'])
                if ast!='RECORDED' or bst!='RECORDED':status='HOLD_'+ast+'_'+bst
                else:
                    days=(b-a).days;rec['calendar_days']=days
                    status='RIGHT_LATER' if days>0 else 'RIGHT_EARLIER' if days<0 else 'SAME_DATE'
            rec['status']=status;counts[status]+=1;records.append(rec)
    return {'date_order':order,'date_mapping':[list(x) for x in pairs],'counts':dict(sorted(counts.items())),
            'date_checks':records,'method_limit':DATE_LIMIT}

def _compute(db,project,query):
    a,b,pairs=_selection(query)
    prior,lh,lr=_load(db,project,a);current,rh,rr=_load(db,project,b)
    if prior["file_version_id"]==current["file_version_id"]:raise ValueError("Select two distinct original source versions.")
    inputs=[_identity(row,label,"Exact literal source rows; key and line spans in register","Original authored CSV/TSV rows")
            for row,label in ((prior,"left"),(current,"right"))]
    result=reconcile((lh,lr),(rh,rr),pairs)
    _,date_selection=_date_selection(query)
    if date_selection:result["calendar_date_review"]=compare_calendar_dates(result,date_selection)
    # Check source registers and immutable archives again before saving.
    for row in (prior,current):_current_version_check(db,project,row);verified_inspector_archive(db,row)
    return inputs,result

def validate_saved(db,project,query,work):
    inputs,result=_compute(db,project,query)
    if inputs!=work["inputs"] or result!=work["result"]:raise ValueError("Keyed register evidence or source revisions changed; run comparison again.")

def review_authored_register(db,project,query,*,selected_version=None):
    """Existing source review route; read confirmed stage-2 register candidates, not raw guesses."""
    from src.engine.builders.register_builder import RegisterBuilder,FACT_TYPE,LINK_TYPE,canonical,VERSION
    match=AUTHORED_COMMAND.fullmatch(query);kind,selector=match.groups()
    try:
        groups={}
        for r in db.execute("""SELECT fv.* FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id
          WHERE fr.project_id=? ORDER BY fv.imported_at DESC,fv.rowid DESC""",(project,)):
            row=dict(r);groups.setdefault(row["file_id"],[]).append(row)
        row=_explicit_current_version(db,groups,selector);_current_version_check(db,project,row);vid=row["file_version_id"]
        if selected_version is not None and vid!=selected_version:raise ValueError("Selected register source changed.")
        job=db.execute("""SELECT result_json FROM job_queue WHERE project_id=? AND type_name='BUILD_FACTS'
             AND status='COMPLETED' AND json_extract(payload_json,'$.builder_type')='register'
             AND json_extract(payload_json,'$.snapshot_id')=? AND length(CAST(result_json AS BLOB))<=8388608
             ORDER BY rowid DESC LIMIT 1""",(project,vid)).fetchone()
        if not job:raise ValueError("Current completed register candidate build is unavailable.")
        saved=json.loads(job[0]);report=saved.get("register_source_review")
        if not saved.get("register_builder_v2") or not isinstance(report,dict):raise ValueError("Current register source receipt unavailable.")
        builder=RegisterBuilder(db);current=builder.inspect(project,vid)
        # Legacy readback was performed once when the exact job receipt was
        # created; current raw source/cell hashes must remain unchanged.
        if current["source_binding"]=="LEGACY_RECEIPT_RECHECK_REQUIRED" and report.get("source_binding")=="EXACT_PROTECTED_LEGACY_READBACK":
            current["source_binding"]="EXACT_PROTECTED_LEGACY_READBACK"
        if canonical(current)!=canonical(report):raise ValueError("Register source revision, row or disposition changed; rebuild required.")
        expected=builder.facts_from_report(project,current);expected_by_id={f.fact_id:f for f in expected}
        facts={};by_row={f.inputs[0].location["row_id"]:f for f in expected if f.fact_type==FACT_TYPE}
        for fact in db.execute("""SELECT DISTINCT f.* FROM facts f JOIN fact_inputs i ON i.fact_id=f.fact_id
             WHERE f.project_id=? AND i.file_version_id=? AND f.method_id=? AND f.fact_type IN (?,?)""",(project,vid,VERSION,FACT_TYPE,LINK_TYPE)):
            if fact["fact_id"] not in expected_by_id:raise ValueError("Unexpected register candidate identity.")
            f=expected_by_id[fact["fact_id"]];expected_value=canonical(f.value) if isinstance(f.value,(dict,list)) else str(f.value)
            saved_value=canonical(json.loads(fact["value_json"])) if isinstance(f.value,(dict,list)) else fact["value_json"]
            anchors=[(i[0],canonical(json.loads(i[1]))) for i in db.execute("SELECT file_version_id,location_json FROM fact_inputs WHERE fact_id=?",(f.fact_id,))]
            if saved_value!=expected_value or anchors!=[(i.file_version_id,canonical(i.location)) for i in f.inputs] or fact["subject_id"]!=f.subject_id:
                raise ValueError("Register candidate source lineage differs.")
            facts[f.fact_id]=fact["status"]
        if set(facts)!=set(expected_by_id):raise ValueError("Register candidate denominator changed.")
        chosen=[s for s in current["sheets"] if not kind or kind.casefold()=="authored" or s["profile"]==kind.upper()+"_REGISTER"]
        if not chosen:raise ValueError("No explicitly qualified register profile in the selected workbook; no register meaning inferred.")
        lines=[];citations=[]
        for s in chosen:
            lines.append(f'{s["sheet"]}: {s["counts"].get("AUTHORED_ROW_CANDIDATE",0)} authored candidates, {s["counts"].get("TEMPLATE_SLOT_NO_FACT",0)} template slots, {sum(v for k,v in s["counts"].items() if k not in ("AUTHORED_ROW_CANDIDATE","TEMPLATE_SLOT_NO_FACT"))} held rows.')
            for r in s["dispositions"]:
                if r["state"]!="AUTHORED_ROW_CANDIDATE":continue
                f=by_row[r["row_id"]]
                if facts[f.fact_id]!="CANDIDATE":continue
                fields=r["fields"];lines.append(f'{r["source_id"]}: {fields["TITLE"]["raw_cell"]} ({s["sheet"]}!{fields["ID"]["cell"]}, {fields["TITLE"]["cell"]})')
                citations.append({"source_path":row["source_path"],"file_version_id":vid,"location":f'{s["sheet"]}, row {r["row"]}, cells {fields["ID"]["cell"]}, {fields["TITLE"]["cell"]}',"authority":"support_only","fact_id":f.fact_id})
        return {"answer":"Authored register candidates only; no risk rating, status approval or engineering judgment inferred.\n"+"\n".join(lines),
                "mode":"answered","supporting_only":True,"can_govern_truth":False,"citations":citations,"register_review":current,"candidate_fact_statuses":facts}
    except (ValueError,OSError,RuntimeError,TypeError,KeyError,AttributeError) as exc:
        return {"answer":"Register source review held: "+str(exc)[:300],"mode":"refused","supporting_only":True,"can_govern_truth":False,"citations":[]}

def run(db,global_db,project,query):
    if AUTHORED_COMMAND.fullmatch(query):return review_authored_register(db,project,query)
    task=EngineeringRequest(db,project,query,global_db=global_db,journey="U02",intent=METHOD,deliverable="Exact-key source register comparison",allowed_tools=(),max_calls=0)
    ctx=get_engineering_context(db,project);inputs=[];result=None
    def finish(state,reason):
        payload={"run_id":task.run_id,"project_id":project,"engineering_context":ctx,"phase":(ctx or {}).get("stage"),"formula_id":"U02 exact keyed register review","state":state,"reason":reason,"inputs":inputs,"references":[],"tool_results":[],"result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,payload,classification="STRUCTURED_SOURCE_COMPARISON_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",holds=[LIMIT] if state=="PROPOSED" else [reason])
        return {"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":payload,"citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"],"authority":"support_only"} for i in inputs]}
    if not validate_current_context(ctx):return finish("HOLD","Configure project role, discipline and stage before comparing records.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U02","algorithm":METHOD,**({"date_check":"explicit written calendar-date comparison, right minus left"} if DATE_SUFFIX.search(query) else {})})
    try:
        inputs,result=_compute(db,project,query)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="HOLD",authority_holds=[LIMIT])
        task.advance("EXECUTING")
        if get_engineering_context(db,project)!=ctx:raise ValueError("Engineering context changed.")
        task.advance("CHECKED",checks=[{"check":"Original literal rows, persisted chunk digests and physical line locations","status":"PASS"},{"check":"Exact unique selected key matching; missing or ambiguous held","status":"PASS"},{"check":"Professional interpretation","status":"REVIEW_ONLY"}])
    except (ValueError,KeyError,OSError,RuntimeError,UnicodeError,csv.Error) as exc:return finish("HOLD",str(exc))
    answer=result["summary"]+f" Empty rows: {len(result['empty_rows']['left'])} left, {len(result['empty_rows']['right'])} right. "+LIMIT
    for field,values in result["right_only_column_values"].items():
        if len(values)<=8:answer+=" Recorded "+field+": "+", ".join(f"{k or '[empty]'}: {v}" for k,v in sorted(values.items()))+"."
    if result.get("calendar_date_review"):
        calendar=result["calendar_date_review"];answer+=" Written calendar-date checks: "+", ".join(f"{k}: {v}" for k,v in calendar["counts"].items())+". "+DATE_LIMIT
    response=finish("PROPOSED",answer)
    from src.application.services.engineering_dossier import export_engineering_dossier
    try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project,task.run_id,project_output="Working")
    except (ValueError,OSError,KeyError,TypeError) as exc:response["answer"]+=" Draft export held: "+str(exc)
    return response
