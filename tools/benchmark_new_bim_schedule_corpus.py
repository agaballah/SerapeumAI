"""Fresh IFC/RVT/MPP actual-intake qualification with frozen external source oracles.
IFC literals parsed independently of application and IfcOpenShell; RVT reference
is the source author's IFC export, not an assertion of complete native geometry.
MPP counterpart is publisher-provided XML: revision comparability is checked,
and no derived slack is treated as native evidence.
"""
import sys, json, hashlib, re, sqlite3, collections, math, pathlib
from xml.etree import ElementTree as ET
from decimal import Decimal
P=pathlib.Path
def sha(p): return hashlib.sha256(P(p).read_bytes()).hexdigest()
def save(p,x): P(p).write_text(json.dumps(x,indent=2,ensure_ascii=False)+'\n')
def metric(exp,obs):
    shared=exp.keys()&obs.keys()
    ok=sum(exp[k]==obs[k] for k in shared)
    return dict(expected=len(exp),observed=len(obs),correct=ok,wrong=len(shared)-ok,missing=len(exp.keys()-obs.keys()),unexpected=len(obs.keys()-exp.keys()),recall_pct=100*ok/len(exp) if exp else None,precision_pct=100*ok/len(obs) if obs else None,mismatches=[(k,exp[k],obs[k]) for k in sorted(shared) if exp[k]!=obs[k]][:20],missing_sample=sorted(exp.keys()-obs.keys())[:20],unexpected_sample=sorted(obs.keys()-exp.keys())[:20])
def tokenize(s):
    tokens=[];start=0;depth=0;quoted=False;i=0
    while i<len(s):
        ch=s[i]
        if ch=="'":
            if quoted and i+1<len(s) and s[i+1]=="'": i+=2;continue
            quoted=not quoted
        if not quoted:
            if ch=='(':depth+=1
            elif ch==')':depth-=1
            elif ch==',' and depth==0:tokens.append(s[start:i].strip());start=i+1
        i+=1
    tokens.append(s[start:].strip());return tokens
def literal(x): return None if x in ('$', '*') else x[1:-1].replace("''","'") if x.startswith("'") else x
def refs(x): return [int(n) for n in re.findall(r'#(\d+)',x)]
CLASSES={'IFCSITE','IFCBUILDING','IFCBUILDINGSTOREY','IFCBUILDINGELEMENTPROXY','IFCFLOWTERMINAL','IFCFLOWSEGMENT','IFCAIRTERMINAL','IFCDUCTSEGMENT','IFCCHIMNEY','IFCWALL','IFCBEAM','IFCFOOTING','IFCROOF','IFCDISCRETEACCESSORY'}
SPATIAL={'IFCSITE','IFCBUILDING','IFCBUILDINGSTOREY'}
def step_oracle(p):
    text=P(p).read_text(encoding='utf-8-sig')
    rows={int(i):(c.upper(),tokenize(a)) for i,c,a in re.findall(r'^\s*#(\d+)\s*=\s*(IFC\w+)\s*\((.*)\)\s*;\s*$',text,re.M|re.I)}
    # Each specimen uses one entity per physical line. Refuse silently missed records.
    assert len(rows)==len(re.findall(r'^\s*#\d+\s*=\s*IFC\w+\s*\(',text,re.M|re.I))
    products={};projects={};spatial={};quantities={};containers={}
    for i,(c,a) in rows.items():
        if c=='IFCRELCONTAINEDINSPATIALSTRUCTURE':
            for n in refs(a[4]):containers[n]=literal(rows[refs(a[5])[0]][1][0])
    for i,(c,a) in rows.items():
        if c in CLASSES:
            id=literal(a[0]);products[id]=[c,literal(a[2]),literal(a[7]) if c not in SPATIAL else None,containers.get(i)]
            if c in SPATIAL:spatial[id]=[c,literal(a[2]),None]
        if c=='IFCPROJECT':projects[literal(a[0])]=literal(a[2])
    for i,(c,a) in rows.items():
        if c=='IFCRELAGGREGATES':
            parent=literal(rows[refs(a[4])[0]][1][0])
            for child in refs(a[5]):
                ct,ca=rows[child];id=literal(ca[0])
                if ct in ('IFCBUILDING','IFCBUILDINGSTOREY'):spatial[id][2]=parent
        if c=='IFCRELDEFINESBYPROPERTIES' and len(refs(a[5]))==1:
            qset=refs(a[5])[0];qc,qa=rows[qset]
            if qc!='IFCELEMENTQUANTITY':continue
            for target in refs(a[4]):
                id=literal(rows[target][1][0])
                for q in refs(qa[5]):
                    kind,v=rows[q]
                    if kind in ('IFCQUANTITYLENGTH','IFCQUANTITYAREA','IFCQUANTITYVOLUME','IFCQUANTITYCOUNT','IFCQUANTITYWEIGHT','IFCQUANTITYTIME'):
                        quantities[f'{id}:{q}']=[literal(qa[2]),literal(v[0]),kind,float(v[3]),i]
    return {'step_entity_count':len(rows),'project':projects,'products':products,'spatial':spatial,'occurrence_quantity_values':quantities,'all_literal_root_classes':dict(collections.Counter(c for c,a in rows.values() if a and re.fullmatch(r"'[0-9A-Za-z_$]{22}'",a[0])))}
NS='{http://schemas.microsoft.com/project}'
def mpp_oracle(p):
    r=ET.parse(p).getroot();tasks={};relations={}
    columns=['Name','Start','Finish','Duration','DurationFormat','TotalSlack','FreeSlack','StartSlack','FinishSlack','OutlineLevel','Summary']
    for t in r.findall(NS+'Tasks/'+NS+'Task'):
        uid=t.findtext(NS+'UID')
        if uid in (None,'0'): continue
        tasks[uid]={k:t.findtext(NS+k) for k in columns if t.findtext(NS+k) is not None}
        for j,x in enumerate(t.findall(NS+'PredecessorLink')):
            relations[f'{uid}:{x.findtext(NS+"PredecessorUID")}:{j}']=[x.findtext(NS+k) for k in ('Type','LinkLag','LagFormat')]
    return {'project':{k:r.findtext(NS+k) for k in ('GUID','Title','Name','LastSaved','StartDate','FinishDate')},'tasks':tasks,'relations':relations}
def freeze(folder,out):
    index=json.loads(P('benchmark/manifests/NEW_CORPUS_ACQUISITIONS.json').read_text())['bim_schedule_acquired_not_measured']
    for x in index:
        p=folder/x['file'];assert sha(p)==x['sha256'] and p.stat().st_size==x['bytes']
        if p.suffix=='.ifc':x['oracle']=step_oracle(p)
        elif p.suffix=='.rvt':
            ref=folder/x['reference']['file'];assert sha(ref)==x['reference']['sha256']
            import tools.benchmark_rvt_independent as r
            r.classes=['IfcWall','IfcRoof']
            tmp=folder/'rvt-frozen.json';r.freeze(p,ref,tmp);x['oracle']=json.loads(tmp.read_text())
        else:
            ref=folder/x['reference']['file'];assert sha(ref)==x['reference']['sha256'];x['oracle']=mpp_oracle(ref)
        print('FROZEN',p.name,flush=True)
    save(out,{'schema':'new-bim-schedule-v1','scope':'Direct STEP entity identities, names, native tags, containers and explicit quantity values; RVT publisher IFC paired numeric tag, material and geometry comparison; MPP publisher paired XML selected explicit task and relation fields; separate archive/restore. Not geometry or source completeness certification.','script_sha256':sha(__file__),'sources':index})
def sql_score_ifc(db,o):
    products={i:[t.upper(),n,tag,cont] for i,t,n,tag,cont in db.execute('select element_id,entity_type,name,tag,spatial_container_id from ifc_elements')}
    projects=dict(db.execute('select global_id,name from ifc_projects'))
    spatial={i:[t.upper(),n,parent] for i,t,n,parent in db.execute('select element_id,entity_type,name,parent_id from ifc_spatial_structure')}
    q={}
    for id,raw in db.execute('select element_id,raw_properties_json from ifc_elements'):
        for ps in json.loads(raw).values():
            for v in (ps.get('native_quantity_evidence') or {}).get('occurrence_quantities',[]):
                if v.get('quantity_step') and v.get('value') is not None:
                    q[f'{id}:{v["quantity_step"]}']=[v['set_name'],v['quantity_name'],v['quantity_type'].upper(),float(v['value']),v['relationship_step']]
    return {k:metric(o[k],v) for k,v in [('project',projects),('products',products),('spatial',spatial),('occurrence_quantity_values',q)]}
def sql_score_mpp(db,o):
    tasks={};relations=[];project={}
    for kind,uid,raw in db.execute('select record_kind,source_uid,raw_json from mspdi_records order by ordinal'):
        d=json.loads(raw)
        if kind=='project':project=d['fields']
        if kind=='task' and uid!='0':tasks[uid]=d['raw_fields']
        if kind=='relation':relations.append(d)
    result={'project_companion':o['project'],'observed_project':{k:project.get(k) for k in o['project']},'identity':metric({k:True for k in o['tasks']},{k:True for k in tasks}),'fields':{}}
    for k in sorted({x for t in o['tasks'].values() for x in t}):
        a={uid:t[k] for uid,t in o['tasks'].items() if k in t};b={uid:t[k] for uid,t in tasks.items() if k in t}
        if k in ('Start','Finish'):a={i:v[:19] for i,v in a.items()};b={i:v[:19] for i,v in b.items()}
        result['fields'][k]=metric(a,b)
    exp=collections.Counter((k.split(':')[0],k.split(':')[1],*v) for k,v in o['relations'].items())
    obs=collections.Counter((x['successor_uid'],x['predecessor_uid'],*(str(x['raw_fields'].get(k)) if x['raw_fields'].get(k) is not None else None for k in ('Type','LinkLag','LagFormat'))) for x in relations)
    n=sum((exp&obs).values());result['relations']={'expected':sum(exp.values()),'observed':sum(obs.values()),'correct':n,'recall_pct':100*n/sum(exp.values()) if exp else None,'precision_pct':100*n/sum(obs.values()) if obs else None}
    result['scope']='Publisher counterpart comparison; check title, GUID, task identity and dates for state comparability. XML derivative float/format differences do not certify binary source values.'
    return result
def execute(folder,manifest,work,out):
    from tools.run_successor_operation import one
    data=json.loads(manifest.read_text());assert data['script_sha256']==sha(__file__)
    work.mkdir(exist_ok=False);res=[]
    for x in data['sources']:
        op=one(x,folder,work,'pdfium');entry={'file':x['file'],'operation':op}
        if op.get('independent_restore_exact') and op.get('required_data_presence'):
            proj=next(q for q in work.glob('project_'+x['sha256'][:12]+'_*') if not q.name.endswith('__original'))
            dbpath=next(proj.rglob('*.sqlite3'));db=sqlite3.connect(dbpath)
            try:
                if x['extension']=='.ifc':entry['metrics']=sql_score_ifc(db,x['oracle'])
                elif x['extension']=='.mpp':entry['metrics']=sql_score_mpp(db,x['oracle'])
                else:
                    import tools.benchmark_rvt_independent as r
                    info=json.loads(db.execute('select diagnostics_json from extraction_runs').fetchone()[0]);derived=dbpath.parent/info['derivative_archive_relpath'];assert sha(derived)==info['derivative_sha256']
                    rows=[(k,json.loads(raw)) for k,raw in db.execute('select record_type,raw_json from native_reader_records order by ordinal')]
                    entry['metrics']=r.score(x['oracle'],[v for k,v in rows if 'id' in v and 'class_name' in v],[v for k,v in rows if k=='rvt_derivative_material_association'],derived)
            except Exception as exc:entry['score_hold']=repr(exc)
            finally:db.close()
        res.append(entry);save(out,{'manifest_sha256':sha(manifest),'results':res})
        print(x['file'],op['operation'],op.get('persisted_counts'),str(entry.get('score_hold','')),flush=True)
if __name__=='__main__':
    mode=sys.argv[1];args=list(map(P,sys.argv[2:]))
    if mode=='freeze':freeze(*args)
    elif mode=='run':execute(*args)
