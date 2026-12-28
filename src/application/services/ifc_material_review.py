"""Source-linked whole authored material assignment register, never effective material/QTO."""
import sys,json
from collections import defaultdict,Counter
from src.application.services.source_recovery import _source,_append,_rows,digest,fact_stage
from src.engine.extractors.ifc_material_assignment_source import validate,CATEGORIES,fields,QUALIFIED_MATERIAL_CLASSES
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository
METHOD='IFC_MATERIAL_ASSIGNMENT_SOURCE_REGISTER_V1';FACT_TYPE='project.observation.ifc_material_assignment_source'
PACKET='IFC_MATERIAL_RAW_PACKET';COMPLETE='IFC_MATERIAL_SOURCE_REGISTER_COMPLETE'
HOLDS=['No effective, selected or inherited material is inferred from occurrence/type links.','No direct authored association is exact source absence, not a construction or material absence claim. Multiple direct source associations require review, not automatic precedence.','Layer thickness/offset, component material names and fractions are authored literal fields in explicit original units; no quantities, physical composition, thermal/fire properties, procurement/installation or engineering approval.','Profile-set usage is not independently qualified in the current source witnesses; referenced geometry/material representation and unsupported classes are review-only.']

def eligibility(db,vid):
    ident,archive,meta=_source(db,vid)
    if ident['file_ext']!='.ifc':raise ValueError('Select exact current original IFC source.')
    if fact_stage(db,vid).get('status')!='SOURCE_RECOVERY_DISPOSITION_RECORDED':raise ValueError('Current source recovery disposition required before material review.')
    rows=[tuple(r) for r in db.execute('SELECT element_id,entity_type,name,raw_properties_json FROM ifc_elements WHERE file_version_id=? ORDER BY element_id',(vid,))]
    if not rows:raise ValueError('Current IFC native product projection unavailable.')
    entry={'state':'EXPLICIT_AUTHORED_MATERIAL_ASSIGNMENT_SOURCE_REVIEW','page':0,'primary_product_identity_sha256':digest(rows),'primary_count':len(rows),'primary_graph_state':meta.get('ifc_authored_source_graph')}
    entry['input_sha256']=digest([ident,entry]);return {'source':ident,'assessment_sha256':digest([ident,[entry]])},entry,archive,rows

def _projection_differences(raw,primary):
    occurrences=raw['categories']['occurrences'];observed={(fields(r)['GlobalId'],r[1]):r for r in occurrences}
    classes={r[1] for r in occurrences};selected={(r[0],r[1].upper()):r for r in primary if r[1].upper() in classes}
    if set(observed)!=set(selected) or len(observed)!=len(occurrences):raise ValueError('Protected material occurrence population differs from exact primary product identity projection.')
    differences=[]
    for key,r in observed.items():
        p=selected[key];native=fields(r).get('Name')
        if native==p[2]:continue
        # Old ExtractJob used Name or PSetName. Admit only that proven
        # legacy fallback; never make the projected label a source Name.
        props=json.loads(p[3] or '{}')
        if native not in (None,'') or not isinstance(p[2],str) or p[2] not in props:raise ValueError('Unexplained primary IFC name mismatch; source review held.')
        differences.append({'step':r[0],'guid':key[0],'class':r[1],'literal_source_name':native,'legacy_projection_label':p[2],'status':'LEGACY_PROPERTY_SET_FALLBACK_NOT_SOURCE_NAME','source_statement_sha256':r[2]})
    return sorted(differences,key=lambda r:r['step'])

def source_register(db,vid):
    plan,e,archive,primary=eligibility(db,vid);ident=plan['source']
    prior=[r for r in _rows(db,ident) if r['kind']=='DISPOSITION' and r['input_sha256']==e['input_sha256'] and r['status']==COMPLETE]
    if prior:return read_register(db,vid,prior[-1]['receipt_id'])
    if getattr(sys,'frozen',False):raise ValueError('Installed dedicated IFC material source review runtime not qualified.')
    from src.infra.services.document_reader_process import execute_document_review
    raw,_,_=execute_document_review(archive,ident['source_sha256'],{'kind':'ifc_material_assignment_inventory'},suffix='.ifc',timeout=90);validate(raw)
    _projection_differences(raw,primary)
    now,n,_,current=eligibility(db,vid)
    if now!=plan or n!=e or current!=primary:raise ValueError('Source changed during protected material review.')
    receipts={}
    for k,rows in raw['categories'].items():
        body={'entry':e,'category':k,'rows':rows,'count':len(rows),'row_sha256':digest(rows),'authority':'LITERAL_SOURCE_ONLY'}
        receipts[k]=_append(db,plan,'DISPOSITION',PACKET,0,body,digest([e['input_sha256'],k]))
    body={'entry':e,'packet_ids':receipts,'payload_sha256':digest(raw),'metadata':{k:v for k,v in raw.items() if k!='categories'},'authority':'LITERAL_SOURCE_ONLY'}
    rid=_append(db,plan,'DISPOSITION',COMPLETE,0,body,e['input_sha256'])
    return read_register(db,vid,rid)

def read_register(db,vid,rid):
    plan,e,_,_=eligibility(db,vid);ident=plan['source'];by={r['receipt_id']:r for r in _rows(db,ident)};r=by.get(rid)
    if not r or r['status']!=COMPLETE or r['input_sha256']!=e['input_sha256']:raise ValueError('Current complete material source register unavailable.')
    b=r['payload']['body']
    if b.get('entry')!=e or not isinstance(b.get('packet_ids'),dict) or set(b['packet_ids'])!=set(CATEGORIES):raise ValueError('Exact material source packet identity changed.')
    cats={}
    for k,i in b['packet_ids'].items():
        p=by.get(i)
        if not p or p['status']!=PACKET or p['input_sha256']!=digest([e['input_sha256'],k]):raise ValueError('Current raw material packet missing.')
        q=p['payload']['body']
        if q.get('category')!=k or q.get('entry')!=e or not isinstance(q.get('rows'),list) or q.get('count')!=len(q['rows']) or q.get('row_sha256')!=digest(q['rows']):raise ValueError('Current raw material packet changed.')
        cats[k]=q['rows']
    raw={**b['metadata'],'categories':cats};validate(raw)
    if raw.get('source_sha256')!=ident['source_sha256'] or digest(raw)!=b['payload_sha256']:raise ValueError('Complete exact material receipt differs.')
    return raw,rid,b['packet_ids'],ident

def _labels(mid,materials,seen=()):
    # Only follow authored material composition fields. Preserve repetition,
    # no selected inheritance, netting, geometry or property interpretation.
    if mid in seen or len(seen)>=16:raise ValueError('Cyclic or excessive authored material composition.')
    r=materials[mid];f=fields(r);k=r[1];seen=(*seen,mid)
    if k=='IFCMATERIAL':return [{'material_step':mid,'literal_name':f.get('Name')}]
    links=[]
    if k=='IFCMATERIALLAYER':links=[f.get('Material')]
    elif k=='IFCMATERIALLAYERSET':links=f.get('MaterialLayers') or []
    elif k=='IFCMATERIALLAYERSETUSAGE':links=[f.get('ForLayerSet')]
    elif k=='IFCMATERIALCONSTITUENT':links=[f.get('Material')]
    elif k=='IFCMATERIALCONSTITUENTSET':links=f.get('MaterialConstituents') or []
    else:return []  # exact raw unqualified material subtype is separately held
    result=[]
    for n in links:
        if n is None:continue
        if type(n) is not int or n not in materials:raise ValueError('Authored material composition reference unavailable.')
        result.extend(_labels(n,materials,seen))
        if len(result)>1024:raise ValueError('Material label source budget exceeded.')
    return result

def snapshot(db,vid,rid=None):
    raw,rid,packets,ident=read_register(db,vid,rid) if rid else source_register(db,vid);differences=_projection_differences(raw,eligibility(db,vid)[3]);cats=raw['categories'];materials={r[0]:r for r in cats['material_nodes']};direct=defaultdict(list);type_links=defaultdict(list)
    for r in cats['material_associations']:
        f=fields(r)
        for n in f['RelatedObjects']:direct[n].append([r[0],f['RelatingMaterial']])
    for r in cats['type_relations']:
        f=fields(r)
        for n in f['RelatedObjects']:type_links[n].append([r[0],f['RelatingType']])
    length=[r for r in cats['unit_nodes'] if r[1]=='IFCSIUNIT' and fields(r).get('UnitType')=='LENGTHUNIT']
    unit={'status':'EXACT_AUTHORED_PROJECT_LENGTH_UNIT','unit_step':length[0][0],'literal_prefix':fields(length[0]).get('Prefix'),'literal_name':fields(length[0]).get('Name')} if len(length)==1 else {'status':'PROJECT_LENGTH_UNIT_HELD'}
    defs=[];unknown=[]
    for n,r in materials.items():
        f=fields(r);qualified=r[1] in QUALIFIED_MATERIAL_CLASSES
        if not qualified:unknown.append(n)
        source_lengths={k:f[k] for k in ('LayerThickness','OffsetFromReferenceLine','ReferenceExtent') if k in f}
        defs.append({'step':n,'class':r[1],'material_definition_scope':'AUTHORED_SOURCE_FIELDS_ONLY' if qualified else 'UNQUALIFIED_MATERIAL_SUBTYPE_HELD','source_name':f.get('Name',f.get('LayerSetName')),'literal_material_names':_labels(n,materials),'authored_length_fields':source_lengths,'length_unit_source':unit if source_lengths else None,'source_statement_sha256':r[2]})
    labelmap={d['step']:d['literal_material_names'] for d in defs};rows=[]
    for k,role in (('occurrences','OCCURRENCE'),('types','TYPE'),('other_targets','OTHER_TARGET')):
        for r in cats[k]:
            n=r[0];f=fields(r);links=sorted(direct[n]);tl=sorted(type_links[n]);type_attached=[[rel,target,sorted(direct[target])] for rel,target in tl]
            state='NO_AUTHORED_DIRECT_MATERIAL_ASSOCIATION' if not links else 'DIRECT_AUTHORED_MATERIAL_ASSOCIATION' if len(links)==1 else 'MULTIPLE_DIRECT_AUTHORED_ASSOCIATIONS_REVIEW'
            rows.append({'step':n,'role':role,'guid':f.get('GlobalId'),'class':r[1],'name':f.get('Name'),'description':f.get('Description'),'tag':f.get('Tag'),'direct_source_state':state,'direct_material_links':links,'direct_literal_material_names':[[rel,target,labelmap[target]] for rel,target in links],'type_links':tl,'type_attached_material_links':type_attached,'effective_material':'NOT_INFERRED','source_statement_sha256':r[2]})
    rows.sort(key=lambda r:r['step']);counts=Counter();
    for r in rows:
        counts[r['role']+('_WITH_DIRECT' if r['direct_material_links'] else '_NO_DIRECT')]+=1
        if len(r['direct_material_links'])>1:counts[r['role']+'_MULTIPLE_DIRECT']+=1
        if any(x[2] for x in r['type_attached_material_links']):counts['TYPE_ATTACHED_SOURCE_ASSOCIATIONS']+=1
    summary=f"{raw['counts']['material_associations']} authored material association records, {raw['counts']['occurrences']} occurrence and {raw['counts']['types']} type identities. {counts['OCCURRENCE_WITH_DIRECT']} occurrences with direct source links; {counts['OCCURRENCE_NO_DIRECT']} with no direct authored link. No effective material or quantity inferred."
    result={'comparison_scope':METHOD,'source_register_receipt':rid,'source_packet_ids':packets,'source_categories':cats,'row_register':rows,'material_definitions':defs,'source_length_unit':unit,'counts':{'source_categories':raw['counts'],'population':dict(counts)},'unqualified_material_subtype_steps':unknown,'legacy_primary_name_discrepancies':differences,'summary':summary,'approval_allowed':False}
    inputs=[{'file_version_id':vid,'source_path':ident['source_path'],'source_sha256':ident['source_sha256'],'location':'Original IFC STEP material, occurrence/type association and unit records; exact packet receipt '+rid,'authority':'SOURCE_REVIEW_ONLY'}]
    return result,inputs

def candidate_facts(db,pid,result,inputs):
    source=inputs[0];vid=source['file_version_id'];rid=result['source_register_receipt'];ident,_,_=_source(db,vid)
    for r in result['row_register']:
        loc={'source_file':source['source_path'],'source_type':'ifc','location_label':'IFC STEP #'+str(r['step']),'step':r['step'],'source_register_receipt':rid,'extraction_run_id':ident['extraction_run_id'],'source_statement_sha256':r['source_statement_sha256']}
        fid='fact_ifc_material_source_'+digest([pid,vid,r['step'],rid]);v={k:r[k] for k in ('role','guid','class','direct_source_state','direct_material_links','direct_literal_material_names','type_links','type_attached_material_links','effective_material')}
        yield Fact(fid,pid,FACT_TYPE,'ifc_source_step',str(r['step']),{'file_version_id':vid},{'authority':'LITERAL_SOURCE_CANDIDATE'},ValueType.JSON,v,None,FactStatus.CANDIDATE,None,METHOD,[FactInput(vid,loc,'deterministic')],db._ts(),db._ts())

def validate_saved(db,pid,q,work):
    old=work['result'];vid=work['inputs'][0]['file_version_id'];new,inputs=snapshot(db,vid,old['source_register_receipt'])
    if new!=old or inputs!=work['inputs']:raise ValueError('Material source review changed.')
    expected={f.fact_id:f for f in candidate_facts(db,pid,new,inputs)}
    actual={r[0]:r for r in db.execute("SELECT f.fact_id,f.status,f.value_json,f.subject_id,f.method_id,i.location_json,i.input_kind FROM facts f JOIN fact_inputs i ON i.fact_id=f.fact_id WHERE f.project_id=? AND f.fact_type=? AND i.file_version_id=? AND f.status='CANDIDATE'",(pid,FACT_TYPE,vid))}
    if set(expected)!=set(actual):raise ValueError('Current material source candidate inventory missing or changed.')
    for n,f in expected.items():
        row=actual[n]
        if row[1]!='CANDIDATE' or json.loads(row[2])!=f.value or row[3]!=f.subject_id or row[4]!=METHOD or json.loads(row[5])!=f.inputs[0].location or row[6]!='deterministic':raise ValueError('Material source candidate identity/value differs.')

def run(db,g,pid,q,vid):
    ctx=get_engineering_context(db,pid);task=EngineeringRequest(db,pid,q,global_db=g,journey='SCOPE',intent=METHOD,deliverable='Whole authored IFC material assignment register',allowed_tools=(),max_calls=0);result=None;inputs=[]
    def finish(state,reason):
        work={'run_id':task.run_id,'project_id':pid,'phase':(ctx or {}).get('stage'),'engineering_context':ctx,'formula_id':METHOD,'state':state,'reason':reason,'inputs':inputs,'references':[],'tool_results':[],'result':result,'can_govern_truth':False}
        task.finish(state,work,classification='REVIEW_ONLY' if result else 'UNRESOLVED',holds=HOLDS if result else [reason])
        response={'answer':reason+('\n'+result['summary'] if result else ''),'mode':'answered' if result else 'refused','supporting_only':True,'engineering_work_run':work,'citations':[{'source_path':i['source_path'],'file_version_id':i['file_version_id'],'location':i['location']} for i in inputs]}
        if result:
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response['artifact_receipt']=export_engineering_dossier(db,g,pid,task.run_id,project_output='Working')
            except (ValueError,OSError,TypeError,KeyError) as exc:response['answer']+='\nDraft export held: '+str(exc)
        return response
    if not validate_current_context(ctx):return finish('HOLD','Set current project engineering context.')
    task.advance('CONTEXT_RESOLVED',context=ctx);task.advance('METHOD_SELECTED',method={'procedure':'SCOPE','algorithm':'Exact complete current authored IFC material associations, direct occurrence/type and original unit records; no inferred effective material or QTO.'})
    try:
        result,inputs=snapshot(db,vid);task.advance('EVIDENCE_BOUND',evidence_plan=inputs,method_authority='REVIEW_ONLY');task.advance('EXECUTING')
        fs=list(candidate_facts(db,pid,result,inputs));FactRepository(db).save_facts(fs)
        ident,_,_=_source(db,vid)
        db.execute("""UPDATE facts SET status='SUPERSEDED',updated_at=? WHERE project_id=? AND method_id=? AND status='CANDIDATE' AND EXISTS(SELECT 1 FROM fact_inputs i JOIN file_versions old ON old.file_version_id=i.file_version_id JOIN file_versions cur ON cur.file_id=old.file_id WHERE i.fact_id=facts.fact_id AND cur.file_version_id=? AND (old.file_version_id<>cur.file_version_id OR json_extract(i.location_json,'$.extraction_run_id')<>?))""",(db._ts(),pid,METHOD,vid,ident['extraction_run_id']));db.commit()
        validate_saved(db,pid,q,{'result':result,'inputs':inputs});task.advance('CHECKED',checks=[{'check':'Complete exact source packet identities and distinct direct/type/absence review candidates','status':'PASS','count':len(fs)}])
    except (ValueError,OSError,TypeError,KeyError,RuntimeError) as exc:result=None;return finish('HOLD',str(exc))
    return finish('PROPOSED','Draft authored material assignment register prepared; engineer review required.')

def review_fact(db,fact,result):
    try:
        rows=db.execute('SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?',(fact['fact_id'],)).fetchall()
        if fact['status']!='CANDIDATE' or len(rows)!=1 or rows[0][2]!='deterministic':raise ValueError('Current exact source candidate required.')
        vid,raw,_=rows[0];loc=json.loads(raw);snap,inputs=snapshot(db,vid,loc['source_register_receipt']);f=next(f for f in candidate_facts(db,db.project_id,snap,inputs) if f.fact_id==fact['fact_id'])
        if loc!=f.inputs[0].location or json.loads(fact['value_json'])!=f.value or fact['subject_id']!=f.subject_id:raise ValueError('Material source candidate changed.')
        result.update(status='REVIEW_ONLY',reason='EXACT_AUTHORED_MATERIAL_ASSIGNMENT_SOURCE_ONLY',unique_matching_hashes=1,matches=[{'relation':'AUTHORED_MATERIAL_SOURCE_ONLY','source_path':inputs[0]['source_path'],'file_version_id':vid,'page_no':None,'location_label':loc['location_label'],'literal':json.dumps(f.value,ensure_ascii=False)}])
    except (ValueError,OSError,TypeError,KeyError,RuntimeError,StopIteration):result['reason']='MATERIAL_SOURCE_OR_CANDIDATE_CHANGED'
    return result
