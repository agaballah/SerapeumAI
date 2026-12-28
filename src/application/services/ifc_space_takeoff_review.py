"""Complete bounded IFC space profile takeoff and separate authored COBie observations."""
import json,sys
from pathlib import Path
from collections import defaultdict
from decimal import Decimal,localcontext
from src.application.services.source_recovery import _source,_append,_rows,digest
from src.engine.extractors.ifc_space_profile_source import validate
from src.engine.quantity.ifc_space_profile_area import area_register
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.engineering_boq_workflow import _workbook_review
from src.application.services.workbook_cell_evidence import bind_selected_cells
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository
METHOD='IFC_COMPLETE_SPACE_PROFILE_TAKEOFF_V1'
FACT_TYPE='project.observation.space_area_source'
HOLDS=['Measured authored IFC swept profile footprints are geometric draft only, not GSA definition, COBie Gross/Net equivalence, finish area, contractual measurement or payable quantity.',
       'Authored GSA and COBie area values remain separate observations; IFC and workbook authored area units retained separately; numerical differences are diagnostic only, no asserted area definition equivalence, discrepancy approval or automatic association by similar names.',
       'Engineer must confirm applicable measurement code, room scope, physical/as-built model and any commercial treatment. Unsupported/ambiguous geometries or GUID matches remain held.']
FIELDS=('Name','FloorName','ExtObject','ExtIdentifier','GrossArea','NetArea')
def eligibility(db,iv,wv):
    i,ia,_=_source(db,iv);w,wa,_=_source(db,wv)
    if i['file_ext']!='.ifc' or w['file_ext']!='.xlsx':raise ValueError('Select one current IFC and one exact COBie workbook.')
    rows=[list(r) for r in db.execute("SELECT element_id,name FROM ifc_elements WHERE file_version_id=? AND entity_type='IfcSpace' ORDER BY element_id",(iv,))]
    wr=[r[0] for r in db.execute("SELECT row_index FROM register_rows WHERE file_version_id=? AND sheet_name='Space' ORDER BY row_index",(wv,))]
    if not 1<=len(rows)<=1500 or not 2<=len(wr)<=1501 or wr[0]!=1:raise ValueError('Current bounded authentic space populations required.')
    return i,w,ia,wa,rows,wr

def _bound_plan(ident,entry):
    entry={**entry,'input_sha256':digest([ident,entry])}
    return {'source':ident,'assessment_sha256':digest([ident,[entry]])},entry

def _read_or_append(db,ident,entry,status,read,new,*,require_existing=False):
    plan,e=_bound_plan(ident,entry)
    current=[r for r in _rows(db,ident) if r['status']==status and r['input_sha256']==e['input_sha256']]
    if current:
        if len(current)!=1:raise ValueError('Ambiguous current source register.')
        r=current[0];body=r['payload']['body']
        if body['entry']!=e or digest(body['raw'])!=body['raw_sha256']:raise ValueError('Raw source register differs.')
        read(body['raw'])
        return body['raw'],r['receipt_id']
    if require_existing:raise ValueError("Required current immutable source receipt missing; regenerate review explicitly.")
    raw=new();read(raw)
    rid=_append(db,plan,'DISPOSITION',status,0,{'entry':e,'raw':raw,'raw_sha256':digest(raw),'authority':'LITERAL_SOURCE_ONLY'},e['input_sha256'])
    return raw,rid

def bound_sources(db,iv,wv,*,require_existing=False):
    i,w,ia,wa,rows,wr=eligibility(db,iv,wv)
    if getattr(sys,'frozen',False):raise ValueError('Installed IFC space profile source review runtime not qualified.')
    def check_ifc(raw):
        validate(raw)
        if raw['source_sha256']!=i['source_sha256'] or sorted([[x['guid'],x['name']] for x in raw['spaces']])!=rows:
            raise ValueError('Native IFC space identities differ from current primary records.')
    def get_ifc():
        from src.infra.services.document_reader_process import execute_document_review
        x,_,_=execute_document_review(ia,i['source_sha256'],{'kind':'ifc_space_profile_inventory'},suffix='.ifc',timeout=90)
        return x
    ir,irid=_read_or_append(db,i,{'state':'EXPLICIT_WHOLE_SPACE_PROFILE_SOURCE_REVIEW','primary_identity_sha256':digest(rows),'count':len(rows)},'IFC_SPACE_PROFILE_RAW_REGISTER',check_ifc,get_ifc,require_existing=require_existing)
    def retrieve_wb():
        native=_workbook_review(wa,'workbook_rows','Space',FIELDS)
        h=native['headers'];keys=[str(x or '').strip().casefold() for x in h]
        from openpyxl.utils import get_column_letter
        if any(keys.count(f.casefold())!=1 for f in FIELDS):raise ValueError('Missing exact COBie Space required headers.')
        cols={f:get_column_letter(keys.index(f.casefold())+1) for f in FIELDS}
        if [1,*[x[0] for x in native['rows']]]!=wr:raise ValueError('COBie physical row population differs.')
        addrs=[c+str(r) for r in wr for c in cols.values()]
        cells={};part=None
        for n in range(0,len(addrs),450):
            rr=bind_selected_cells(db,db.project_id,Path(w['source_path']).name,'Space',addrs[n:n+450])
            if part is not None and part!=rr['part']:raise ValueError('COBie sheet source part changed.')
            part=rr['part'];cells.update(rr['cells'])
        result=[]
        for n in wr[1:]:
            a={k:cells[c+str(n)] for k,c in cols.items()}
            result.append({'row':n,'values':{k:v['value'] for k,v in a.items()},'cells':{k:{'cell':cols[k]+str(n),'register_row_id':v['register_row_id'],'formula':v['formula'],'native_decimal':v.get('native_decimal')} for k,v in a.items()}})
        return {'source_sha256':w['source_sha256'],'sheet':'Space','part':part,'headers':{k:cells[c+'1']['value'] for k,c in cols.items()},'rows':result}
    def check_wb(raw):
        if raw['source_sha256']!=w['source_sha256'] or raw['sheet']!='Space' or [r['row'] for r in raw['rows']]!=wr[1:] or raw['headers']!={k:k for k in FIELDS}:raise ValueError('COBie source receipt scope differs.')
        persisted={r[0]:(r[1],json.loads(r[2])) for r in db.execute("SELECT row_index,row_id,raw_data_json FROM register_rows WHERE file_version_id=? AND sheet_name='Space'",(wv,))}
        from openpyxl.utils.cell import coordinate_to_tuple
        for r in raw['rows']:
            rid,stored=persisted[r['row']]
            for f,c in r['cells'].items():
                rr,cc=coordinate_to_tuple(c['cell'])
                if rr!=r['row'] or rid!=c['register_row_id'] or c['formula'] is not None or stored.get(f'col_{cc}')!=r['values'][f]:raise ValueError('COBie current literal source coordinate/cell differs.')
    wb,wbrid=_read_or_append(db,w,{'state':'EXPLICIT_COBIE_SPACE_AREA_SOURCE_REVIEW','primary_rows_sha256':digest(wr),'fields':list(FIELDS)},'COBIE_SPACE_AREA_RAW_REGISTER',check_wb,retrieve_wb,require_existing=require_existing)
    def retrieve_facility():
        native=_workbook_review(wa,'workbook_rows','Facility',('AreaUnits','AreaMeasurement'))
        headers=native["headers"];norm=[str(x or "").strip().casefold() for x in headers]
        from openpyxl.utils import get_column_letter
        if any(norm.count(k.casefold())!=1 for k in ("AreaUnits","AreaMeasurement")) or len(native["rows"])!=1:raise ValueError("Unique authored Facility area basis row required.")
        row=native["rows"][0][0];columns={k:get_column_letter(norm.index(k.casefold())+1) for k in ("AreaUnits","AreaMeasurement")}
        cells=bind_selected_cells(db,db.project_id,Path(w["source_path"]).name,"Facility",[v+str(n) for v in columns.values() for n in (1,row)])
        return {"source_sha256":w["source_sha256"],"sheet":"Facility","row":row,"part":cells["part"],"cells":cells["cells"],"columns":columns}
    def check_facility(data):
        from openpyxl.utils.cell import coordinate_to_tuple
        if data["source_sha256"]!=w["source_sha256"] or data["sheet"]!="Facility":raise ValueError("Facility source identity differs.")
        rec={r[0]:(r[1],json.loads(r[2])) for r in db.execute("SELECT row_index,row_id,raw_data_json FROM register_rows WHERE file_version_id=? AND sheet_name='Facility'",(wv,))}
        if sorted(rec)!=[1,data["row"]]:raise ValueError("Facility source population differs.")
        for addr,c in data["cells"].items():
            a,b=coordinate_to_tuple(addr)
            if c["register_row_id"]!=rec[a][0] or c["formula"] is not None or c["value"]!=rec[a][1].get(f"col_{b}"):raise ValueError("Facility current literal source differs.")
        for k,col in data["columns"].items():
            if str(data["cells"][col+"1"]["value"]).casefold()!=k.casefold():raise ValueError("Facility header differs.")
    f,frid=_read_or_append(db,w,{"state":"EXPLICIT_COBIE_FACILITY_AREA_BASIS","fields":["AreaUnits","AreaMeasurement"]},"COBIE_FACILITY_AREA_RAW_REGISTER",check_facility,retrieve_facility,require_existing=require_existing)
    current=eligibility(db,iv,wv)
    if (current[0],current[1],current[4],current[5])!=(i,w,rows,wr):raise ValueError('Current source changed during review.')
    inputs=[{'source_path':x['source_path'],'source_sha256':x['source_sha256'],'file_version_id':x['file_version_id'],'location':loc+rid,'authority':'SOURCE_REVIEW_ONLY'} for x,rid,loc in ((i,irid,'Exact IFC STEP geometry/quantity receipt '),(w,wbrid,'COBie Space source cells receipt '))]
    return ir,wb,irid,wbrid,f,frid,inputs

def derive(raw,wb,irid,wbrid,f,frid):
    basis={k:{"literal":f["cells"][v+str(f["row"])]["value"],"cell":v+str(f["row"])} for k,v in f["columns"].items()}
    documentary_unit="m2" if str(basis["AreaUnits"]["literal"]).strip().casefold() in ("squaremeters","square metres","square meters","m2","m²") else None
    def delta(a,b):
        if a is None or b is None or type(b) not in (int,float):return None
        return str(Decimal(a)-Decimal(str(b)))
    values=area_register(raw);match=defaultdict(list)
    for r in wb['rows']:match[r['values']['ExtIdentifier']].append(r)
    rows=[];ids={x['guid'] for x in values}
    for x in values:
        a=match[x['guid']]
        good=len(a)==1 and a[0]['values']['ExtObject'].casefold()=='ifcspace'
        c=a[0] if good else None
        g=x["gsa_source_quantities"]
        geometry=x["profile_area_m2"]
        rows.append({**x,'cobie_state':'EXACT_GUID_SOURCE_MATCH' if good else 'HOLD_NO_UNIQUE_COBIE_GUID','cobie_rows':a,
                     'cobie_gross_literal':c['values']['GrossArea'] if c else None,'cobie_net_literal':c['values']['NetArea'] if c else None,
                     'cobie_room':c['values']['Name'] if c else None,'cobie_floor':c['values']['FloorName'] if c else None,'cobie_source_row':c['row'] if c else None,
                     'cobie_unit':documentary_unit,'geometric_minus_gsa_m2':delta(geometry,g[0]['literal']) if len(g)==1 and g[0]['unit']=='m2' else None,
                     'geometric_minus_cobie_gross_m2':delta(geometry,c['values']['GrossArea']) if c and documentary_unit else None,
                     'geometric_minus_cobie_net_m2':delta(geometry,c['values']['NetArea']) if c and documentary_unit else None,
                     'area_basis_comparison':'DIAGNOSTIC_ONLY_NO_VERIFIED_EQUIVALENT_AREA_DEFINITION'})
    measured=[Decimal(r['profile_area_m2']) for r in rows if r['profile_area_m2'] is not None]
    with localcontext() as ctx:
        ctx.prec=60;subtotal=sum(measured,Decimal(0))
    return {'comparison_scope':METHOD,'summary':f'{len(rows)} authored IFC space profiles; {len(measured)} deterministically measured, {sum(r["cobie_state"]=="EXACT_GUID_SOURCE_MATCH" for r in rows)} exact COBie GUID source joins. Geometric subtotal {subtotal.quantize(Decimal("0.001"))} m². Not net, finish, GSA or payable area.',
          'source_register_receipts':[irid,wbrid,frid],'cobie_facility_area_basis':basis,'row_register':rows,'unmatched_cobie_rows':[r for r in wb['rows'] if r['values']['ExtIdentifier'] not in ids],
          'measured_count':len(measured),'complete_class_profile_total_m2':str(subtotal) if len(measured)==len(rows) else None,'measured_subtotal_m2':str(subtotal),
          'holds':HOLDS,'can_govern_truth':False,'approval_allowed':False}

def facts(db,pid,result,inputs):
    for r in result['row_register']:
        for index,literal,location in ((0,r['gsa_source_quantities'],{'step':r['space_step'],'guid':r['guid'],'source_type':'ifc'}),(1,r['cobie_rows'],{'guid':r['guid'],'source_type':'xlsx','sheet':'Space'})):
            if not literal:continue
            src=inputs[index];vid=src['file_version_id'];rid=result['source_register_receipts'][index]
            loc={**location,'source_file':src['source_path'],'source_register_receipt':rid,'location_label':src['location']}
            yield Fact('fact_space_literal_'+digest([pid,vid,r['guid'],rid]),pid,FACT_TYPE,'ifc_space_guid',r['guid'],{'file_version_id':vid},{'authority':'LITERAL_SOURCE_CANDIDATE'},ValueType.JSON,literal,None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(vid,loc,'deterministic')],db._ts(),db._ts())


    # Unjoined COBie source rows are separate observations, not fake IFC GUIDs.
    src=inputs[1];vid=src["file_version_id"];rid=result["source_register_receipts"][1]
    for row in result["unmatched_cobie_rows"]:
        loc={"source_file":src["source_path"],"source_type":"xlsx","sheet":"Space","row":row["row"],"source_register_receipt":rid,"location_label":"COBie Space row "+str(row["row"])+"; unmatched source identity"}
        yield Fact("fact_space_unmatched_"+digest([pid,vid,row["row"],rid]),pid,FACT_TYPE,"cobie_space_source_row",str(row["row"]),{"file_version_id":vid},{"authority":"LITERAL_SOURCE_CANDIDATE"},ValueType.JSON,row,None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(vid,loc,"deterministic")],db._ts(),db._ts())
    rid=result["source_register_receipts"][2]
    loc={"source_file":src["source_path"],"source_type":"xlsx","sheet":"Facility","source_register_receipt":rid,"location_label":"COBie Facility exact AreaUnits and AreaMeasurement"}
    yield Fact("fact_space_facility_"+digest([pid,vid,rid]),pid,FACT_TYPE,"cobie_facility_area_basis","Facility",{"file_version_id":vid},{"authority":"LITERAL_SOURCE_CANDIDATE"},ValueType.JSON,result["cobie_facility_area_basis"],None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(vid,loc,"deterministic")],db._ts(),db._ts())

def review_fact(db,fact,result):
    try:
        rows=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if fact["status"]!="CANDIDATE" or len(rows)!=1 or rows[0][2]!="deterministic":raise ValueError("Current review-only candidate required.")
        vid,locraw,_=rows[0];loc=json.loads(locraw)
        ident,_,_=_source(db,vid)
        rr=next(r for r in _rows(db,ident) if r["receipt_id"]==loc["source_register_receipt"])
        body=rr["payload"]["body"];raw=body["raw"]
        if digest(raw)!=body["raw_sha256"]:raise ValueError("Current literal source receipt differs.")
        if rr["status"]=="IFC_SPACE_PROFILE_RAW_REGISTER":
            validate(raw);item=next(r for r in area_register(raw) if r["guid"]==fact["subject_id"]);expected=item["gsa_source_quantities"]
        elif rr["status"]=="COBIE_SPACE_AREA_RAW_REGISTER":
            if fact["subject_kind"]=="cobie_space_source_row":expected=next(r for r in raw["rows"] if str(r["row"])==fact["subject_id"])
            else:expected=[r for r in raw["rows"] if r["values"]["ExtIdentifier"]==fact["subject_id"]]
        elif rr["status"]=="COBIE_FACILITY_AREA_RAW_REGISTER":
            expected={k:{"literal":raw["cells"][v+str(raw["row"])]["value"],"cell":v+str(raw["row"])} for k,v in raw["columns"].items()}
        else:raise ValueError("Wrong raw source receipt role.")
        if expected!=json.loads(fact["value_json"]) or fact["method_id"]!=METHOD or loc["source_file"]!=ident["source_path"]:raise ValueError("Current literal candidate differs.")
        # Do not promote a physical-area calculation, semantic equivalent or approval.
        result.update(status="REVIEW_ONLY",reason="EXACT_SEPARATE_LITERAL_SPACE_AREA_SOURCE",unique_matching_hashes=1,matches=[{"relation":"AUTHORED_AREA_SOURCE_ONLY","source_path":ident["source_path"],"file_version_id":vid,"page_no":None,"location_label":loc["location_label"],"literal":json.dumps(expected,ensure_ascii=False)}])
    except (ValueError,OSError,TypeError,KeyError,RuntimeError,ArithmeticError,StopIteration):result["reason"]="SPACE_AREA_SOURCE_OR_CANDIDATE_CHANGED"
    return result

def verify_facts(db,pid,result,inputs):
    for f in facts(db,pid,result,inputs):
        r=db.execute('SELECT f.status,f.value_json,f.subject_id,f.method_id,i.file_version_id,i.location_json,i.input_kind FROM facts f JOIN fact_inputs i ON f.fact_id=i.fact_id WHERE f.fact_id=? AND f.project_id=?',(f.fact_id,pid)).fetchone()
        if not r or tuple(r[:1])!=('CANDIDATE',) or json.loads(r[1])!=f.value or r[2]!=f.subject_id or r[3]!=METHOD or r[4]!=f.inputs[0].file_version_id or json.loads(r[5])!=f.inputs[0].location or r[6]!='deterministic':raise ValueError('Separate literal candidate source evidence changed.')

def validate_saved(db,pid,work):
    i,w=work['inputs'];raw,wb,irid,wbrid,f,frid,inputs=bound_sources(db,i['file_version_id'],w['file_version_id'],require_existing=True)
    new=derive(raw,wb,irid,wbrid,f,frid)
    if new!=work['result'] or inputs!=work['inputs']:raise ValueError('Current profile/source register or revision differs.')
    verify_facts(db,pid,new,inputs)

def run(db,g,pid,q,iv,wv):
    ctx=get_engineering_context(db,pid);task=EngineeringRequest(db,pid,q,global_db=g,journey='U03',intent=METHOD,deliverable='Complete selected IFC swept profile area takeoff and COBie source review',allowed_tools=(),max_calls=0)
    result=None;inputs=[]
    def finish(state,reason):
        work={'run_id':task.run_id,'project_id':pid,'engineering_context':ctx,'state':state,'reason':reason,'inputs':inputs,'references':[],'tool_results':[],'result':result,'can_govern_truth':False}
        task.finish(state,work,classification='IFC_SPACE_PROFILE_DRAFT_ONLY' if result else 'UNRESOLVED',holds=HOLDS if result else [reason])
        response={'answer':reason+('\n'+result['summary'] if result else ''),'mode':'answered' if result else 'refused','supporting_only':True,'engineering_work_run':work,'citations':[{k:i[k] for k in ('source_path','file_version_id','location')} for i in inputs]}
        if result:
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response['artifact_receipt']=export_engineering_dossier(db,g,pid,task.run_id,project_output='Working')
            except (ValueError,OSError,TypeError,KeyError) as e:response['answer']+='\nDraft export held: '+str(e)
        return response
    if not validate_current_context(ctx):return finish('HOLD','Current engineering context required.')
    task.advance('CONTEXT_RESOLVED',context=ctx);task.advance('METHOD_SELECTED',method={'procedure':'U03','skill_id':METHOD})
    try:
        raw,wb,irid,wbrid,f,frid,inputs=bound_sources(db,iv,wv)
        task.advance('EVIDENCE_BOUND',evidence_plan=inputs,method_authority='REVIEW_ONLY')
        task.advance('EXECUTING')
        result=derive(raw,wb,irid,wbrid,f,frid)
        FactRepository(db).save_facts(list(facts(db,pid,result,inputs)))
        validate_saved(db,pid,{'result':result,'inputs':inputs})
        task.advance('CHECKED',checks=[{'check':'whole current native profile and worksheet source receipts','status':'PASS'},{'check':'closed profile analytic arithmetic and independent polygon check with explicit holds','status':'PASS'}])
    except (ValueError,OSError,TypeError,KeyError,RuntimeError,ArithmeticError) as e:
        result=None;return finish('HOLD',str(e))
    return finish('PROPOSED','Draft measured profile area and source register prepared. Engineer review required.')
