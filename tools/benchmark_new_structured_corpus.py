"""Two-stage independent raw field and source-position challenge.
Freeze independently decoded values before actual mount; later score restored
text and indexed locations. Original bytes remain immutable, not a substitute
for parsed field fidelity. No product code imported until run phase.
"""
import argparse,csv,hashlib,io,json,re,sqlite3
from pathlib import Path
from xml.etree import ElementTree as ET

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def enc(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,default=str,separators=(',',':')).encode()
def summary(d):
    h=hashlib.sha256()
    for k,v in sorted(d.items(),key=lambda x:enc(x[0])):
        h.update(enc([k,v])+b'\n')
    return {'expected':len(d),'inventory_sha256':h.hexdigest()}
def flatten(x,path=()):
    if isinstance(x,dict):return {k:v for a,b in x.items() for k,v in flatten(b,path+(str(a),)).items()}
    if isinstance(x,list):return {k:v for i,b in enumerate(x) for k,v in flatten(b,path+(i,)).items()}
    return {path:(type(x).__name__,x)}
def xml_fields(e,path=()):
    out={path+('element',):e.tag,path+('text',):e.text or '',path+('tail',):e.tail or ''}
    out.update({path+('attribute',k):v for k,v in e.attrib.items()})
    for i,c in enumerate(e):out.update(xml_fields(c,path+(i,)))
    return out
def inventories(text,ext):
    d={'source_lines':dict(enumerate(text.splitlines(keepends=True)))}
    if ext in ('.csv','.tsv'):
        delim=',' if ext=='.csv' else '\t'
        d['literal_cells']={(i,j):v for i,row in enumerate(csv.reader(io.StringIO(text,newline=''),delimiter=delim)) for j,v in enumerate(row)}
    elif ext in ('.json','.yaml','.yml'):
        if ext=='.json':obj=json.loads(text)
        else:
            import yaml
            obj=yaml.safe_load(text)
        d['scalar_paths_types_values']=flatten(obj)
    elif ext=='.xml':d['xml_elements_attributes_text_tail']=xml_fields(ET.fromstring(text))
    return d
def compare(a,b):
    intersect=a.keys()&b.keys(); correct=sum(a[k]==b[k] for k in intersect)
    return {'expected':len(a),'observed':len(b),'correct':correct,'missing':len(a.keys()-b.keys()),'wrong':len(intersect)-correct,'unexpected':len(b.keys()-a.keys()),'held':0,'recall_pct':100*correct/len(a) if a else None,'precision_pct':100*correct/len(b) if b else None}
def source_text(p):
    raw=p.read_bytes()
    try:return raw.decode('utf-8'),'UTF-8'
    except UnicodeDecodeError:return raw.decode('latin-1'),'ISO-8859-1 fallback (source encoding not independently declared)'
def index_coverage(text,rows):
    mask=bytearray(len(text));bad=[]
    for heading,content in rows:
        m=re.fullmatch(r'Lines (\d+)-(\d+), chars (\d+)-(\d+)',heading or '')
        if not m:bad.append({'heading':heading,'reason':'missing source range'});continue
        first,last,start,end=map(int,m.groups());i=start-1
        if not 0<=i<end<=len(text) or first!=text.count('\n',0,i)+1 or last!=text.count('\n',0,end)+1 or content!=text[i:end]:
            bad.append({'heading':heading,'reason':'range, line or text mismatch'});continue
        mask[i:end]=b'\1'*(end-i)
    expected=sum(not c.isspace() for c in text)
    matched=sum(bool(mask[i]) and not c.isspace() for i,c in enumerate(text))
    return {'expected_nonwhitespace_characters':expected,'correct_position_covered':matched,'missing':expected-matched,'recall_pct':100*matched/expected if expected else None,'emitted_blocks':len(rows),'exact_blocks':len(rows)-len(bad),'block_precision_pct':100*(len(rows)-len(bad))/len(rows) if rows else None,'wrong_blocks':bad[:30]}
def freeze(a):
    paths=json.loads(a.acquisitions.read_text());out=[]
    for r in paths:
        p=a.corpus/r['file'];assert sha(p)==r['sha256'] and p.stat().st_size==r['bytes']
        text,encoding=source_text(p)
        metrics={k:summary(v) for k,v in inventories(text,r['extension']).items()}
        out.append({**r,'oracle_encoding':encoding,'oracle_text_sha256':hashlib.sha256(text.encode()).hexdigest(),'expected_field_inventories':metrics,'expected_nonwhitespace_chars':sum(not c.isspace() for c in text)})
    a.manifest.write_text(json.dumps({'schema':'independent-new-structured-v1','scope':'Frozen original source inventories prior to application mount; independent text field parsers and index location checks, not semantic engineering approval. Raw byte archive separate.','oracle_script_sha256':sha(Path(__file__)),'sources':out},indent=2,ensure_ascii=False)+'\n')
def run(a):
    from tools.run_successor_operation import one
    manifest=json.loads(a.manifest.read_text());assert sha(Path(__file__))==manifest['oracle_script_sha256']
    a.work.mkdir();results=[]
    for r in manifest['sources']:
        p=a.corpus/r['file'];assert sha(p)==r['sha256']
        text,_=source_text(p);expected=inventories(text,r['extension'])
        assert {k:summary(v) for k,v in expected.items()}==r['expected_field_inventories']
        op=one(r,a.corpus,a.work,'pdfium');metrics={};index=None
        if op.get('independent_restore_exact'):
            project=next(x for x in a.work.glob('project_'+r['sha256'][:12]+'_*') if not x.name.endswith('__original'))
            with sqlite3.connect(next(project.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as c:
                assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
                observed=''.join(x[0] or '' for x in c.execute('select text_content from pdf_pages order by page_no'))
                try:actual=inventories(observed,r['extension'])
                except Exception:actual={'source_lines':dict(enumerate(observed.splitlines(keepends=True)))}
                metrics={k:compare(v,actual.get(k,{})) for k,v in expected.items()}
                index=index_coverage(text,list(c.execute('select heading_title,text from doc_blocks')))
        results.append({'file':r['file'],'extension':r['extension'],'source_sha256':r['sha256'],'operation':op,'metrics':metrics,'index_coverage':index})
        print(r['file'],op['operation'],{k:(q['correct'],q['expected'],q['precision_pct']) for k,q in metrics.items()}, None if index is None else (index['correct_position_covered'],index['expected_nonwhitespace_characters'],index['exact_blocks'],index['emitted_blocks']),flush=True)
        a.output.write_text(json.dumps({'frozen_manifest_sha256':sha(a.manifest),'results':results},indent=2,ensure_ascii=False)+'\n')
def main():
    p=argparse.ArgumentParser();p.add_argument('phase',choices=('freeze','run'));p.add_argument('--corpus',type=Path,required=True);p.add_argument('--manifest',type=Path,required=True);p.add_argument('--acquisitions',type=Path);p.add_argument('--work',type=Path);p.add_argument('--output',type=Path);a=p.parse_args()
    (freeze if a.phase=='freeze' else run)(a)
if __name__=='__main__':main()
