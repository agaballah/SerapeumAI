"""Supplementary measurement against the same frozen native oracle.
CAD persisted split tables and DGN standalone displayed literal text; no scores
for a derivative reader that was unavailable, or DGN native dimensions geometry.
"""
import json,sqlite3,sys,collections
from pathlib import Path
from tools.benchmark_new_native_corpus import cad_oracle,score,cnt,rounded,digest,serial_map,sha
root=Path(sys.argv[1]);work=Path(sys.argv[2]);f=Path(sys.argv[3]);d=json.load(open(f));results=[]
for x in d['sources']:
    if x['extension'] not in ('.dxf','.dgn'):continue
    p=root/x['file'];assert sha(p)==x['sha256']
    proj=next(q for q in work.glob('project_'+x['sha256'][:12]+'_'+x['extension'][1:]+'_*') if not q.name.endswith('__original'))
    with sqlite3.connect(next(proj.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as c:
        if p.suffix=='.dxf':
            ei,ef,_,_=cad_oracle(p);assert digest(serial_map(ei))==x['oracle']['identity_digest'] and digest(serial_map(ef))==x['oracle']['field_digest']
            a={}
            for table in ('cad_entities','cad_text_annotations','cad_dimensions'):
                qry=f"select handle,raw_json from {table}"+(" where layout!='summary'" if table=='cad_entities' else '')
                for h,q in c.execute(qry):
                    v=json.loads(q);assert h not in a
                    a[h]=(v.get('entity_type','DIMENSION' if table=='cad_dimensions' else 'UNKNOWN'),str(v.get('layer','0')).casefold(),v)
            ai={h:(v[0],v[1]) for h,v in a.items() if v[0] not in ('VERTEX','SEQEND','ATTRIB')}
            af={}
            for h,k in ef:
                if h not in a or k not in a[h][2]:continue
                v=a[h][2][k]
                if k=='vertices' and isinstance(v,list):v=[{kk:rounded(float(vv)) for kk,vv in pt.items()} for pt in v]
                elif isinstance(v,float):v=rounded(v)
                af[h,k]=v
            checks={'top_level_handle_type_layer':score(ei,ai),'selected_source_fields':score(ef,af)}
            details={'full_split_table_join_by_exact_handle':True,'mismatched_fields':[{'handle':h,'field':k,'expected':v,'actual':af.get((h,k))} for (h,k),v in ef.items() if af.get((h,k))!=v][:25],'missing_identity_types':dict(collections.Counter(ei[h][0] for h in ei.keys()-ai.keys())),'wrong_identity_types':[(h,ei[h],ai[h]) for h in ei.keys()&ai.keys() if ei[h]!=ai[h]][:20],'unexpected_identity_types':dict(collections.Counter(ai[h][0] for h in ai.keys()-ei.keys()))}
        else:
            expected=collections.Counter(q['literal'] for q in x['oracle']['expected_printed_dimensions']);found=collections.Counter();ids=collections.defaultdict(list)
            for i,v in c.execute('select native_or_derivative_id,raw_json from native_reader_records where record_type="dgn_native_entity"'):
                raw=json.loads(v);t=raw.get('data',{}).get('text')
                if isinstance(t,str) and t.strip() in expected:found[t.strip()]+=1;ids[t.strip()].append(i)
            checks={'printed_dimension_standalone_text_multiset':cnt(expected,found)}
            details={'source_ids':dict(ids),'expected':dict(expected),'observed':dict(found),'scope':'Exact standalone native displayed text tokens in the published dimension groups, not dimension endpoints/source relationship or per-position qualification.'}
    results.append({'file':p.name,'source_sha256':x['sha256'],'metrics':checks,'details':details})
    print(p.name,checks,flush=True)
Path(sys.argv[4]).write_text(json.dumps({'frozen_manifest_sha256':sha(f),'results':results,'note':'Original initial table-only and geometry candidate scores kept; this explicitly inspects full persisted native routes, not re-extracting or altering the pre-declared oracle.'},indent=2,ensure_ascii=False)+'\n')
