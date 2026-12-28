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
def score_delimited(a):
    """Complete native row/cell and physical source-span scoring.

    Unlike reparsing stored page text with an assumed delimiter, this compares
    the *actual* native reader records persisted by application intake to a
    publisher-declared, independently frozen, complete literal row oracle.
    """
    from tools.run_successor_operation import qualification_batch_inputs
    from src.engine.extractors.structured_source import RECORD_TYPE,validate_chunks
    matrix=json.loads((Path(__file__).resolve().parents[1]/"benchmark/manifests/PUBLIC_CORPUS_ACCURACY_SCORECARD.json").read_text())["general_qualification"]["qualification_matrix_v2"]
    manifest=json.loads(a.manifest.read_text())
    inputs=qualification_batch_inputs(manifest,a.corpus,matrix)
    operations={x["file"]:x for x in json.loads((a.work/"operation-results.json").read_text())}
    result=[]
    def rows_by_id(rows):
        out={}
        for item in rows:
            n=item["row"]
            if n in out:raise ValueError("Duplicate native row identity")
            out[n]=(item["line_start"],item["line_end"],item["cells"])
        return out
    def cells_by_id(rows):
        return {(n,i+1):(start,end,value) for n,(start,end,values) in rows.items() for i,value in enumerate(values)}
    for x in inputs:
        path=a.corpus/x["file"];expected=json.loads((a.corpus/x["oracle_file"]).read_text())
        assert expected["source_sha256"]==x["sha256"] and sha(path)==x["sha256"]
        assert expected["authored_delimiter"] in (",",";","\t","|")
        e=rows_by_id(expected["expected_rows"]);ec=cells_by_id(e)
        assert len(ec)==expected["expected_cell_count"]
        op=operations[x["file"]];actual=[];index=None;raw_exact=False;selected=None;status=None
        assert op["expected_sha256"]==x["sha256"]
        if op.get("independent_restore_exact") and op.get("archive_exact"):
            project=next(p for p in a.work.glob("project_"+x["sha256"][:12]+"_*") if not p.name.endswith("__original"))
            with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as c:
                assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
                version=c.execute("select file_version_id from file_versions where sha256=?",(x["sha256"],)).fetchone()[0]
                run=c.execute("select run_id,status,diagnostics_json from extraction_runs where file_version_id=? order by rowid desc limit 1",(version,)).fetchone()
                status=run[1];meta=json.loads(run[2] or "{}")
                selected=meta.get("delimiter")
                if status in ("SUCCESS","PARTIAL"):
                    receipts=[]
                    for ordinal,native_id,typ,raw,digest in c.execute("select ordinal,native_or_derivative_id,record_type,raw_json,derivative_sha256 from native_reader_records where run_id=? and file_version_id=? and record_type=? order by ordinal",(run[0],version,RECORD_TYPE)):
                        assert native_id==f"literal-source:{ordinal}"
                        payload=json.loads(raw)
                        receipts.append({"type":"native_reader_record","data":{"ordinal":ordinal,"record_type":typ,"raw":payload,"derivative_sha256":digest}})
                        actual.extend(payload["items"])
                    validate_chunks(receipts,meta["structured_literal_source"],x["sha256"])
                    raw_text=path.read_bytes().decode(expected["encoding"])
                    stored=c.execute("select text_content from pdf_pages where file_version_id=? order by page_no",(version,)).fetchall()
                    raw_exact="".join(t[0] for t in stored)==raw_text
                    index=index_coverage(raw_text,list(c.execute("select heading_title,text from doc_blocks")))
        ar=rows_by_id(actual);ac=cells_by_id(ar)
        row_score=compare(e,ar);cell_score=compare(ec,ac)
        matched=(status=="SUCCESS" and raw_exact and selected==expected["authored_delimiter"] and
                 row_score["recall_pct"]==row_score["precision_pct"]==100 and
                 cell_score["recall_pct"]==cell_score["precision_pct"]==100 and
                 index is not None and index["recall_pct"]==index["block_precision_pct"]==100)
        result.append({"file":x["file"],"source_sha256":x["sha256"],"oracle_sha256":x["oracle_sha256"],
                       "source_scope":x["oracle_scope"],"operation":op,"native_row_score":row_score,"native_cell_score":cell_score,
                       "expected_delimiter":expected["authored_delimiter"],"observed_delimiter":selected,
                       "raw_text_exact":raw_exact,"index_coverage":index,"complete_literal_scope_matches":matched,
                       "final_qualification":False})
        print(x["file"],status,selected,cell_score["correct"],cell_score["expected"],cell_score["observed"],"full",matched,flush=True)
    a.output.write_text(json.dumps({"schema":"native-delimited-complete-scope-v1","frozen_manifest_sha256":sha(a.manifest),"purpose":manifest["purpose"],"results":result},indent=2,ensure_ascii=False)+"\n")

def score_xml(a):
    """Score actual persisted literal XML against a frozen independent DOM oracle."""
    from tools.run_successor_operation import qualification_batch_inputs
    from src.engine.extractors.structured_source import RECORD_TYPE,validate_chunks
    matrix=json.loads((Path(__file__).resolve().parents[1]/"benchmark/manifests/PUBLIC_CORPUS_ACCURACY_SCORECARD.json").read_text())["general_qualification"]["qualification_matrix_v2"]
    manifest=json.loads(a.manifest.read_text())
    inputs=qualification_batch_inputs(manifest,a.corpus,matrix)
    operations={x["file"]:x for x in json.loads((a.work/"operation-results.json").read_text())}
    out=[]
    def fields(rows):
        r={k:{} for k in ("element_tag","attribute","namespace_declaration","text","tail")}
        for item in rows:
            path=tuple(item["path"])
            assert path not in r["element_tag"]
            r["element_tag"][path]=item["tag"]
            for i,at in enumerate(item["attributes"]):r["attribute"][(path,i)]=at
            for i,ns in enumerate(item["namespaces"]):r["namespace_declaration"][(path,i)]=ns
            for k in ("text","tail"):
                if item[k] is not None:r[k][path]=item[k]
        return r
    for x in inputs:
        p=a.corpus/x["file"];truth=json.loads((a.corpus/x["oracle_file"]).read_text())
        assert truth["source_sha256"]==x["sha256"]==sha(p)
        expected=truth["expected_elements"];op=operations[x["file"]]
        assert op["expected_sha256"]==x["sha256"]
        raw=p.read_bytes();text=raw[truth["bom_bytes"]:].decode(truth["encoding"])
        assert hashlib.sha256(text.encode()).hexdigest()==truth["source_text_sha256"]
        actual=[];status=None;encoding=None;bom=None;index=None;raw_exact=False
        if op.get("independent_restore_exact") and op.get("archive_exact"):
            project=next(q for q in a.work.glob("project_"+x["sha256"][:12]+"_*") if not q.name.endswith("__original"))
            with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as c:
                assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
                version=c.execute("select file_version_id from file_versions where sha256=?",(x["sha256"],)).fetchone()[0]
                run=c.execute("select run_id,status,diagnostics_json,extractor_id,extractor_version from extraction_runs where file_version_id=? order by rowid desc limit 1",(version,)).fetchone()
                assert tuple(run[3:])==("xml-extractor-v1","1.0.2")
                status=run[1];meta=json.loads(run[2] or "{}")
                encoding=meta.get("encoding");bom=meta.get("bom_bytes")
                if status in ("SUCCESS","PARTIAL"):
                    receipts=[]
                    for ordinal,native_id,typ,payload_json,digest in c.execute("select ordinal,native_or_derivative_id,record_type,raw_json,derivative_sha256 from native_reader_records where run_id=? and file_version_id=? and record_type=? order by ordinal",(run[0],version,RECORD_TYPE)):
                        assert native_id==f"literal-source:{ordinal}"
                        payload=json.loads(payload_json)
                        receipts.append({"type":"native_reader_record","data":{"ordinal":ordinal,"record_type":typ,"raw":payload,"derivative_sha256":digest}})
                        actual.extend(payload["items"])
                    validate_chunks(receipts,meta["structured_literal_source"],x["sha256"])
                    raw_exact="".join(row[0] for row in c.execute("select text_content from pdf_pages where file_version_id=? order by page_no",(version,)))==text
                    index=index_coverage(text,list(c.execute("select heading_title,text from doc_blocks")))
        er={tuple(row["path"]):row for row in expected};ar={tuple(row["path"]):row for row in actual}
        assert len(er)==len(expected) and len(ar)==len(actual)
        efield=fields(expected);afield=fields(actual)
        fs={k:compare(efield[k],afield[k]) for k in efield}
        elem=compare(er,ar)
        matched=status=="SUCCESS" and raw_exact and encoding==truth["encoding"] and bom==truth["bom_bytes"] and elem["expected"]==elem["observed"]==elem["correct"] and all(v["expected"]==v["observed"]==v["correct"] for v in fs.values()) and index is not None and index["recall_pct"]==index["block_precision_pct"]==100
        out.append({"file":x["file"],"source_sha256":x["sha256"],"oracle_sha256":x["oracle_sha256"],"source_scope":x["oracle_scope"],"operation":op,"native_element_score":elem,"native_field_scores":fs,"expected_encoding":truth["encoding"],"observed_encoding":encoding,"expected_bom_bytes":truth["bom_bytes"],"observed_bom_bytes":bom,"raw_text_exact":raw_exact,"index_coverage":index,"complete_literal_scope_matches":matched,"final_qualification":False})
        print(x["file"],status,elem["correct"],elem["expected"],sum(v["correct"] for v in fs.values()),sum(v["expected"] for v in fs.values()),matched,flush=True)
    a.output.write_text(json.dumps({"schema":"native-xml-complete-scope-v1","frozen_manifest_sha256":sha(a.manifest),"purpose":manifest["purpose"],"results":out},indent=2,ensure_ascii=False)+"\n")

def main():
    p=argparse.ArgumentParser();p.add_argument('phase',choices=('freeze','run','score-delimited','score-xml'));p.add_argument('--corpus',type=Path,required=True);p.add_argument('--manifest',type=Path,required=True);p.add_argument('--acquisitions',type=Path);p.add_argument('--work',type=Path);p.add_argument('--output',type=Path);a=p.parse_args()
    ({'freeze':freeze,'run':run,'score-delimited':score_delimited,'score-xml':score_xml}[a.phase])(a)
if __name__=='__main__':main()
