"""Whole current native XER literal inventory from existing protected rows.
No source decoding guess, parser replacement, schedule calculation or authority.
"""
import hashlib,json,re
from src.application.services.source_recovery import _source,_append,_rows,digest,fact_stage
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
METHOD='XER_AUTHORED_SOURCE_INVENTORY_V1';COMPLETE='XER_SOURCE_INVENTORY_COMPLETE'
MAX_BYTES=8*1024*1024;MAX_ROWS=15000;MAX_FIELDS=400000;MAX_TABLES=128
HOLDS=['Original byte-equivalent native source only: no selected effective calendars, calculated float, CPM, baseline/delay or professional applicability.', 'Undeclared non-ASCII codepage fields retained as exact hex bytes, not interpreted Unicode or currency symbols.', 'Authored rates, accounts, assignments, units, amounts and codes are source literals only, not adopted costs or rates. Empty and missing fields kept distinct.', 'Editable workbook long/control/encoding-held values use lossless byte chunks; the source original, JSON and row links remain authoritative literal evidence.']
sha=lambda b:hashlib.sha256(b).hexdigest()

def eligibility(db,vid):
    ident,archive,meta=_source(db,vid)
    if ident['file_ext']!='.xer' or fact_stage(db,vid).get('status')!='SOURCE_RECOVERY_DISPOSITION_RECORDED':raise ValueError('Exact current XER source disposition required.')
    count=meta.get('raw_xer_row_count');counts=meta.get('raw_xer_table_counts')
    if type(count) is not int or not 0<count<=MAX_ROWS or not isinstance(counts,dict) or len(counts)>MAX_TABLES or meta.get('raw_xer_encoding')!='latin-1' or archive.stat().st_size>MAX_BYTES:raise ValueError('Qualified bounded byte-equivalent XER inventory unavailable.')
    return ident,archive,meta

def _value(b):
    if all(32<=x<=126 for x in b):return b.decode('ascii')
    return {'byte_hex':b.hex(),'status':'UNDECLARED_CODEPAGE_HELD' if any(x>=128 for x in b) else 'LITERAL_CONTROL_BYTES'}

def literal_bytes(v):
    if isinstance(v,str):return v.encode('ascii')
    if not isinstance(v,dict) or set(v)!={'byte_hex','status'}:raise ValueError('Invalid literal source field.')
    b=bytes.fromhex(v['byte_hex'])
    if _value(b)!=v:raise ValueError('Literal source field disposition differs.')
    return b

def _inventory(db,vid):
    ident,archive,meta=eligibility(db,vid);raw=archive.read_bytes()
    if len(raw)>MAX_BYTES or sha(raw)!=ident['source_sha256']:raise ValueError('Current original XER bytes differ.')
    # Compare incumbent protected field inventory with original exact line bytes;
    # only frame header/schema/end and byte offsets, do not decode new fields.
    rows=iter(db.execute('SELECT source_line,source_table,run_id,field_names_json,field_values_json FROM p6_raw_rows WHERE file_version_id=? ORDER BY source_line',(vid,)))
    tables={};framing=[];locators=[];offset=0;table=None;ended=False;count=fields=blanks=0;held=[]
    for n,m in enumerate(re.finditer(rb'[^\r\n]*(?:\r\n|\n|\r|$)',raw),1):
        line_with_end=m.group(0)
        if not line_with_end:continue
        if m.start()!=offset or ended:raise ValueError('Unqualified XER trailing or discontinuous source framing.')
        offset=m.end();line=line_with_end.rstrip(b'\r\n');parts=line.split(b'\t');marker=parts[0]
        loc={'line':n,'byte_span':[m.start(),m.end()],'raw_line_sha256':sha(line_with_end)}
        if marker==b'ERMHDR':
            if n!=1:raise ValueError('Multiple/misplaced XER source header.')
        elif marker==b'%T':
            if not framing or len(parts)!=2:raise ValueError('Unqualified XER table declaration.')
            table=parts[1].decode('ascii')
            if not re.fullmatch(r'[A-Za-z0-9_]{1,26}',table) or table in tables or len(tables)>=MAX_TABLES:raise ValueError('Duplicate/unsupported XER table declaration.')
            tables[table]={'fields':None,'rows':[]}
        elif marker==b'%F':
            if table is None or tables[table]['fields'] is not None:raise ValueError('Unqualified XER table field declaration.')
            schema=[v.decode('ascii') for v in parts[1:]]
            if not schema or len(schema)!=len(set(schema)) or len(schema)>512:raise ValueError('Unqualified XER source field identities.')
            tables[table]['fields']=schema
        elif marker==b'%R':
            if table is None or tables[table]['fields'] is None:raise ValueError('Missing source table schema.')
            r=next(rows,None)
            if r is None or r[0]!=n or r[1]!=table or r[2]!=ident['extraction_run_id']:raise ValueError('Exact current protected row identity differs.')
            names=json.loads(r[3]);values=json.loads(r[4]);schema=tables[table]['fields']
            if names!=schema or not isinstance(values,list) or len(values)>len(schema) or any(not isinstance(v,str) for v in values):raise ValueError('Exact stored source fields differ.')
            b=[v.encode('latin-1') for v in values]
            if b'\t'.join([b'%R',*b])!=line:raise ValueError('Stored XER row bytes differ from original physical source.')
            count+=1;fields+=len(b);blanks+=sum(not v for v in b)
            if count>MAX_ROWS or fields>MAX_FIELDS:raise ValueError('Bounded native XER source review budget exceeded.')
            for i,v in enumerate(b):
                if any(x>=128 for x in v):held.append({'line':n,'table':table,'field_index':i,'field':schema[i],'raw_hex':v.hex(),'status':'UNDECLARED_CODEPAGE_HELD'})
            tables[table]['rows'].append({**loc,'values':[_value(v) for v in b]});locators.append([n,m.start(),m.end(),loc['raw_line_sha256']]);continue
        elif marker==b'%E':
            if len(parts)!=1:raise ValueError('Unexpected XER end marker fields.')
            ended=True
        else:raise ValueError('Unrecognized native XER physical record framing.')
        framing.append({**loc,'marker':marker.decode('ascii'),'source_fields_hex':[v.hex() for v in parts]})
    if offset!=len(raw) or not ended or not framing or framing[0]['marker']!='ERMHDR' or next(rows,None) is not None or any(x['fields'] is None for x in tables.values()):raise ValueError('Incomplete exact XER physical inventory.')
    counts={k:len(v['rows']) for k,v in tables.items()}
    if counts!=meta['raw_xer_table_counts'] or count!=meta['raw_xer_row_count'] or len(held)!=(meta.get('raw_xer_text_disposition') or {}).get('fields_requiring_codepage_review'):raise ValueError('Original XER row/encoding source manifest differs.')
    manifest={'framing':framing,'row_locators':locators,'table_counts':counts,'row_count':count,'field_count':fields,'blank_field_count':blanks,'codepage_holds':held,'source_tables_sha256':digest(tables),'encoding_basis':'BYTE_EQUIVALENT_LATIN1_NOT_AUTHORED_CODEPAGE'}
    if _source(db,vid)[0]!=ident:raise ValueError('Current XER source changed during inventory.')
    return ident,manifest,tables

def snapshot(db,vid,rid=None):
    ident,manifest,tables=_inventory(db,vid);input_sha=digest([ident,METHOD,manifest['source_tables_sha256']]);plan={'source':ident,'assessment_sha256':digest([ident,METHOD])}
    prior=[r for r in _rows(db,ident) if r['kind']=='DISPOSITION' and r['status']==COMPLETE and r['input_sha256']==input_sha]
    if rid is not None:
        prior=[r for r in prior if r['receipt_id']==rid]
        if len(prior)!=1:raise ValueError('Exact native XER inventory receipt unavailable.')
    if prior:
        if len(prior)!=1 or prior[0]['payload']['body']!=manifest:raise ValueError('Exact native XER framing/locator receipt changed.')
        rid=prior[0]['receipt_id']
    else:rid=_append(db,plan,'DISPOSITION',COMPLETE,0,manifest,input_sha)
    m=dict(manifest);m.pop('row_locators')
    result={'comparison_scope':METHOD,'source_register_receipt':rid,'source_manifest':m,'source_tables':tables,'summary':f"{manifest['row_count']} exact native XER rows across {len(tables)} source tables; {manifest['field_count']} literal fields, {len(manifest['codepage_holds'])} codepage-held fields. No CPM or cost/rate adoption.",'holds':HOLDS,'approval_allowed':False}
    inputs=[{'file_version_id':vid,'source_path':ident['source_path'],'source_sha256':ident['source_sha256'],'location':'Original XER physical rows, complete source framing and exact byte locators; receipt '+rid,'authority':'SOURCE_REVIEW_ONLY'}]
    return result,inputs

def validate_saved(db,pid,q,work):
    prior=work['result'];vid=work['inputs'][0]['file_version_id'];result,inputs=snapshot(db,vid,prior['source_register_receipt'])
    if result!=prior or inputs!=work['inputs']:raise ValueError('Saved exact XER source inventory differs.')

def run(db,g,pid,q,vid):
    ctx=get_engineering_context(db,pid);task=EngineeringRequest(db,pid,q,global_db=g,journey='U05',intent=METHOD,deliverable='Complete current native XER source inventory',allowed_tools=(),max_calls=0);result=None;inputs=[]
    def finish(state,reason):
        work={'run_id':task.run_id,'project_id':pid,'phase':(ctx or {}).get('stage'),'engineering_context':ctx,'formula_id':METHOD,'state':state,'reason':reason,'inputs':inputs,'references':[],'tool_results':[],'result':result,'can_govern_truth':False}
        task.finish(state,work,classification='REVIEW_ONLY' if result else 'UNRESOLVED',holds=HOLDS if result else [reason]);response={'answer':reason+('\n'+result['summary'] if result else ''),'mode':'answered' if result else 'refused','supporting_only':True,'engineering_work_run':work,'citations':[{'source_path':i['source_path'],'file_version_id':i['file_version_id'],'location':i['location']} for i in inputs]}
        if result:
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response['artifact_receipt']=export_engineering_dossier(db,g,pid,task.run_id,project_output='Working')
            except (ValueError,OSError,TypeError,KeyError) as exc:response['answer']+='\nDraft export held: '+str(exc)
        return response
    if not validate_current_context(ctx):return finish('HOLD','Set current project engineering context.')
    task.advance('CONTEXT_RESOLVED',context=ctx);task.advance('METHOD_SELECTED',method={'procedure':'U05','algorithm':'Exact current authored XER source record inventory; no programme or resource calculation.'})
    try:
        result,inputs=snapshot(db,vid);task.advance('EVIDENCE_BOUND',evidence_plan=inputs,method_authority='REVIEW_ONLY');task.advance('EXECUTING');validate_saved(db,pid,q,{'result':result,'inputs':inputs});task.advance('CHECKED',checks=[{'check':'Whole persisted protected native row and exact source byte framing/fields','status':'PASS','count':result['source_manifest']['row_count']}])
    except (ValueError,OSError,TypeError,KeyError,RuntimeError) as exc:result=None;return finish('HOLD',str(exc))
    return finish('PROPOSED','Complete native XER source inventory prepared; engineer review required.')
