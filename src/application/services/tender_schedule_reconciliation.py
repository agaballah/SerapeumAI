"""Bounded engineer-selected native tender schedule / proposal reconciliation.

Raw extraction remains untouched. Existing protected ruled table and native
quote readers provide evidence. No unit equivalence, payable measure, price,
contract authority or amendment applicability is inferred.
"""
from decimal import Decimal
from pathlib import Path
import re,json
from src.application.services.ruled_table_source_review import review_current_pdf_table,save_table_review
from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
from src.application.services.file_inspector_presentation import verified_inspector_archive,resolve_inspector_version
from src.infra.persistence.original_archive import current_mounted_source_matches
from src.infra.services.document_reader_process import execute_document_review
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.bid_addendum_review import _number,_norm

KIND="NATIVE_TENDER_SCHEDULE_RECONCILIATION"
SCENARIO={"scenario_id":"TENDER_SCHEDULE_RECONCILIATION","procedure":"U02","method":KIND,"description":"Compare engineer-selected original and revised estimated quantity tables with both issued proposal registers and explicit issuer addendum clauses. Preserve historical versus current descriptions, quantities and units; no payment, pricing or contract approval."}
BASIS="MODEL_SELECTED_APPROVED_TENDER_SCHEDULE_SCENARIO"
COMMAND=re.compile(r'\s*(?:prepare|produce|create)\s+(?:a\s+)?tender schedule reconciliation from\s+("[^"\r\n]+\.pdf"(?:\s*,\s*"[^"\r\n]+\.pdf"){2,8}\s+and\s+"[^"\r\n]+\.pdf")[.]?\s*',re.I)
ROW=re.compile(r"(\d{1,6})\s+(.+?)\s+(\d+(?:,\d{3})*(?:\.\d+)?)\s+([A-Z]{1,6})",re.I|re.S)

def intent(q):return isinstance(q,str) and bool(re.search(r'\btender schedule reconciliation\b',q,re.I))

def _source(db,vid):
    r=resolve_inspector_version(db,file_version_id=vid)
    if r['registry_project_id']!=db.project_id or r['file_ext'].lower()!='.pdf' or not current_mounted_source_matches(db.root_dir,r['source_path'],r['sha256']):raise ValueError('Selected source not current.')
    if not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(db.project_id,r['source_path'],r['sha256'])).fetchone():raise ValueError('Source not current in project database.')
    run=db.execute('SELECT status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1',(vid,)).fetchone()
    if not run or run[0] not in ('SUCCESS','PARTIAL'):raise ValueError('Selected source extraction incomplete.')
    return r

def _ref(r,page,quote,native,role):
    return {'field':role,'source_path':r['source_path'],'file_version_id':r['file_version_id'],'source_sha256':r['sha256'],'archive_relpath':r['archive_relpath'],'page_no':page,'location':f'PDF page {page}, {role}','quote':quote,'native_quote_region':native,'classification':'NATIVE_SOURCE_REVIEW_ONLY'}

def _pages(db,vid,pages):
    r=_source(db,vid);a=verified_inspector_archive(db,r)
    if not isinstance(pages,list) or not 1<=len(pages)<=6 or len(set(pages))!=len(pages) or any(type(x) is not int or x<1 for x in pages):raise ValueError('Select distinct exact native pages.')
    fresh,*_=execute_document_review(a,r['sha256'],{'kind':'pdf_native_text_set','page':pages[0],'pages':pages,'backend':'pdfium','mode':'bid'},timeout=65)
    result={}
    for v in fresh['pages']:
        p=v['page_no'];t=v['text'];raw=read_page(db,vid,p)
        if raw.get("reason")=="NO_EXACT_COMPLETE_MANIFEST":
            from src.application.services.pdfium_raw_text_review import recover_budgeted_native_page
            raw=recover_budgeted_native_page(db,vid,p)
        if raw['status']!='NATIVE_TEXT_CAPTURED' or raw['manifest'].get('unresolved_native_characters') or _norm(t)!=_norm(''.join(c.get('text') or '' for c in raw['characters'])):raise ValueError('Native character sequence not exactly saved for page '+str(p))
        result[p]=(r,t,raw)
    if set(result)!=set(pages):raise ValueError('Selected page sequence incomplete.')
    return result

def _quote(r,p,raw,q,role):
    loc=locate_native_quote(raw,q)
    if loc['status']!='EXACT_NATIVE_QUOTE':raise ValueError('Selected native statement not unique: '+role)
    if raw.get("source_recovery_receipt_id"):loc["source_recovery_receipt_id"]=raw["source_recovery_receipt_id"]
    return _ref(r,p,q,loc,role)

def _table(db,s,role):
    receipt=review_current_pdf_table(db,s);t=receipt['table'];r=_source(db,s['file_version_id'])
    if t['status']!='NATIVE_TABLE_REVIEW_ONLY' or receipt['source_native_binding']!='STORED_SOURCE_MATCHED':raise ValueError('Complete literal native table not available.')
    rows={}
    for item in t['native']['rows']:
        cells=item['cells'];v=[_norm(c.get('native_literal','')) for c in cells]
        if not v or not v[0].isdigit():continue
        if len(v)!=4 or any(c.get('native_reading_status')!='NATIVE_SOURCE_REVIEW_ONLY' or not c.get('source_char_indices') for c in cells) or not v[1] or not re.fullmatch('[A-Z]{1,6}',v[2]):raise ValueError('Incomplete selected item row.')
        k=str(int(v[0]));qty=_number(v[3]);
        if k in rows:raise ValueError('Duplicate drawing item.')
        ref=_ref(r,s['page'],' | '.join(v),{'status':'EXACT_NATIVE_TABLE_CELLS','source_native_manifest':t['native_text_manifest'],'cells':[{k:c[k] for k in ('bbox','native_literal','source_char_indices','native_source_segments') if k in c} for c in cells]},role)
        rows[k]={'item':k,'description':v[1],'unit':v[2],'quantity':qty,'quantity_literal':v[3],'source':ref}
    if not rows or list(rows)!=[str(i) for i in range(1,len(rows)+1)]:raise ValueError('Full consecutive selected item register required.')
    return rows,receipt

def _proposal(db,s,role):
    rows={};pages=_pages(db,s['file_version_id'],s['pages'])
    for i,p in enumerate(s['pages']):
        r,t,raw=pages[p]
        if i==0:
            if 'SCHEDULE OF PRICES' not in t or 'Quantity Unit Price Amount' not in t:raise ValueError('Exact proposal heading required.')
            t=t.split('Quantity Unit Price Amount',1)[1]
        elif not re.search(r'PROPOSAL\s+\d{5}-\d+',t):raise ValueError('Exact proposal continuation required.')
        t=re.split(r'\n(?:Total|Bidder Acknowledges Receipt)\b',t,maxsplit=1)[0]
        blocks=re.split(r'(?m)^\s*(?=\d{1,6}(?:\s|$))',t)
        for b in blocks:
            b=b.strip()
            if not b or not b[0].isdigit():continue
            m=ROW.fullmatch(b)
            if not m:raise ValueError('Selected proposal row is incomplete: '+b[:100])
            k,desc,qty,unit=m.groups();k=str(int(k));
            if k in rows:raise ValueError('Duplicate proposal item.')
            rows[k]={'item':k,'description':_norm(desc),'unit':unit,'quantity':_number(qty),'quantity_literal':qty,'source':_quote(r,p,raw,b,role)}
    if not rows or list(rows)!=[str(i) for i in range(1,len(rows)+1)]:raise ValueError('Incomplete consecutive proposal register.')
    return rows

def _descriptor(x):return _norm(x).casefold().replace('–','-').replace('—','-')
def snapshot(db,s):
    if set(s)!={'kind','original_table','revised_table','manual_proposal','issued_proposal','identity_pages','amendment_pages'} or s['kind']!=KIND:raise ValueError('Select two drawing table regions, complete proposal pages, exact project identity and amendments.')
    old,ot=_table(db,s['original_table'],'Original drawing item');new,nt=_table(db,s['revised_table'],'Revised drawing item')
    manual=_proposal(db,s['manual_proposal'],'Current manual proposal item');issued=_proposal(db,s['issued_proposal'],'Issuer replacement proposal item')
    if len({len(x) for x in (old,new,manual,issued)})!=1:raise ValueError('Selected source registers differ in completeness; no reconciliation inferred.')
    inputs=[];identity=[];amendments=[];project_ids=set()
    for x in s['identity_pages']:
        if set(x)!={'file_version_id','page'}:raise ValueError('Select an exact source identity page.')
        r,t,raw=_pages(db,x['file_version_id'],[x['page']])[x['page']]
        matches=list(re.finditer(r'(?im)(?:PROJECT\s+(?:NO\.?|NUMBER\s*:?|#)\s*[:]?\s*)(\d{2}-\d{2}-\d{2}-\d{2})',t))
        if len(matches)!=1:raise ValueError('Unique printed project identity unavailable.')
        m=matches[0];project_ids.add(m[1]);identity.append(_quote(r,x['page'],raw,m[0],'Project identity'))
    vset={s[k]['file_version_id'] for k in ('original_table','revised_table','manual_proposal','issued_proposal')}
    if not vset<={r['file_version_id'] for r in identity} or len(project_ids)!=1:raise ValueError('Exact project identity is not established across selected sources.')
    for a in s['amendment_pages']:
        if set(a)!={'file_version_id','pages'}:raise ValueError('Select whole issuer amendment pages.')
        pp=_pages(db,a['file_version_id'],a['pages'])
        for p,(r,t,raw) in pp.items():
            # Retain whole native page; item-specific amendment interpretations
            # are never silently treated as new quantities.
            amendments.append(_quote(r,p,raw,t,'Issuer amendment page'))
    # Record all current project PDF identities; an added or superseding
    # issue invalidates a saved selected-source review before re-export.
    from src.application.services.task_interpretation import _sources
    inventory=[{k:v[k] for k in ('file_version_id','sha256','name')} for v in _sources(db,db.project_id,{'pdf'})]
    inventory.sort(key=lambda v:(v['name'].casefold(),v['file_version_id']))
    inputs+=identity+amendments
    # Explicit authored amendment language is linked; never interpret a
    # numerical number in a note as the new scheduled or payable quantity.
    scope_links=[];date_holds=[]
    for a in amendments:
        text=a['quote'];pg=a['page_no'];r=_source(db,a['file_version_id']);raw=read_page(db,a['file_version_id'],pg)
        for m in re.finditer(r'(?im)^\s*[a-z]\.\s*Bid item (\d+) updated to ([^\n]+(?:\n(?![a-z]\. |PLANS)[^\n]+)?)',text):
            scope_links.append({'items':[m[1]],'kind':'EXPLICIT_DESCRIPTION_UPDATE','statement':_quote(r,pg,raw,m[0].strip(),'Issuer item description update')})
        # Exact note blocks, including multiple numbered item rows, retain
        # every authored qualifier through the following issue/section boundary.
        for m in re.finditer(r'(?m)^•\s*(?:Note added for |(?=\d+ .*notes have been updated))(.+?)(?=\n(?:•|[A-Z]\. C\.\d+)|\Z)',text,re.S):
            block=m[0].strip();idmatch=re.match(r'•\s*(?:Note added for )?(\d+)',block)
            if not idmatch:continue
            ids=[idmatch[1]]
            for line in block.splitlines()[1:]:
                nxt=re.match(r'\s*(\d+)\s+[A-Za-z]',line)
                if nxt:ids.append(nxt[1])
                elif re.match(r'\s*(?:[A-Z]\.|o [A-Z]\.|follows:)',line):break
            scope_links.append({'items':ids,'kind':'ISSUER_NOTE_UPDATE','statement':_quote(r,pg,raw,block,'Issuer item scope note')})
        header=re.search(r'ADDENDUM No\. (\d+).*?\n([A-Z][a-z]+ \d{1,2}, \d{4})',text,re.S)
        if header:
            from datetime import datetime
            for ack in re.finditer(r'Addendum (\d+) (\d{1,2}/\d{1,2}/\d{2,4})',text):
                if ack[1]!=header[1]:continue
                try:hd=datetime.strptime(header[2],'%B %d, %Y').date();ad=datetime.strptime(ack[2],'%m/%d/%Y' if len(ack[2].split('/')[-1])==4 else '%m/%d/%y').date()
                except ValueError:continue
                if hd!=ad:date_holds.append({'issue':header[1],'header_date':str(hd),'acknowledgment_date':str(ad),'header_source':_quote(r,pg,raw,header[0].strip(),'Issuer issue header'),'acknowledgment_source':_quote(r,pg,raw,ack[0],'Issuer acknowledgment wording')})
    inputs.extend(v['statement'] for v in scope_links)
    for d in date_holds:inputs.extend([d['header_source'],d['acknowledgment_source']])
    rows=[];holds=[]
    for k in old:
        v=[x[k] for x in (old,new,manual,issued)]; inputs.extend(x['source'] for x in v)
        qty_units={(x['quantity'],x['unit']) for x in v};desc=[_descriptor(x['description']) for x in v]
        current_equal=len(set(desc[1:]))==1;changed=desc[0]!=desc[1]
        status='SOURCE_MATCH' if len(qty_units)==1 and current_equal else 'SOURCE_DISAGREEMENT_HOLD'
        if status!='SOURCE_MATCH':holds.append('Item '+k+': source quantity/unit or current description disagreement; no authority chosen.')
        if changed:holds.append('Item '+k+': historical and revised description differ; verify explicit issuer change and scope.')
        rows.append({'item':k,'original_drawing':v[0],'revised_drawing':v[1],'manual_proposal':v[2],'issued_proposal':v[3],'quantity_unit_match':len(qty_units)==1,'current_description_match':current_equal,'historical_description_changed':changed,'status':status,'issuer_scope_links':[v for v in scope_links if k in v['items']],'payable_quantity':None,'approved':False})
    for d in date_holds:holds.append('Issue '+d['issue']+': printed header and acknowledgment dates disagree; confirm issuer chronology.')
    holds.extend(['Issued amendment pages are source observations. Engineer must review all clause applicability, issue dates and work scope; no inferred replacement beyond selected documents.','These are estimated schedule quantities only. No actual installed quantity, price or payment certified.'])
    return inputs,{'summary':f'{len(rows)} selected tender item groups compared; source observations only.','comparison_scope':KIND,'selection':s,'project_source_inventory':inventory,'project_identity':next(iter(project_ids)),'rows':rows,'amendments':amendments,'issuer_scope_links':scope_links,'issuer_date_holds':date_holds,'holds':holds,'approval_allowed':False,'can_govern_truth':False},(ot,nt)

def select(db,project,q,llm,s):
    if not intent(q):return None
    from src.application.services.task_interpretation import _clarify,_mapped,_sources,SCENARIO_SYSTEM
    def hold(reason):return _clarify(q,reason,reason)
    m=COMMAND.fullmatch(q)
    if not m or not isinstance(s,dict) or s.get('kind')!=KIND:return hold('Select exact original/revised table regions and issuer proposal/amendment pages. No price or approval request.')
    try:
        names=re.findall(r'"([^"]+)"',m[1]);sources=_sources(db,project,{'pdf'});selected=[]
        for n in names:
            hits=[x for x in sources if x['name'].casefold()==n.casefold()]
            if len(hits)!=1:raise ValueError('Named source is missing or ambiguous.')
            selected.append(hits[0])
        vids={x['file_version_id'] for x in selected}
        if len(vids)!=len(names) or vids!={x['file_version_id'] for x in s['identity_pages']} or vids!={s[k]['file_version_id'] for k in ('original_table','revised_table','manual_proposal','issued_proposal')}|{x['file_version_id'] for x in s['amendment_pages']}:raise ValueError('Exact source group does not match selected evidence.')
        for vid in vids:_source(db,vid)
    except (KeyError,TypeError,ValueError,OSError,RuntimeError) as e:return hold(str(e))
    if llm is None or not hasattr(llm,'chat_json'):return hold('Local model unavailable for approved scenario selection.')
    schema={'type':'object','properties':{'scenario':{'type':'string','enum':['TENDER_SCHEDULE_RECONCILIATION','CLARIFY']},'source':{'type':'string','enum':['S1','NONE']}},'required':['scenario','source'],'additionalProperties':False}
    try:a=llm.chat_json(system=SCENARIO_SYSTEM,user=json.dumps({'request':q,'scenario_choices':{SCENARIO['scenario_id']:SCENARIO['description']},'source_choices':{'S1':names},'authority':'REVIEW_ONLY'}),schema=schema,enforce_transport_schema=True,task_type='universal',temperature=0,max_tokens=80)
    except Exception:a=None
    if a!={'scenario':SCENARIO['scenario_id'],'source':'S1'}:return hold('Approved tender scenario or exact source group not selected.')
    receipt=_mapped(q,q,'U02',s);receipt.update(basis=BASIS,scenario_id=SCENARIO['scenario_id'],approved_scenario=SCENARIO.copy(),model_selection=a);return receipt

def run(db,g,project,q,s):
    from src.application.services.task_interpretation import current_interpretation
    task=EngineeringRequest(db,project,q,global_db=g,journey='U02',intent=KIND,deliverable='Tender schedule reconciliation review',allowed_tools=('calculator.local',),max_calls=100)
    ctx=get_engineering_context(db,project);inputs=[];result=None;tools=[]
    def finish(state,reason):
        payload={'run_id':task.run_id,'project_id':project,'engineering_context':ctx,'state':state,'reason':reason,'inputs':inputs,'references':[],'tool_results':tools,'result':result if state=='PROPOSED' else None,'can_govern_truth':False}
        task.finish(state,payload,classification='OBSERVED_BID_DIFFERENCE_REVIEW_ONLY' if state=='PROPOSED' else 'UNRESOLVED',holds=result['holds'] if state=='PROPOSED' else [reason])
        response={'answer':reason,'mode':'answered' if state=='PROPOSED' else 'refused','supporting_only':True,'citations':[{k:r[k] for k in ('source_path','file_version_id','location')} for r in inputs],'engineering_work_run':payload}
        if state=='PROPOSED':
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response['artifact_receipt']=export_engineering_dossier(db,g,project,task.run_id,project_output='Working')
            except (ValueError,OSError,TypeError,KeyError) as e:response['answer']+=' Draft export held: '+str(e)
        return response
    try:
        if (current_interpretation() or {}).get('basis')!=BASIS:raise ValueError('Approved model-selected scenario required.')
        if not validate_current_context(ctx) or ctx['stage']!='TENDER':raise ValueError('Tender context required.')
        task.advance('CONTEXT_RESOLVED',context=ctx);task.advance('METHOD_SELECTED',method={'procedure':'U02','algorithm':KIND})
        inputs,result,table_receipts=snapshot(db,s)
        task.advance('EVIDENCE_BOUND',evidence_plan=inputs,method_authority='REVIEW_ONLY',authority_holds=result['holds']);task.advance('EXECUTING')
        for row in result['rows']:
            a,b=row['original_drawing'],row['revised_drawing']
            if a['unit']==b['unit']:
                calc=task.execute('calculator.local',{'operation':'subtract','inputs':[b['quantity'],a['quantity']]});tools.append(calc)
                if Decimal(calc['tool_response']['result']['computed_result'])!=Decimal(b['quantity'])-Decimal(a['quantity']):raise ValueError('Independent arithmetic disagreement.')
        if snapshot(db,s)!=(inputs,result,table_receipts) or get_engineering_context(db,project)!=ctx:raise ValueError('Current source changed during review.')
        result['table_fact_ids']=[save_table_review(db,r) for r in table_receipts]
        from src.domain.facts.repository import FactRepository
        fs=_source_facts(db,result);FactRepository(db).save_facts(fs);result['source_fact_ids']=[f.fact_id for f in fs]
        task.advance('CHECKED',checks=[{'check':'Current exact source and complete item keys','status':'PASS'},{'check':'Same-unit arithmetic','status':'PASS'},{'check':'Issuer scope and authority','status':'REVIEW_ONLY'}]);return finish('PROPOSED',result['summary'])
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,ImportError) as e:return finish('HOLD',str(e))

def validate_saved(db,project,work):
    from src.application.services.ruled_table_source_review import _table_fact
    from src.application.services.fact_source_review import fact_source_review
    r=work['result'];s=r['selection'];inputs,expected,tables=snapshot(db,s)
    ids=[_table_fact(db,x).fact_id for x in tables];expected['table_fact_ids']=ids
    fs=_source_facts(db,expected);expected['source_fact_ids']=[f.fact_id for f in fs]
    if not _validate_facts(db,fs):raise ValueError('Candidate tender item observation changed.')
    receipt=work['request_envelope'].get('task_interpretation') or {}
    if receipt.get('basis')!=BASIS or receipt.get('approved_scenario')!=SCENARIO or receipt.get('model_selection')!={'scenario':SCENARIO['scenario_id'],'source':'S1'} or receipt.get('selection')!=s:raise ValueError('Saved approved scenario changed.')
    if inputs!=work['inputs'] or expected!=r or any(fact_source_review(db,f)['status']!='REVIEW_ONLY' for f in ids):raise ValueError('Current source or saved candidate changed.')


FACT_TYPE="project.observation.tender_schedule_item"
FACT_METHOD="native_tender_schedule_item.v1"
def _source_facts(db,r):
    import hashlib
    from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
    from src.engine.extractors.pdfium_vector_evidence import canonical
    out=[]
    for row in r['rows']:
        for role in ('original_drawing','revised_drawing','manual_proposal','issued_proposal'):
            item=row[role];src=item['source'];vid=src['file_version_id'];value={k:item[k] for k in ('description','quantity','quantity_literal','unit')}
            loc={'source_file':src['source_path'],'source_type':'.pdf','page_or_slide':src['page_no'],'location_label':src['location'],'snippet':src['quote'],'source_sha256':src['source_sha256'],'native_quote_region':src['native_quote_region']}
            scope={'role':role,'historical':role=='original_drawing','authority':'SOURCE_OBSERVATION_REVIEW_ONLY'};asof={'file_version_id':vid,'selection':r['selection']}
            subject=f"Tender {r['project_identity']} item {row['item']}"
            fid='fact_tender_schedule_'+hashlib.sha256(canonical([db.project_id,subject,scope,asof,value,loc]).encode()).hexdigest()
            out.append(Fact(fid,db.project_id,FACT_TYPE,'bid_item',subject,asof,scope,ValueType.JSON,value,None,FactStatus.CANDIDATE,1.0,FACT_METHOD,[FactInput(vid,loc,'deterministic')],db._ts(),db._ts()))
    return out

def _validate_facts(db,facts):
    for f in facts:
        r=db.execute('SELECT fact_type,subject_id,status,method_id,value_json,scope_json,as_of_json FROM facts WHERE fact_id=? AND project_id=?',(f.fact_id,db.project_id)).fetchone()
        if not r or tuple(r[:4])!=(FACT_TYPE,f.subject_id,'CANDIDATE',FACT_METHOD) or [json.loads(x) for x in r[4:]]!=[f.value,f.scope,f.as_of]:return False
        ins=db.execute('SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?',(f.fact_id,)).fetchall()
        i=f.inputs[0]
        if len(ins)!=1 or (ins[0][0],json.loads(ins[0][1]),ins[0][2])!=(i.file_version_id,i.location,i.input_kind):return False
    return True

def review_fact(db,fact,result):
    try:
        s=json.loads(fact['as_of_json'])['selection'];_,r,_=snapshot(db,s);fs=_source_facts(db,r);hit=[f for f in fs if f.fact_id==fact['fact_id']]
        if len(hit)!=1 or not _validate_facts(db,hit):raise ValueError('Candidate source differs from current originals.')
        return {**result,'status':'REVIEW_ONLY','reason':'Current exact tender source observation; no contract, payment or approval authority.'}
    except (ValueError,KeyError,TypeError,RuntimeError,OSError) as e:return {**result,'status':'HOLD','reason':str(e)}
