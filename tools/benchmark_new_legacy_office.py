"""Compare legacy Office application intake with independent Apache POI source
stories and active-slide header/footer strings, frozen before fresh mount.
Original bytes remain separately archived; formatting and fields not inferred.
"""
import base64, hashlib, json, re, sqlite3, sys
from pathlib import Path
from collections import Counter
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def norm(s):return ' '.join(s.split())
def save(p,data):p.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n')
def freeze(root,manifest):
    index=json.loads(Path('benchmark/manifests/NEW_CORPUS_ACQUISITIONS.json').read_text())['office_sources']
    sources=[]
    for x in index:
        if x['extension'] not in ('.doc','.ppt'):continue
        p=root/x['file'];assert sha(p)==x['sha256']
        tsv=root/(p.suffix[1:]+'.tsv');rows=[]
        for line in tsv.read_text().splitlines():
            if line.count('\t')!=2:continue
            kind,id,value=line.split('\t')
            rows.append({'kind':kind,'ordinal':int(id),'source_text':base64.b64decode(value).decode()})
        assert rows
        sources.append({**x,'oracle_rows':rows,'oracle_tsv_sha256':sha(tsv)})
    save(manifest,{'scope':'Apache POI 5.5.1 direct binary live stories/visible per-slide literal text vs application ODT/PPTX conversion. No claim of all field/layout/shape fidelity.','java_source_sha256':sha('tools/LegacyOfficeOracle.java'),'script_sha256':sha(__file__),'sources':sources})
def run(root,manifest,work,out):
    from tools.run_successor_operation import one
    d=json.loads(manifest.read_text());assert d['script_sha256']==sha(__file__)
    work.mkdir();result=[]
    for x in d['sources']:
        op=one(x,root,work,'pdfium');r={'file':x['file'],'operation':op}
        if op.get('independent_restore_exact') and op.get('required_data_presence'):
            proj=next(q for q in work.glob('project_'+x['sha256'][:12]+'_*') if not q.name.endswith('__original'))
            db=sqlite3.connect(next(proj.rglob('*.sqlite3')))
            pages=db.execute('select page_no,text_content,metadata_json from pdf_pages order by page_no').fetchall()
            cols=[x[1] for x in db.execute('pragma table_info(doc_blocks)')]
            records=[dict(zip(cols,row)) for row in db.execute('select * from doc_blocks')]
            # Independent expected fragments compared to original source content
            # with whitespace-only normalization. Restrict PPT by actual slide.
            r['pages']=[{'page':n,'text':t} for n,t,m in pages]
            r['blocks']=[{k:v for k,v in row.items() if k in ('text','heading_title','page_index','source_type')} for row in records]
            lookup={}
            for n,t,m in pages:lookup[n]=norm(t or '')
            alltext=norm(' '.join(t or '' for n,t,m in pages))
            obs=[]
            for row in x['oracle_rows']:
                expected=norm(row['source_text'])
                actual=lookup.get(row['ordinal'],'') if x['extension']=='.ppt' else alltext
                obs.append({**row,'literal_text_found':bool(expected and expected in actual)})
            r['observations']=obs;r['literal_recall']={'expected':len(obs),'matching':sum(x['literal_text_found'] for x in obs),'precision_status':'NOT_MEASURED (complete converted text and extra occurrences require separately scoped comparison)'}
            db.close()
        result.append(r);save(out,{'oracle_sha256':sha(manifest),'results':result})
        print(r['file'],op['operation'],r.get('literal_recall'),flush=True)
if __name__=='__main__':
    mode=sys.argv[1];args=list(map(Path,sys.argv[2:]));(freeze if mode=='freeze' else run)(*args)
