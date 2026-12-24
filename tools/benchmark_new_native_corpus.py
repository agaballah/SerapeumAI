"""Freeze independent source ASCII CAD tags, published dimensions and XER rows
before native app intake. Reference DWG companion does not prove original DWG
geometry absent a native read path. Never claim a derived candidate as display text.
"""
import json,hashlib,sqlite3,sys,math
from pathlib import Path
from collections import Counter
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
def score(a,b):
    k=a.keys()&b.keys();ok=sum(a[x]==b[x] for x in k)
    return {'expected':len(a),'observed':len(b),'correct':ok,'missing':len(a.keys()-b.keys()),'unexpected':len(b.keys()-a.keys()),'wrong':len(k)-ok,'recall_pct':100*ok/len(a) if a else None,'precision_pct':100*ok/len(b) if b else None,'mismatch_sample':[str(x) for x in k if a[x]!=b[x]][:12]}
def cnt(a,b):
    n=sum((a&b).values());e=sum(a.values());o=sum(b.values())
    return {'expected':e,'observed':o,'correct':n,'missing':e-n,'unexpected':o-n,'recall_pct':100*n/e if e else None,'precision_pct':100*n/o if o else None}
def rounded(x):
    if isinstance(x,float):return round(x,8)
    return x
def cad_oracle(p):
    raw=p.read_bytes()
    try:lines=raw.decode('utf-8-sig').splitlines()
    except UnicodeDecodeError:lines=raw.decode('cp1252').splitlines()
    assert len(lines)%2==0
    tags=[(int(lines[i].strip()),lines[i+1]) for i in range(0,len(lines),2)]
    rec=[];section=False;cur=None
    for c,v in tags:
        if c==0:
            if cur:rec.append(cur)
            cur=[v.strip(),[]] if section and v.strip()!='ENDSEC' else None
            if v.strip()=='ENDSEC':section=False
        elif c==2 and v.strip()=='ENTITIES' and not section:section=True
        elif cur:cur[1].append((c,v))
    identity={};fields={};nested=Counter();types=Counter()
    for kind,g in rec:
        t=dict(g);h=t.get(5,'').strip()
        if not h:raise ValueError('source handle missing')
        types[kind]+=1
        if kind in ('VERTEX','SEQEND','ATTRIB'):nested[kind]+=1;continue
        identity[h]=(kind,t.get(8,'0').strip().casefold())
        def add(source,key,default=None):
            v=t.get(source,default)
            if v is not None:fields[h,key]=rounded(float(v))
        def vec(c,prefix):
            for k,j in enumerate('xyz'):add(c+10*k,prefix+'_'+j,'0')
        if kind=='LINE':vec(10,'start');vec(11,'end')
        if kind in ('CIRCLE','ARC'):
            vec(10,'center');add(40,'radius')
            if kind=='ARC':add(50,'start_angle_deg');add(51,'end_angle_deg')
        if kind=='TEXT':
            fields[h,'text']=t.get(1,'')
            for j,c in enumerate((10,20,30)):add(c,'xyz'[j],'0')
            add(40,'height');add(50,'rotation_deg','0')
        if kind=='MTEXT':
            fields[h,'raw_text']=''.join(v for c,v in g if c in (3,1));add(40,'height')
        if kind=='INSERT':
            fields[h,'block_name']=t.get(2,'');vec(10,'insert')
            for c,k in [(41,'xscale'),(42,'yscale'),(43,'zscale')]:add(c,k,'1')
            add(50,'rotation_deg','0')
        if kind=='DIMENSION':
            if 42 in t:add(42,'source_recorded_measurement')
            if 1 in t:fields[h,'text_override']=t[1]
        if kind=='LWPOLYLINE':
            pts=[]
            for c,v in g:
                if c==10:pts.append({'x':rounded(float(v)),'y':0.,'z':rounded(float(t.get(38,0))),'start_width':0.,'end_width':0.,'bulge':0.})
                elif pts and c in (20,40,41,42):pts[-1][{20:'y',40:'start_width',41:'end_width',42:'bulge'}[c]]=rounded(float(v))
            fields[h,'vertices']=pts;fields[h,'vertex_count']=len(pts)
    return identity,fields,dict(types),dict(nested)
def xer_oracle(p):
    rows={};table=None;fields=None
    for i,line in enumerate(p.read_text(encoding='cp1252').splitlines(),1):
        t,*v=line.split('\t')
        if t=='%T':table=v[0]
        elif t=='%F':fields=v
        elif t=='%R':rows[i]=(table,list(fields),v)
    return rows
def serial_map(m):return sorted([[list(k) if isinstance(k,tuple) else k,v] for k,v in m.items()],key=lambda x:str(x[0]))
def freeze(dir,path):
    registry=json.load(open('benchmark/manifests/NEW_CORPUS_ACQUISITIONS.json'))['native_acquired_not_measured'];out=[]
    for x in registry:
        p=dir/x['file'];assert sha(p)==x['sha256'] and p.stat().st_size==x['bytes']
        if p.suffix in ('.dxf','.dwg'):
            companion=p if p.suffix=='.dxf' else p.with_suffix('.dxf')
            i,f,t,n=cad_oracle(companion);oracle={'reference_sha256':sha(companion),'identities':len(i),'fields':len(f),'identity_digest':digest(serial_map(i)),'field_digest':digest(serial_map(f)),'entity_section_types':t,'subentity_record_counts_excluded_from_top_level':n}
        elif p.suffix=='.xer':
            rows=xer_oracle(p);oracle={'row_digest':digest(serial_map(rows)),'expected_rows':len(rows),'expected_literal_fields':sum(len(v[2]) for v in rows.values()),'tables':dict(Counter(v[0] for v in rows.values()))}
        else:
            ref=dir/'RD701-ref.pdf';assert sha(ref)==x['reference_sha256']
            prior=json.load(open('benchmark/manifests/GENERAL_PDF_ODOT_RD701_EXPECTED.json'))
            assert prior['source_sha256']==sha(ref)
            oracle={'published_pdf_sha256':sha(ref),'expected_printed_dimensions':prior['anchors'],'expected_panel_title_counts':{'ASPHALT CONCRETE':2,'PORTLAND CEMENT CONCRETE':2,'DRAINAGE CURBS':1,'DRAINAGE CURBS UNDER GUARDRAIL':1},'scope':'Finite printed counterpart labels; native source geometry candidates not treated as authored display values or per-location proof.'}
        out.append({**x,'oracle':oracle})
        print('FROZEN',p.name,{k:v for k,v in oracle.items() if k in ('identities','fields','expected_rows','expected_literal_fields')},flush=True)
    path.write_text(json.dumps({'schema':'new-native-v1','scope':'Independent ASCII source tag / raw tabular rows / printed publisher PDF label oracle frozen before application mount. Distinct native source and derivative authority.','sources':out,'oracle_script_sha256':sha(Path(__file__))},indent=2,ensure_ascii=False)+'\n')
def run(dir,path,work,out):
    from tools.run_successor_operation import one
    d=json.load(open(path));assert d['oracle_script_sha256']==sha(Path(__file__));work.mkdir();results=[]
    for x in d['sources']:
        p=dir/x['file'];assert sha(p)==x['sha256'];op=one(x,dir,work,'pdfium');metrics={};details={}
        if op.get('independent_restore_exact'):
            proj=next(q for q in work.glob('project_'+x['sha256'][:12]+'_'+x['extension'][1:]+'_*') if not q.name.endswith('__original'))
            with sqlite3.connect(next(proj.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as c:
                assert c.execute('pragma integrity_check').fetchone()[0]=='ok'
                if p.suffix=='.xer':
                    e=xer_oracle(p);assert digest(serial_map(e))==x['oracle']['row_digest']
                    a={i:(t,json.loads(f),json.loads(v)) for i,t,f,v in c.execute('select source_line,source_table,field_names_json,field_values_json from p6_raw_rows')}
                    metrics['source_rows']=score(e,a);getfields=lambda r:{(i,j):(f[j] if j<len(f) else None,v) for i,(_,f,vs) in r.items() for j,v in enumerate(vs)}
                    metrics['source_fields']=score(getfields(e),getfields(a))
                elif p.suffix=='.dxf':
                    ei,ef,_,_=cad_oracle(p);assert digest(serial_map(ei))==x['oracle']['identity_digest'] and digest(serial_map(ef))==x['oracle']['field_digest']
                    a={h:(t,l.casefold(),json.loads(q)) for h,t,l,q in c.execute("select handle,entity_type,layer,raw_json from cad_entities where layout!='summary'")}
                    # Native occurrences included separately from nested ATTRIB/VERTEX/SEQEND.
                    ai={h:(v[0],v[1]) for h,v in a.items() if v[0] not in ('VERTEX','SEQEND','ATTRIB')}
                    af={}
                    for h,k in ef:
                        if h not in a or k not in a[h][2]:continue
                        v=a[h][2][k]
                        if k=='vertices' and isinstance(v,list):v=[{kk:rounded(float(vv)) for kk,vv in pt.items()} for pt in v]
                        elif isinstance(v,float):v=rounded(v)
                        af[h,k]=v
                    metrics['top_level_handle_type_layer']=score(ei,ai);metrics['selected_explicit_source_geometry_text_fields']=score(ef,af)
                    details={'other_source_required_fields_not_scored':'Unknown and unsupported entity geometry, complex hatches/splines, layout and attributes are not certified. Field precision within defined raw tag contract; extra top-level records counted separately.'}
                elif p.suffix=='.dwg':
                    details={'scope_hold':'No source-mode native DWG helper or Cargo installed in this cloud environment; companion DXF oracle frozen, archive/restore verified separately. No DWG extraction accuracy claim.'}
                elif p.suffix=='.dgn':
                    rows=[(k,json.loads(v)) for k,v in c.execute('select record_type,raw_json from native_reader_records')]
                    strings=Counter();cands=Counter();natives=[]
                    for k,v in rows:
                        if k=='dgn_native_entity':
                            text=v.get('data',{}).get('text')
                            if isinstance(text,str) and text.strip():strings[' '.join(text.split()).upper()]+=1
                        dim=v.get('dimension_source_observation',{})
                        if dim:
                            natives.append(dim)
                            a=dim.get('linear_geometry_observation',{}) or {};unit=str(a.get('model_master_unit','')).strip()
                            factor=12 if unit=="'" else (1 if unit=='in' else None)
                            if factor is not None and a.get('status')=='LINEAR_GEOMETRY_CANDIDATE_REVIEW_ONLY':
                                for n in a.get('scaled_projected_master_candidate',[]):cands[str(round(float(n)*factor,3))]+=1
                    e=Counter(x['oracle']['expected_panel_title_counts']);actual=Counter({k:strings[k] for k in e if strings[k]})
                    metrics['panel_titles_selected_literal_occurrences']=cnt(e,actual)
                    expected=Counter(str(round(float(y['literal'].strip('"')),3)) for y in x['oracle']['expected_printed_dimensions'])
                    details={'native_dimension_observation_count':len(natives),'native_linear_geometry_candidates_inch':dict(cands),'independent_printed_value_counts':dict(expected),'geometry_candidate_multiset_diagnostic':cnt(expected,cands),'authored_display_accuracy':'UNSCORED: native authored display and exact page position not decoded; do not use candidate geometry as printed truth.','all_exact_native_text_count':sum(strings.values()),'sample_native_texts':list(strings)[:30]}
        results.append({'file':p.name,'extension':p.suffix,'operation':op,'metrics':metrics,'details':details})
        out.write_text(json.dumps({'oracle_sha256':sha(path),'results':results},indent=2,ensure_ascii=False)+'\n');print(p.name,op['operation'],{k:(v['correct'],v['expected'],v['observed']) for k,v in metrics.items()},flush=True)
if __name__=='__main__':
    import sys
    d=Path(sys.argv[2]).resolve();p=Path(sys.argv[3]).resolve()
    if sys.argv[1]=='freeze':freeze(d,p)
    else:run(d,p,Path(sys.argv[4]).resolve(),Path(sys.argv[5]).resolve())
