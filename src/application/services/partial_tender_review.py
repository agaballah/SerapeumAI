"""Approved source-only tender comparison when a drawing table is partly readable.

Native issuer proposal remains exact. Protected visual table candidates are
stored separately and never filled from the issuer or promoted to truth.
"""
from decimal import Decimal
import re,json
from src.application.services import tender_schedule_reconciliation as tender
from src.application.services.source_recovery import _source,_rows,_append,digest
from src.application.services.ruled_table_source_review import review_current_pdf_table
from src.application.services.pdfium_raw_text_review import read_page
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
KIND="PARTIAL_TENDER_TABLE_RECONCILIATION_V1"
BASIS="MODEL_SELECTED_APPROVED_PARTIAL_TENDER_COMPARISON"
STATUS="EXACT_SELECTED_TENDER_TABLE_SOURCE_REVIEW_ONLY"
ROLES=("item","specification","description","unit","quantity","as_built")
SCENARIO={"scenario_id":"PARTIAL_TENDER_TABLE_RECONCILIATION","procedure":"U02","method":KIND,"description":"Compare an exact issued proposal with an engineer-selected complete drawing table whose OCR/native source reading is partial. All issuer items receive explicit source dispositions; no missing drawing row reconstructed, measured work or payment inferred."}
COMMAND=re.compile(r'\s*(?:prepare|review|create|produce)\s+(?:a\s+)?partial tender schedule reconciliation from\s+"([^"\r\n]+\.pdf)"\s+and\s+"([^"\r\n]+\.pdf)"[.]?\s*',re.I)
def intent(q):return isinstance(q,str) and bool(re.search(r'\bpartial tender schedule reconciliation\b',q,re.I))
def norm(s):return ' '.join(str(s).split())
def qty(s):
    if not isinstance(s,str) or not re.fullmatch(r'\d+(?:,\d{3})*(?:\.\d+)?',s):return None
    n=Decimal(s.replace(',',''))
    return n if n.is_finite() and n<=Decimal('1000000000') else None

def _validate_selection(s):
    if not isinstance(s,dict) or set(s)!={'kind','table','column_roles','proposal','method_page','project_identity_literal'} or s['kind']!=KIND:raise ValueError('Select exact complete drawing region, six physical column roles, full issuer proposal and measurement clause.')
    if s['column_roles']!=list(ROLES):raise ValueError('Explicit ordered six-column selection required; no inferred header mapping.')
    t=s['table'];p=s['proposal'];m=s['method_page']
    if set(t)!={'file_version_id','page','region_user_points','language'} or set(p)!={'file_version_id','pages'} or set(m)!={'file_version_id','page'} or p['file_version_id']!=m['file_version_id'] or p['file_version_id']==t['file_version_id']:raise ValueError('Exact distinct drawing/proposal source and procedure page required.')
    if not isinstance(p['pages'],list) or not 1<=len(p['pages'])<=6 or type(m['page']) is not int or m['page']<1:raise ValueError('Bounded exact proposal and method source pages required.')
    if not isinstance(s['project_identity_literal'],str) or not 3<=len(s['project_identity_literal'])<=200:raise ValueError('Exact issued project identity selection required.')

def select(db,pid,q,llm,s):
    if not intent(q):return None
    from src.application.services.task_interpretation import _clarify,_mapped,_sources,SCENARIO_SYSTEM
    def hold(x):return _clarify(q,x,x)
    m=COMMAND.fullmatch(q)
    if not m:return hold('Name two exact PDF originals and select a complete drawing table region and issuer proposal.')
    try:
        _validate_selection(s);src=_sources(db,pid,{'pdf'});ids=[]
        for name in m.groups():
            hits=[x for x in src if x['name'].casefold()==name.casefold()]
            if len(hits)!=1:raise ValueError('Named original missing or ambiguous.')
            ids.append(hits[0]['file_version_id'])
        if ids!=[s['table']['file_version_id'],s['proposal']['file_version_id']]:raise ValueError('Named sources differ from exact review selection.')
        for vid in ids:_source(db,vid)
    except (KeyError,TypeError,ValueError,OSError,RuntimeError) as e:return hold(str(e))
    if llm is None or not hasattr(llm,'chat_json'):return hold('Configured local model unavailable for approved scenario selection.')
    schema={'type':'object','properties':{'scenario':{'type':'string','enum':[SCENARIO['scenario_id'],'CLARIFY']},'source':{'type':'string','enum':['S1','NONE']}},'required':['scenario','source'],'additionalProperties':False}
    try:a=llm.chat_json(system=SCENARIO_SYSTEM,user=json.dumps({'request':q,'approved_scenario':SCENARIO,'source_choices':{'S1':list(m.groups())},'authority':'REVIEW_ONLY'}),schema=schema,enforce_transport_schema=True,task_type='universal',temperature=0,max_tokens=80)
    except Exception:a=None
    if a!={'scenario':SCENARIO['scenario_id'],'source':'S1'}:return hold('Approved scenario or exact source group not selected.')
    r=_mapped(q,q,'U02',s);r.update(basis=BASIS,scenario_id=SCENARIO['scenario_id'],approved_scenario=SCENARIO.copy(),model_selection=a);return r

def _table_receipt(db,s,capture):
    sel=s['table'];vid=sel['file_version_id'];ident,_,_=_source(db,vid)
    inp=digest([ident,sel,s['column_roles'],STATUS]);saved=[r for r in _rows(db,ident) if r['status']==STATUS and r['input_sha256']==inp and r['page_no']==sel['page']]
    if len(saved)>1:raise ValueError('Ambiguous exact source table receipt.')
    if saved:r=saved[0];rec=r['payload']['body']['receipt'];rid=r['receipt_id']
    elif capture:
        rec=review_current_pdf_table(db,sel)
        if rec['table']['status'] not in ('TABLE_OCR_REVIEW_ONLY','NATIVE_TABLE_REVIEW_ONLY'):raise ValueError('Selected table source geometry or reading held; no fabricated row.')
        rid=_append(db,{'source':ident,'assessment_sha256':digest([ident,inp])},'DISPOSITION',STATUS,sel['page'],{'receipt':rec,'column_roles':s['column_roles'],'authority':'SOURCE_REVIEW_ONLY'},inp)
    else:raise ValueError('Exact current immutable drawing table receipt unavailable.')
    if rec.get('selection')!=sel or rec.get('extraction_run_id')!=ident['extraction_run_id'] or rec.get('source_sha256')!=ident['source_sha256'] or rec.get('can_govern_truth') is not False:raise ValueError('Stored drawing source receipt identity changed.')
    table=rec['table'];primary=read_page(db,vid,sel['page'])
    if rec['source_native_binding']=='STORED_SOURCE_MATCHED':
        stable=lambda m:{k:v for k,v in m.items() if k not in ('run_id','first_ordinal')}
        if primary.get('status')!='NATIVE_TEXT_CAPTURED' or stable(primary['manifest'])!=stable(table['native_text_manifest']):raise ValueError('Stored drawing source manifest changed.')
    if rec['table']['status'] not in ('TABLE_OCR_REVIEW_ONLY','NATIVE_TABLE_REVIEW_ONLY') or _source(db,vid)[0]!=ident:raise ValueError('Drawing source changed or is unqualified.')
    return rec,rid,ident

def candidate_rows(rec):
    """Preserve physical row/cell candidates and unresolved rows, no repair."""
    table=rec['table'];native=table['status']=='NATIVE_TABLE_REVIEW_ONLY';lane=table['native'] if native else table['ocr'];out={};other=[]
    for row in lane.get('rows',[]):
        cells=row.get('cells',[]);candidates=[]
        for c in cells:
            reading=c.get('native_reading_status') if native else c.get('reading_status');values=[c.get('native_literal')] if native else c.get('reading_candidates',[])
            literal=values[0] if (native and reading=='NATIVE_SOURCE_REVIEW_ONLY' and len(values)==1 and isinstance(values[0],str)) or (not native and reading in ('AGREE_REVIEW_ONLY','EMPTY_REVIEW_ONLY') and len(values)==2 and isinstance(values[0],str) and values[0]==values[1]) else None
            candidates.append({'column':c.get('column'),'column_span':c.get('column_span'),'bbox':c.get('bbox'),'literal':literal,'reading_status':reading,'reading_candidates':values,'source_crop_sha256':c.get('source_crop_sha256'),'source_char_indices':c.get('source_char_indices')})
        physical={'physical_row':row.get('row'),'row_status':row.get('status'),'cells':candidates,'source_lane':'NATIVE_SOURCE_REVIEW_ONLY' if native else 'OCR_CANDIDATE_REVIEW_ONLY'}
        if len(candidates)!=6 or any(c['column']!=i or c['column_span']!=1 for i,c in enumerate(candidates)):
            other.append(physical);continue
        raw=candidates[0]['literal']
        if not isinstance(raw,str) or not re.fullmatch(r'\d{1,6}',raw):other.append(physical);continue
        k=str(int(raw));out.setdefault(k,[]).append(physical)
    return out,other

def snapshot(db,s,*,capture=False):
    _validate_selection(s);rec,rid,ident=_table_receipt(db,s,capture);draw,unbound=candidate_rows(rec)
    proposal=tender._proposal(db,s['proposal'],'Issued estimated proposal item');vid=s['proposal']['file_version_id'];p=s['proposal']['pages'][0];method=s['method_page']['page'];pp=tender._pages(db,vid,[p,method] if p!=method else [p]);r,_,raw=pp[p]
    identity=tender._quote(r,p,raw,s['project_identity_literal'],'Issued selected project identity')
    mr,text,mraw=pp[method];clause=[]
    for num in ('1.03','1.06'):
        m=re.search(r'(?m)^'+re.escape(num)+r'\s+.*?(?=\n1\.\d\d\s|\nEND OF SECTION 01250)',text,re.S)
        if not m:raise ValueError('Exact current measurement basis not established; select governing project source scope.')
        clause.append(tender._quote(mr,method,mraw,m[0].strip(),'Project measurement basis '+num))
    if not all(x in norm(text) for x in ('MEASUREMENT AND BASIS OF PAYMENT','END OF SECTION 01250')):raise ValueError('Exact project measurement/payment section absent.')
    src=tender._source(db,ident['file_version_id']);dref=tender._ref(src,s['table']['page'],'Engineer-selected drawing table, raw source review only',{'status':'DRAWING_TABLE_SOURCE_REVIEW_ONLY','receipt_id':rid,'source_pixels_sha256':rec['table']['source_pixels_sha256'],'region_user_points':s['table']['region_user_points']},'Partial drawing table source')
    inputs=[dref,identity,*clause,*[v['source'] for v in proposal.values()]];rows=[];holds=[]
    for k,issuer in proposal.items():
        hit=draw.get(k,[]);x=hit[0] if len(hit)==1 else None;cells=dict(zip(ROLES,x['cells'])) if x else None;dv=lambda name:cells[name]['literal'] if cells else None
        q=qty(dv('quantity'));iq=Decimal(issuer['quantity']);same_desc=bool(cells and dv('description') is not None and norm(dv('description')).casefold()==norm(issuer['description']).casefold());same_unit=bool(cells and dv('unit') is not None and norm(dv('unit')).casefold()==norm(issuer['unit']).casefold());delta=None
        if not x:status='DRAWING_IDENTITY_MISSING_OR_DUPLICATE_HOLD'
        elif any(dv(c) is None for c in ('description','unit','quantity')) or q is None:status='DRAWING_CELL_READING_HOLD'
        elif not same_desc:status='DESCRIPTION_LITERAL_DIFFERENCE_REVIEW_HOLD'
        elif not same_unit:status='UNIT_LITERAL_DIFFERENCE_REVIEW_HOLD'
        else:
            delta=format(q-iq,'f');status='MATCHING_ESTIMATED_SOURCE_CANDIDATES_REVIEW_ONLY' if q==iq else 'DIFFERING_ESTIMATED_SOURCE_CANDIDATES_REVIEW_HOLD'
        if 'HOLD' in status:holds.append(f'Item {k}: {status}. No drawing value inferred from issuer.')
        rows.append({'item':k,'status':status,'issuer':issuer,'drawing':x,'drawing_cell_roles':cells,'drawing_source_receipt_id':rid,'drawing_source':dref,'same_description_literal':same_desc,'same_unit_literal':same_unit,'candidate_delta_same_written_unit':delta,'payable_quantity':None,'approval_allowed':False})
    extras={k:v for k,v in draw.items() if k not in proposal};dupes={k:v for k,v in draw.items() if len(v)>1};holds.extend(['All issuer rows are estimated quantities; visual candidates including agreement are not verified drawing text or actual measured/payable quantities.','Explicit selected drawing and issuer group; project identity only verified from issuer source. Drawing title/header interpretation and method applicability require engineer confirmation.','Blank as-built cells do not mean zero quantities. Unit abbreviations are not converted without explicit adopted basis. Full measurement and governing contract authority remain held.'])
    if extras or dupes:holds.append('Unmatched or duplicate physical drawing candidate identities retained, never silently discarded.')
    counts={k:sum(r['status']==k for r in rows) for k in sorted({r['status'] for r in rows})}
    result={'comparison_scope':KIND,'summary':f'{len(rows)} issuer item dispositions, {sum(r["drawing"] is not None for r in rows)} uniquely identified drawing candidate rows; engineering review only.','selection':s,'source_receipt_id':rid,'source_pixels_sha256':rec['table']['source_pixels_sha256'],'project_identity':identity,'project_measurement_clauses':clause,'rows':rows,'counts':counts,'unbound_physical_rows':unbound,'unmatched_candidate_rows':extras,'duplicate_candidate_rows':dupes,'holds':holds,'approval_allowed':False,'can_govern_truth':False}
    return inputs,result

def run(db,g,pid,q,s):
    from src.application.services.task_interpretation import current_interpretation
    task=EngineeringRequest(db,pid,q,journey='U02',intent=KIND,deliverable='Partial drawing and issued tender reconciliation draft',allowed_tools=('calculator.local',),max_calls=64,global_db=g);ctx=get_engineering_context(db,pid);inputs=[];result=None;calls=[]
    def finish(state,reason):
        w={'run_id':task.run_id,'project_id':pid,'engineering_context':ctx,'state':state,'reason':reason,'inputs':inputs,'references':[],'result':result if state=='PROPOSED' else None,'tool_results':calls,'can_govern_truth':False};task.finish(state,w,classification='TENDER_SOURCE_COMPARISON_REVIEW_ONLY' if state=='PROPOSED' else 'UNRESOLVED',holds=result['holds'] if state=='PROPOSED' else [reason]);reply={'answer':reason,'mode':'answered' if state=='PROPOSED' else 'refused','supporting_only':True,'engineering_work_run':w,'citations':[{'source_path':e['source_path'],'file_version_id':e['file_version_id'],'location':e['location']} for e in inputs]}
        if state=='PROPOSED':
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:reply['artifact_receipt']=export_engineering_dossier(db,g,pid,task.run_id,project_output='Working')
            except (ValueError,OSError,KeyError,TypeError,ImportError) as e:reply['answer']+=' Draft export held: '+str(e)
        return reply
    try:
        if (current_interpretation() or {}).get('basis')!=BASIS or not validate_current_context(ctx) or ctx['stage']!='TENDER':raise ValueError('Exact approved model selection and current tender context required.')
        task.advance('CONTEXT_RESOLVED',context=ctx);task.advance('METHOD_SELECTED',method={'procedure':'U02','algorithm':KIND});inputs,result=snapshot(db,s,capture=True);task.advance('EVIDENCE_BOUND',evidence_plan=inputs,method_authority='REVIEW_ONLY',authority_holds=result['holds']);task.advance('EXECUTING')
        for row in result['rows']:
            if row['candidate_delta_same_written_unit'] is None:continue
            qd=row['drawing_cell_roles']['quantity']['literal'].replace(',','');qi=row['issuer']['quantity'];r=task.execute('calculator.local',{'operation':'subtract','inputs':[qd,qi]});calls.append(r)
            if Decimal(r['tool_response']['result']['computed_result'])!=Decimal(row['candidate_delta_same_written_unit']):raise ValueError('Independent same-unit written arithmetic differs.')
        if snapshot(db,s)!=(inputs,result) or get_engineering_context(db,pid)!=ctx:raise ValueError('Current source evidence changed during comparison.')
        task.advance('CHECKED',checks=[{'check':'Exact current original source and every issuer row disposition','status':'PASS'},{'check':'Deterministic same-written-unit candidate subtraction','status':'PASS'},{'check':'Drawing OCR, physical measurement, governing scope and payment','status':'HOLD'}]);return finish('PROPOSED',result['summary'])
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,ArithmeticError,ImportError) as e:return finish('HOLD',str(e))

def validate_saved(db,pid,work):
    r=work['result'];sel=r['selection'];inputs,actual=snapshot(db,sel)
    receipt=work['request_envelope'].get('task_interpretation') or {}
    if receipt.get('basis')!=BASIS or receipt.get('approved_scenario')!=SCENARIO or receipt.get('model_selection')!={'scenario':SCENARIO['scenario_id'],'source':'S1'} or receipt.get('selection')!=sel or inputs!=work['inputs'] or actual!=r:raise ValueError('Selected current partial tender source evidence changed.')
