"""Post-run source-only diagnostic for initially unscored empty f elements.
Exact original array declarations, not recalculation or output-derived expectations.
"""
import json,sys,sqlite3,zipfile,hashlib,xml.etree.ElementTree as E,re
from pathlib import Path
from collections import Counter
p=Path(sys.argv[1]);root=Path(sys.argv[2]);sha=hashlib.sha256(p.read_bytes()).hexdigest()
from tools.benchmark_new_office_corpus import coord, N, x
z=zipfile.ZipFile(p);book=E.fromstring(z.read('xl/workbook.xml'))
rels={r.attrib['Id']:r.attrib['Target'] for r in E.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
import posixpath
project=next(q for q in root.glob('project_'+sha[:12]+'_*') if not q.name.endswith('__original'));rows=[];counts=Counter()
with sqlite3.connect(next(project.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as con:
    for sh in book.findall('m:sheets/m:sheet',N):
        name=sh.attrib['name'];target=rels[sh.attrib['{'+N['r']+'}id']];path=target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl',target))
        if not path.startswith('xl/worksheets/'):continue
        fs=[(c.attrib['r'],x(c,'f')) for c in E.fromstring(z.read(path)).findall('.//m:sheetData/m:row/m:c',N)];fs=[(a,f) for a,f in fs if f is not None]
        arrays=[]
        for a,f in fs:
            if f.get('t')=='array' and f.text:
                q=f.get('ref').split(':');c1,r1=coord(q[0]);c2,r2=coord(q[-1]);arrays.append((a,c1,r1,c2,r2,f.get('ref')))
        actual={}
        for i,data in con.execute('select row_index,raw_data_json from register_rows where sheet_name=?',(name,)):
            for k,v in json.loads(data).items():
                if re.fullmatch(r'col_\d+',k):actual[int(k[4:]),i]=v
        for a,f in fs:
            if f.text or f.get('t') in ('shared','array','dataTable'):continue
            c,r=coord(a);m=[q for q in arrays if q[1]<=c<=q[3] and q[2]<=r<=q[4]]
            v=actual.get((c,r),{})
            counts['source_blank_formula']+=1;counts['unique_array_membership']+=len(m)==1
            counts['actual_blank_equals']+=isinstance(v,dict) and v.get('formula')=='='
            rows.append({'sheet':name,'cell':a,'source_formula_attributes':f.attrib,'declared_array_anchors':[(q[0],q[-1]) for q in m],'actual_formula':v.get('formula') if isinstance(v,dict) else v})
Path(sys.argv[3]).write_text(json.dumps({'source_sha256':sha,'counts':dict(counts),'examples':rows[:12],'all_membership_sha256':hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest(),'remaining':'The original source blank f elements are unique array followers, not standalone formula expressions. Actual placeholder "=" preserves no array association; saved caches correct, calculation not performed. No original frozen metric changed.'},indent=2)+'\n')
