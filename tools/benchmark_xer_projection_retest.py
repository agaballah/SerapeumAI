"""Literal raw XER and scoped source relation projection retest.
Keep both old regression and distinct publisher specimens. Oracles are frozen
before intake; raw Latin-1 reversible text and independent table/field positions.
"""
import sys,json,hashlib,sqlite3,collections,decimal
from pathlib import Path
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,x):p.write_text(json.dumps(x,indent=2,ensure_ascii=False)+'\n')
def source(p):
    rows={};table=None;fields=[]
    for i,line in enumerate(p.read_bytes().decode('latin1').splitlines(),1):
        marker,*v=line.split('\t')
        if marker=='%T':table=v[0];fields=[]
        elif marker=='%F':fields=v
        elif marker=='%R':rows[str(i)]=[table,fields[:],v]
    return rows
def relation_oracle(rows):
    # Source literal joins using only declared row cells (not application projection).
    by_table=collections.defaultdict(list)
    for i,(table,cols,vals) in rows.items():by_table[table].append((i,dict(zip(cols,vals))))
    activities=collections.defaultdict(list)
    for i,r in by_table['TASK']:activities[r.get('task_id')].append(r.get('proj_id'))
    projects=collections.Counter(r.get('proj_id') for _,r in by_table['PROJECT'])
    result=[];holds=[]
    for i,r in by_table['TASKPRED']:
        p,s=r.get('pred_task_id'),r.get('task_id');proj=r.get('proj_id')
        if not p or not s:holds.append(i);continue
        if not proj:
            a,b=activities[p],activities[s]
            if len(a)!=1 or len(b)!=1 or a[0]!=b[0] or projects[b[0]]!=1:holds.append(i);continue
            proj=b[0]
        elif len(activities[s])==1 and proj!=activities[s][0]:holds.append(i);continue
        x=r.get('lag_hr_cnt');y=r.get('lag')
        # Scope explicit finite lag; unknown raw stays separately scored.
        lag=x if x not in (None,'') else y
        try:lag=float(decimal.Decimal(lag)) if lag not in (None,'') else None
        except decimal.InvalidOperation:lag=None
        result.append([proj,p,s,r.get('pred_type'),lag])
    return sorted(result,key=str),holds
def freeze(root,output):
    sources=json.loads((root/'acquired.json').read_text())
    for x in sources:
        p=root/x['file'];assert sha(p)==x['sha256']
        raw=source(p);rel,h=relation_oracle(raw)
        x['oracle']={'raw_rows':len(raw),'fields':sum(len(x[2]) for x in raw.values()),'source_row_digest':hashlib.sha256(json.dumps(raw,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),'relation_tuples':rel,'relation_holds':h}
        print(p.name,x['oracle']['raw_rows'],x['oracle']['fields'],len(rel),len(h),flush=True)
    save(output,{'script_sha256':sha(Path(__file__)),'sources':sources})
def run(root,manifest,work,out):
    from tools.run_successor_operation import one
    d=json.loads(manifest.read_text());assert sha(Path(__file__))==d['script_sha256'];work.mkdir();results=[]
    for x in d['sources']:
        p=root/x['file'];assert sha(p)==x['sha256']
        raw=source(p);oracle=x['oracle'];assert oracle['source_row_digest']==hashlib.sha256(json.dumps(raw,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        op=one(x,root,work,'pdfium');r={'file':x['file'],'operation':op}
        if op.get('independent_restore_exact'):
            proj=next(a for a in work.glob('project_'+x['sha256'][:12]+'_*') if not a.name.endswith('__original'));db=sqlite3.connect(next(proj.rglob('*.sqlite3')))
            got={str(i):[t,json.loads(a),json.loads(b)] for i,t,a,b in db.execute('select source_line,source_table,field_names_json,field_values_json from p6_raw_rows')}
            common=set(raw)&set(got);good=sum(raw[k]==got[k] for k in common)
            fields=sum(sum(x==y for x,y in zip(raw[k][2],got[k][2])) for k in common if raw[k][:2]==got[k][:2])
            aa=collections.Counter(tuple(t) for t in oracle['relation_tuples'])
            bb=collections.Counter(tuple(t) for t in db.execute('select p6_project_id,pred_activity_id,succ_activity_id,rel_type,lag from p6_relations'))
            n=sum((aa&bb).values())
            diag=json.loads(db.execute('select diagnostics_json from extraction_runs').fetchone()[0])
            r['metrics']={'raw_rows':{'expected':len(raw),'observed':len(got),'correct':good},'literal_fields':{'expected':oracle['fields'],'observed':sum(len(t[2]) for t in got.values()),'correct':fields},'relations':{'expected':sum(aa.values()),'observed':sum(bb.values()),'correct':n,'missing':[list(k) for k in (aa-bb).elements()][:20],'unexpected':[list(k) for k in (bb-aa).elements()][:20]},'holds':diag.get('projection_holds',[])}
            db.close()
        results.append(r);save(out,{'frozen_manifest_sha256':sha(manifest),'results':results})
        print(r['file'],r['operation']['operation'],r.get('metrics'),flush=True)
if __name__=='__main__':
    m=sys.argv[1];args=list(map(Path,sys.argv[2:]));(freeze if m=='freeze' else run)(*args)
