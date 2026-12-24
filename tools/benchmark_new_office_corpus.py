"""Independent OOXML and legacy cached-value source oracle, then project restore verification. No Office macros executed and no cached values recalculated."""
import argparse,hashlib,json,math,posixpath,re,zipfile,sqlite3,sys
from datetime import date,datetime,time as clocktime
from pathlib import Path
from collections import Counter
import xml.etree.ElementTree as E
N = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main', 'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}

def x(root, tag):
    return root.find('m:' + tag, N)

def text(e):
    return ''.join((t.text or '' for t in e.findall('.//m:t', N))) if e is not None else ''

def col(n):
    s = ''
    while n:
        n, a = divmod(n - 1, 26)
        s = chr(65 + a) + s
    return s

def eq(src, typ, val, epoch1904=False):
    """Compare source XML literals, including equivalent ISO date/time values."""
    if src is None:
        return val is None
    if typ == 'b':
        return type(val) is bool and val == (src == '1')
    if typ in ('s', 'str', 'inlineStr', 'e', 'd'):
        return str(val) == src
    if isinstance(val, (int, float)) and (not isinstance(val, bool)):
        try:
            return math.isclose(float(src), float(val), rel_tol=1e-12, abs_tol=1e-12)
        except ValueError:
            return False
    if isinstance(val, str) and typ == 'n':
        try:
            serial = float(src)
            if re.fullmatch('\\d{4}-\\d\\d-\\d\\d(?:T.*)?', val):
                dt = datetime.fromisoformat(val)
                origin = datetime(1904, 1, 1) if epoch1904 else datetime(1899, 12, 31)
                actual = (dt - origin).total_seconds() / 86400
                if not epoch1904 and dt >= datetime(1900, 3, 1):
                    actual += 1
                return math.isclose(serial, actual, rel_tol=0, abs_tol=1e-08)
            if re.fullmatch('\\d\\d:\\d\\d:\\d\\d(?:\\.\\d+)?', val):
                t = clocktime.fromisoformat(val)
                return math.isclose(serial, (t.hour * 3600 + t.minute * 60 + t.second + t.microsecond / 1000000.0) / 86400, rel_tol=0, abs_tol=1e-08)
        except (ValueError, OverflowError):
            pass
    return str(val) == src

def workbook(p):
    expected = {}
    with zipfile.ZipFile(p) as z:
        book = E.fromstring(z.read('xl/workbook.xml'))
        pr = x(book, 'workbookPr')
        epoch1904 = pr is not None and pr.attrib.get('date1904') in ('1', 'true')
        rels = {r.attrib['Id']: r.attrib['Target'] for r in E.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        ss = []
        if 'xl/sharedStrings.xml' in z.namelist():
            ss = [text(si) for si in E.fromstring(z.read('xl/sharedStrings.xml'))]
        for sh in book.findall('m:sheets/m:sheet', N):
            name = sh.attrib['name']
            target = rels[sh.attrib['{' + N['r'] + '}id']]
            path = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl', target))
            if not path.startswith('xl/worksheets/'):
                continue
            for cell in E.fromstring(z.read(path)).findall('.//m:sheetData/m:row/m:c', N):
                f = x(cell, 'f')
                v = x(cell, 'v')
                t = cell.attrib.get('t', 'n')
                raw = v.text if v is not None else None
                if t == 's' and raw is not None:
                    raw = ss[int(raw)]
                elif t == 'inlineStr':
                    raw = text(x(cell, 'is'))
                if f is None and (raw is None or raw == ''):
                    continue
                expected[name, cell.attrib['r']] = (t, raw, None if f is None else f.text, None if f is None else f.attrib)
    return expected,epoch1904
def cnum(s):
    n = 0
    for c in s.upper():
        n = n * 26 + ord(c) - 64
    return n

def cstr(n):
    if not 1 <= n <= 16384:
        raise ValueError('out of bounds column')
    s = ''
    while n:
        n, k = divmod(n - 1, 26)
        s = chr(65 + k) + s
    return s

def coord(s):
    m = re.fullmatch('([A-Z]+)(\\d+)', s)
    return (cnum(m[1]), int(m[2]))
# Preserve quoted strings, quoted sheet names and structured-reference tokens.
# Translate only actual A1-style references relative to the shared-formula anchor.
# Scope: these two publisher workbooks, not a general Excel formula evaluator.
tokens = re.compile('("(?:[^"]|"")*"|\\\'(?:[^\\\']|\\\'\\\')*\\\'|\\[[^\\]]*\\])|(?<![A-Za-z0-9_.])(?:(\\$?[A-Za-z]{1,3}\\$?[1-9]\\d*)(?![A-Za-z0-9_.(!])|(\\$?[A-Za-z]{1,3}):(\\$?[A-Za-z]{1,3})(?![A-Za-z0-9_.!])|(\\$?[1-9]\\d*):(\\$?[1-9]\\d*)(?![A-Za-z0-9_.!]))')

def shift(formula, origin, target):
    oc, orr = coord(origin)
    tc, tr = coord(target)
    dc = tc - oc
    dr = tr - orr

    def column(x):
        return x if x.startswith('$') else cstr(cnum(x) + dc)

    def row(x):
        if x.startswith('$'):
            return x
        n = int(x) + dr
        if not 1 <= n <= 1048576:
            raise ValueError('out of bounds row')
        return str(n)

    def trn(m):
        if m[1]:
            return m[1]
        if m[2]:
            a, b = re.fullmatch('(\\$?[A-Za-z]{1,3})(\\$?[1-9]\\d*)', m[2]).groups()
            if cnum(a.lstrip('$')) > 16384 or int(b.lstrip('$')) > 1048576:
                return m[2]
            return column(a) + row(b)
        if m[3]:
            if max((cnum(m[i].lstrip('$')) for i in (3, 4))) > 16384:
                return m[0]
            return column(m[3]) + ':' + column(m[4])
        if max((int(m[i].lstrip('$')) for i in (5, 6))) > 1048576:
            return m[0]
        return row(m[5]) + ':' + row(m[6])
    return '=' + tokens.sub(trn, formula)

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'

def tag(ns, n):
    return '{' + ns + '}' + n

def wt(node):
    result = ''
    for run in node.iter(tag(W, 'r')):
        for t in run:
            if t.tag == tag(W, 't'):
                result += t.text or ''
            elif t.tag == tag(W, 'tab'):
                result += '\t'
            elif t.tag == tag(W, 'noBreakHyphen'):
                result += '-'
            elif t.tag == tag(W, 'cr') or (t.tag == tag(W, 'br') and t.attrib.get(tag(W, 'type'), 'textWrapping') == 'textWrapping'):
                result += '\n'
    return result

def word_source(p):
    expected = {}
    parts = {}
    with zipfile.ZipFile(p) as z:
        body = E.fromstring(z.read('word/document.xml')).find(tag(W, 'body'))

        def blocks(node):
            for x in node:
                if x.tag in (tag(W, 'sdt'), tag(W, 'sdtContent'), tag(W, 'customXml')):
                    yield from blocks(x)
                else:
                    yield x
        pnum = tnum = 0
        for c in blocks(body):
            if c.tag == tag(W, 'p'):
                pnum += 1
                txt = wt(c)
                if txt.strip():
                    expected[f'Paragraph {pnum}'] = txt
            elif c.tag == tag(W, 'tbl'):
                tnum += 1
                for n, row in enumerate(c.findall(tag(W, 'tr')), 1):
                    cells = []
                    for j, cell in enumerate(row.findall(tag(W, 'tc')), 1):
                        cells.append(f'Cell {j}: ' + '\n'.join((wt(para) for para in cell.iter(tag(W, 'p')))))
                    expected[f'Table {tnum}, row {n}'] = '\n'.join(cells)
        rels = E.fromstring(z.read('word/_rels/document.xml.rels'))
        seen = set()
        for rel in rels:
            typ = rel.attrib['Type'].split('/')[-1]
            if typ not in ('header', 'footer') or rel.attrib.get('TargetMode') == 'External':
                continue
            target = rel.attrib['Target']
            part = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('word', target))
            if part in seen:
                continue
            seen.add(part)
            for i, para in enumerate(E.fromstring(z.read(part)).iter(tag(W, 'p')), 1):
                txt = wt(para)
                if txt.strip():
                    expected[f'{typ.title()} /{part}, paragraph {i}'] = txt
        for name in z.namelist():
            if name in ('word/footnotes.xml', 'word/endnotes.xml', 'word/comments.xml'):
                txt = wt(E.fromstring(z.read(name)))
                parts[name] = {'characters': len(txt), 'not_in_primary_location_denominator': True}
    return expected,parts
def draw_text(n):
    return '\n'.join((''.join((t.text or '' if t.tag == tag(A, 't') else '\x0b' for t in p.iter() if t.tag in (tag(A, 't'), tag(A, 'br')))) for p in n.findall('.//' + tag(A, 'p'))))

def ppt_source(p):
    expected = {}
    notes = {}
    with zipfile.ZipFile(p) as z:
        pres = E.fromstring(z.read('ppt/presentation.xml'))
        rels = {r.attrib['Id']: r.attrib['Target'] for r in E.fromstring(z.read('ppt/_rels/presentation.xml.rels'))}
        for n, sl in enumerate(pres.find(tag(P, 'sldIdLst')), 1):
            target = rels[sl.attrib[tag(R, 'id')]]
            path = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('ppt', target))
            tree = E.fromstring(z.read(path))
            for shape in tree.iter(tag(P, 'sp')):
                idnode = shape.find('.//' + tag(P, 'cNvPr'))
                body = shape.find(tag(P, 'txBody'))
                if idnode is None or body is None:
                    continue
                txt = draw_text(body)
                if txt.strip():
                    expected[n, int(idnode.attrib['id']), 'text', 0] = txt
            for gf in tree.iter(tag(P, 'graphicFrame')):
                idnode = gf.find('.//' + tag(P, 'cNvPr'))
                tbl = gf.find('.//' + tag(A, 'tbl'))
                if tbl is None or idnode is None:
                    continue
                for rn, row in enumerate(tbl.findall(tag(A, 'tr')), 1):
                    expected[n, int(idnode.attrib['id']), 'table_row', rn] = [draw_text(c) for c in row.findall(tag(A, 'tc'))]
            relpath = posixpath.join(posixpath.dirname(path), '_rels', posixpath.basename(path) + '.rels')
            if relpath in z.namelist():
                for rel in E.fromstring(z.read(relpath)):
                    if not rel.attrib['Type'].endswith('/notesSlide'):
                        continue
                    target = rel.attrib['Target']
                    np = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
                    for sp in E.fromstring(z.read(np)).iter(tag(P, 'sp')):
                        ph = sp.find('.//' + tag(P, 'ph'))
                        body = sp.find(tag(P, 'txBody'))
                        if ph is not None and ph.attrib.get('type') == 'body' and (body is not None):
                            txt = draw_text(body).strip()
                            if txt:
                                notes[n] = txt
    return expected,notes

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def encode(v):return json.dumps(v,sort_keys=True,ensure_ascii=False,default=str,separators=(',',':')).encode()
def inv(x):
    return {'expected':len(x),'sha256':hashlib.sha256(encode(sorted(x.items(),key=lambda k:encode(k[0])))).hexdigest()}
def metrics(exp,act,eqfun=lambda a,b:a==b):
    common=exp.keys()&act.keys();wrong=[k for k in common if not eqfun(exp[k],act[k])];n=len(common)-len(wrong)
    return {'expected':len(exp),'observed':len(act),'correct':n,'missing':len(exp.keys()-act.keys()),'unexpected':len(act.keys()-exp.keys()),'wrong':len(wrong),'recall_pct':100*n/len(exp) if exp else None,'precision_pct':100*n/len(act) if act else None,'mismatch_locations':sorted(map(str,wrong))[:20]}

def office_oracle(p):
    e=p.suffix.lower()
    if e in ('.xlsx','.xlsm'):
        cells,epoch=workbook(p);values={};caches={};forms={};unscored=[]
        for key,(typ,raw,ft,attrs) in cells.items():
            if attrs is None:values[key]=(typ,raw)
            else:
                caches[key]=(typ,raw)
                if ft and attrs.get('t') not in ('array','dataTable'):forms[key]='='+ft
                elif attrs.get('t')=='array' and ft:forms[key]={'kind':'ArrayFormula','attributes':{'ref':attrs['ref'],'text':'='+ft}}
                elif attrs.get('t')=='shared':
                    anchors=[(k[1],a[2]) for k,a in cells.items() if k[0]==key[0] and a[3] and a[3].get('t')=='shared' and a[3].get('si')==attrs.get('si') and a[2]]
                    if len(anchors)==1:
                        try:forms[key]=shift(anchors[0][1],anchors[0][0],key[1])
                        except (ValueError,TypeError):unscored.append(str(key))
                    else:unscored.append(str(key))
                else:unscored.append(str(key))
        return {'coordinates':{k:True for k in cells},'saved_scalar_values':values,'formula_cache':caches,'formula_expression':forms},{'epoch1904':epoch,'unscored_formula_locations':unscored,'formula_source_count':len(caches),'visual_chart_and_hidden_layout_unscored':True}
    if e=='.docx':
        x,parts=word_source(p);return {'logical_locations':x},{'other_parts':parts,'visual_content_unscored':True}
    if e=='.pptx':
        x,n=ppt_source(p);return {'shape_table_text':x,'speaker_notes':n},{'chart_visual_content_unscored':True}
    if e=='.xls':
        from python_calamine import CalamineWorkbook
        d={};wb=CalamineWorkbook.from_path(str(p))
        for name in wb.sheet_names:
            for i,row in enumerate(wb.get_sheet_by_name(name).to_python(skip_empty_area=False),1):
                for j,v in enumerate(row):
                    if v is not None and v!='':d[name,i,j]=v
        return {'legacy_saved_cells':d},{'formula_vs_cache_unscored':True,'reader':'python-calamine independent'}
    # Legacy binary visual text needs a trustworthy live-story/slide oracle.
    # Container presence and raw strings are not accepted as source truth.
    import olefile
    with olefile.OleFileIO(str(p)) as f:
        streams={'/'.join(n):f.get_size(n) for n in f.listdir(streams=True,storages=False)}
    return {},{'native_stream_inventory':streams,'oracle_hold':'No independent live-story/slide text oracle currently available; operation/archive only; no accuracy percentage.'}

def compare_restored(p,exp,meta,c):
    e=p.suffix.lower();result={}
    if e in ('.xlsx','.xlsm','.xls'):
        cells={}
        for name,i,data in c.execute('select sheet_name,row_index,raw_data_json from register_rows'):
            val=json.loads(data)
            if e=='.xls':val=val.get('original_cached_cells',val)
            for k,v in val.items():
                if not re.fullmatch(r'col_\d+',k):continue
                j=int(k.split('_')[1]);cells[(name,i,j) if e=='.xls' else (name,col(j)+str(i))]=v
        if e=='.xls':
            actual={k:v.get('saved_value') if isinstance(v,dict) else v for k,v in cells.items()}
            def same(a,b):
                if isinstance(a,date) and not isinstance(a,datetime) and isinstance(b,(int,float)):
                    return math.isclose(float(b),(a-date(1899,12,30)).days-(a<date(1900,3,1)),abs_tol=1e-10)
                return math.isclose(a,b,abs_tol=1e-12,rel_tol=1e-12) if type(a) in (float,int) and type(b) in (float,int) else a==b
            return {'legacy_saved_cells':metrics(exp['legacy_saved_cells'],actual,same)}
        scalars={k:v for k,v in cells.items() if not isinstance(v,dict) or 'formula' not in v}
        caches={k:v.get('cached_value') for k,v in cells.items() if isinstance(v,dict) and 'formula' in v}
        forms={k:v['formula'] for k,v in cells.items() if isinstance(v,dict) and 'formula' in v}
        q=lambda a,b:eq(a[1],a[0],b,meta['epoch1904'])
        return {'coordinates':metrics(exp['coordinates'],{k:True for k in cells}),'saved_scalar_values':metrics(exp['saved_scalar_values'],scalars,q),'formula_cache':metrics(exp['formula_cache'],caches,q),'formula_expression':metrics(exp['formula_expression'],forms)}
    if e=='.docx':
        actual={}
        for text,raw in c.execute('select text_content,metadata_json from pdf_pages'):
            d=json.loads(raw or '{}');key=d.get('location')
            if key is not None:actual[key]=text
        return {'logical_locations':metrics(exp['logical_locations'],actual)}
    if e=='.pptx':
        act={};notes={}
        for n,raw in c.execute('select page_no,metadata_json from pdf_pages'):
            for l in json.loads(raw or '{}').get('logical_regions',[]):
                if l['kind']=='speaker_notes':notes[n]=l['text'];continue
                act[n,l['shape_id'],l['kind'],l.get('row',0)]=l.get('cells',l.get('text'))
        return {'shape_table_text':metrics(exp['shape_table_text'],act),'speaker_notes':metrics(exp['speaker_notes'],notes)}
    return {}

def main():
    a=argparse.ArgumentParser();a.add_argument('phase',choices=('freeze','run'));a.add_argument('--corpus',type=Path,required=True);a.add_argument('--manifest',type=Path,required=True);a.add_argument('--work',type=Path);a.add_argument('--output',type=Path);q=a.parse_args()
    if q.phase=='freeze':
        source=json.loads(Path('benchmark/manifests/NEW_CORPUS_ACQUISITIONS.json').read_text())['office_acquired_not_measured']
        result=[]
        for x in source:
            p=q.corpus/x['file'];assert sha(p)==x['sha256'] and p.stat().st_size==x['bytes'];exp,meta=office_oracle(p)
            result.append({**x,'oracle':{k:inv(v) for k,v in exp.items()},'scope':meta})
            print('FROZEN',p.name,{k:len(v) for k,v in exp.items()},flush=True)
        q.manifest.write_text(json.dumps({'schema':'independent-office-v1','oracle_script_sha256':sha(Path(__file__)),'sources':result},indent=2,ensure_ascii=False)+'\n');return
    from tools.run_successor_operation import one
    frozen=json.loads(q.manifest.read_text());assert frozen['oracle_script_sha256']==sha(Path(__file__));q.work.mkdir();result=[]
    for x in frozen['sources']:
        p=q.corpus/x['file'];assert sha(p)==x['sha256'];exp,meta=office_oracle(p);assert {k:inv(v) for k,v in exp.items()}==x['oracle']
        op=one(x,q.corpus,q.work,'pdfium');scores={}
        if op.get('independent_restore_exact'):
            project=next(k for k in q.work.glob('project_'+x['sha256'][:12]+'_*') if not k.name.endswith('__original'))
            with sqlite3.connect(next(project.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as c:
                assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
                scores=compare_restored(p,exp,meta,c)
        result.append({'file':p.name,'extension':p.suffix,'scope':meta,'operation':op,'metrics':scores})
        q.output.write_text(json.dumps({'manifest_sha256':sha(q.manifest),'results':result},indent=2,ensure_ascii=False)+'\n')
        print(p.name,op['operation'],{k:(v['correct'],v['expected'],v['observed']) for k,v in scores.items()},flush=True)
if __name__=='__main__':main()
