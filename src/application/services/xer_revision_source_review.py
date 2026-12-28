"""Read-only source-level field disposition for two exact native XER revisions."""
import hashlib,json
METHOD='EXACT_XER_REVISION_SOURCE_FIELDS_V1'
SCHEMA='xer-revision-source-fields/v1'

def _sha(v):
    return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def _presence(fields,k):
    if fields is None or k not in fields:return {'state':'ABSENT','literal':None}
    value=fields[k]
    return {'state':'PRESENT_EMPTY' if value=='' else 'PRESENT_VALUE','literal':value}

def _inventory(source):
    if source[4]!='XER' or len(source)!=8:raise ValueError('Exact protected native XER row evidence required.')
    m=source[7]
    records={k:{} for k in ('PROJECT','SCHEDOPTIONS','TASK','TASKPRED','CALENDAR')}
    def add(t,key,line,fields):
        if key in records[t] or type(line) is not int or line<1 or not isinstance(fields,dict) or not all(isinstance(k,str) and isinstance(v,str) for k,v in fields.items()):raise ValueError('Missing or ambiguous literal revision row.')
        records[t][key]=(line,fields)
    add('PROJECT',source[0],m['control_project_line'],m['control_project'])
    if m['control_options_line'] is not None:add('SCHEDOPTIONS',source[0],m['control_options_line'],m['control_options'])
    for k,v in m['task_raw_fields'].items():add('TASK',k,m['task_lines'][k],v)
    for k,v in m['control_calendar_fields'].items():add('CALENDAR',k,m['control_calendar_lines'][k],v)
    # Relation occurrence identity must be unique authored ID. If absent,
    # do not invent row correspondence: preserve individual held raw rows.
    relation_ids=[v.get('task_pred_id') for v in m['control_relation_fields']]
    paired=all(relation_ids) and len(set(relation_ids))==len(relation_ids)
    if m['control_relation_fields'] and not paired:
        for line,v in zip(m['relation_lines'],m['control_relation_fields']):add('TASKPRED','UNPAIRED_SOURCE_LINE:'+str(line),line,v)
    else:
        for key,line,v in zip(relation_ids,m['relation_lines'],m['control_relation_fields']):add('TASKPRED',key,line,v)
    return records,not relation_ids or paired

def register(prior,current):
    p,pl=_inventory(prior);c,cl=_inventory(current)
    bytable={};rows=[];changes=[];changed_count=0
    def receipt(r):
        return {'source_line':r[0],'field_count':len(r[1]),'field_sha256':_sha(r[1])} if r else None
    for t in p:
        a,b=p[t],c[t];paired=t!='TASKPRED' or (pl and cl)
        bytable[t]={'prior_rows':len(a),'current_rows':len(b),'pairing':'AUTHORED_NATIVE_ID' if paired else 'HELD_NO_UNIQUE_RELATION_OCCURRENCE_ID'}
        if not paired:
            for side,group in (('PRIOR',a),('CURRENT',b)):
                for k,r in sorted(group.items()):
                    rows.append({'table':t,'native_id':k,'state':'HOLD_UNPAIRED_'+side,'prior':receipt(r) if side=='PRIOR' else None,'current':receipt(r) if side=='CURRENT' else None,'changed_fields':[]})
            continue
        for k in sorted(a.keys()|b.keys()):
            x,y=a.get(k),b.get(k);old=x[1] if x else None;new=y[1] if y else None
            diff=[]
            for v in sorted(set(old or {})|set(new or {})):
                before,after=_presence(old,v),_presence(new,v)
                if before!=after:
                    changed_count+=1
                    if changed_count>2500:raise ValueError('Native revision field change register exceeds bound; no truncated output.')
                    f={'table':t,'native_id':k,'field':v,'prior_line':x[0] if x else None,'current_line':y[0] if y else None,'before':before,'after':after}
                    diff.append(f);changes.append(f)
            rows.append({'table':t,'native_id':k,'state':'ADDED' if x is None else 'REMOVED' if y is None else 'CHANGED_FIELDS' if diff else 'EXACT_FIELDS_EQUAL','prior':receipt(x),'current':receipt(y),'changed_fields':diff})
    if len(rows)>10000:raise ValueError('Native revision source row register exceeds bound.')
    r={'schema':SCHEMA,'scope_tables':bytable,'rows':rows,'changed_fields':changes,'changed_field_count':changed_count,
       'authority':'EXACT_LITERAL_SOURCE_DIFFERENCES_REVIEW_ONLY','effect':'No calculated float, critical path, delay, progress or contractual effect inferred. Field changes are source observations; engineering applicability requires separate selected method and review.'}
    if len(json.dumps(r,ensure_ascii=False).encode())>2*1024*1024:raise ValueError('Native revision source field review exceeds bounded output.')
    return r

def bind_source_quality(db,prior,current,register):
    # Explicitly retain wider intake holds; source-literal register never
    # turns a byte-reversible text projection into certified Unicode.
    coverage=[]
    for role,row in (("prior",prior),("current",current)):
        r=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(row["file_version_id"],)).fetchone()
        if not r:raise ValueError("Revision source coverage unavailable.")
        d=json.loads(r[1] or "{}");text=d.get("raw_xer_text_disposition") or {}
        coverage.append({"role":role,"file_version_id":row["file_version_id"],"extraction_status":r[0],
                         "text_disposition":text.get("status"),"fields_requiring_codepage_review":text.get("fields_requiring_codepage_review",0),
                         "coverage_holds":d.get("coverage_holds",[])})
    return {**register,"source_coverage":coverage,"source_literal_encoding":"Native XER fields retained as byte-reversible Latin-1 projection; unqualified export codepage is not certified Unicode."}
