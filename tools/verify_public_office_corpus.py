"""Pinned public Office extraction audit. No runtime dependency or private data.

Independent XML, source-position and shared-formula translation checks. Calamine
is a test-only independent reader for legacy XLS saved values. Unsupported
visual content, legacy formula/cache distinction and typed dates remain holds.
"""
import argparse
import hashlib
import io
import sys
import urllib.request
import urllib.error
from datetime import date, datetime, time as clocktime
from pathlib import Path
from collections import Counter
import json
import math
import posixpath
import re
import time
import xml.etree.ElementTree as E
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.engine.extractors.word_extractor import WordExtractor
from src.engine.extractors.pptx_extractor import PPTXExtractor
from src.engine.extractors.excel_extractor import ExcelExtractor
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

def probe(p):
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
    stamp = time.monotonic()
    result = ExcelExtractor().extract(str(p))
    seconds = time.monotonic() - stamp
    actual = {}
    for r in result.records:
        if r['type'] != 'register_row':
            continue
        d = r['data']
        row = d['row_index']
        for k, v in d['content'].items():
            a = col(int(k.split('_')[1])) + str(row)
            actual[d['sheet_name'], a] = v
    counts = Counter()
    errors = []
    for key, (typ, raw, ft, fattrs) in expected.items():
        if key not in actual:
            counts['missing_coordinates'] += 1
            if len(errors) < 10:
                errors.append([*key, 'missing'])
            continue
        a = actual[key]
        if fattrs is not None:
            counts['formula_cells'] += 1
            if not isinstance(a, dict) or 'formula' not in a:
                counts['formula_missing'] += 1
                continue
            if ft is not None and fattrs.get('t') not in ('array', 'dataTable'):
                counts['literal_formula_checked'] += 1
                if a['formula'] == '=' + ft:
                    counts['literal_formula_match'] += 1
                elif len(errors) < 10:
                    errors.append([*key, 'formula difference', ft, a['formula']])
            else:
                counts['formula_expansion_or_special_unverified'] += 1
            if a.get('status') == 'CACHE_UNVERIFIED':
                counts['cache_labeled_unverified'] += 1
            val = a.get('cached_value')
            counts['cache_checked'] += 1
            if eq(raw, typ, val, epoch1904):
                counts['cache_match'] += 1
            elif isinstance(val, str) and typ == 'n' and re.fullmatch('\\d{4}-\\d\\d-\\d\\d(?:T.*)?|\\d\\d:\\d\\d:\\d\\d(?:\\.\\d+)?', val):
                counts['cache_date_or_time_unverified'] += 1
            elif len(errors) < 10:
                errors.append([*key, 'cache difference', raw, val])
        else:
            counts['value_checked'] += 1
            # A source cell with no f element can still be the saved result
            # of an authored array declaration. Compare the same stored value
            # without stripping its newly retained unverified cache status.
            if isinstance(a,dict) and a.get('status')=='CACHE_UNVERIFIED':
                membership=a.get('array_formula_membership') or {}
                if membership.get('status')=='ARRAY_FORMULA_FOLLOWER' and membership.get('source_formula_present') is False:
                    a=a.get('cached_value')
                    counts['cache_only_array_values_checked'] += 1
            if eq(raw, typ, a, epoch1904):
                counts['value_match'] += 1
            elif isinstance(a, str) and typ == 'n' and re.fullmatch('\\d{4}-\\d\\d-\\d\\d(?:T.*)?|\\d\\d:\\d\\d:\\d\\d(?:\\.\\d+)?', a):
                counts['value_date_or_time_unverified'] += 1
            elif len(errors) < 10:
                errors.append([*key, 'value difference', raw, a])
    return {'file': p.name, 'success': result.success, 'expected_coordinates': len(expected), 'actual_coordinates': len(actual), 'matched_coordinates': len(expected.keys() & actual.keys()), 'extra_coordinates': len(actual.keys() - expected.keys()), 'seconds': round(seconds, 2), 'checks': dict(counts), 'mismatch_locations': [x[:3] for x in errors], 'holds': result.metadata.get('coverage_holds')}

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

def shared_probe(p):
    result = ExcelExtractor().extract(str(p))
    actual = {}
    for rec in result.records:
        if rec['type'] != 'register_row':
            continue
        d = rec['data']
        for k, v in d['content'].items():
            if isinstance(v, dict) and 'formula' in v:
                actual[d['sheet_name'], cstr(int(k.split('_')[1])) + str(d['row_index'])] = v['formula']
    count = Counter()
    mismatches = []
    with zipfile.ZipFile(p) as z:
        wb = E.fromstring(z.read('xl/workbook.xml'))
        rels = {r.attrib['Id']: r.attrib['Target'] for r in E.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        for sh in wb.findall('m:sheets/m:sheet', N):
            name = sh.attrib['name']
            target = rels[sh.attrib['{' + N['r'] + '}id']]
            path = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl', target))
            if not path.startswith('xl/worksheets/'):
                continue
            fs = [(c.attrib['r'], c.find('m:f', N)) for c in E.fromstring(z.read(path)).findall('.//m:sheetData/m:row/m:c', N)]
            fs = [(a, f) for a, f in fs if f is not None]
            anchors = {f.attrib['si']: (a, f.text) for a, f in fs if f.attrib.get('t') == 'shared' and f.text}
            for a, f in fs:
                typ = f.attrib.get('t')
                act = actual.get((name, a))
                if typ == 'shared' and (not f.text):
                    count['shared_followers_expected'] += 1
                    try:
                        ori, base = anchors[f.attrib['si']]
                        expected = shift(base, ori, a)
                    except Exception as ex:
                        count['oracle_unresolved'] += 1
                        continue
                    if act == expected:
                        count['shared_followers_matching'] += 1
                    elif len(mismatches) < 20:
                        mismatches.append([name, a, 'shared', expected, act])
                elif typ == 'array':
                    count['array_expected'] += 1
                    expected = {'kind': 'ArrayFormula', 'attributes': {'ref': f.attrib['ref'], 'text': '=' + f.text}}
                    if act == expected:
                        count['array_matching'] += 1
                    elif len(mismatches) < 20:
                        mismatches.append([name, a, 'array', expected, act])
    return {'file': p.name, 'counts': dict(count), 'mismatch_locations': [x[:3] for x in mismatches]}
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

def word(p):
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
    r = WordExtractor().extract(str(p))
    actual = {x['data']['metadata']['location']: x['data']['text_content'] for x in r.records if x['type'] == 'pdf_page'}
    common = expected.keys() & actual.keys()
    mismatch = [k for k in sorted(common) if expected[k] != actual[k]]
    return {'file': p.name, 'success': r.success, 'expected_locations': len(expected), 'actual_locations': len(actual), 'exact_locations': len(common) - len(mismatch), 'normalized_whitespace_equal': sum((' '.join(expected[k].split()) == ' '.join(actual[k].split()) for k in common)), 'missing_locations': list(sorted(expected.keys() - actual.keys()))[:20], 'extra_locations': list(sorted(actual.keys() - expected.keys()))[:20], 'mismatch_locations': mismatch, 'other_parts': parts, 'holds_count': len(r.metadata.get('coverage_holds', [])), 'holds_sample': r.metadata.get('coverage_holds', [])[:5]}

def draw_text(n):
    return '\n'.join((''.join((t.text or '' if t.tag == tag(A, 't') else '\x0b' for t in p.iter() if t.tag in (tag(A, 't'), tag(A, 'br')))) for p in n.findall('.//' + tag(A, 'p'))))

def ppt(p):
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
    r = PPTXExtractor().extract(str(p))
    actual = {}
    actnote = {}
    for rec in r.records:
        d = rec['data']
        n = d['page_no']
        for l in d['metadata'].get('logical_regions', []):
            if l['kind'] == 'speaker_notes':
                actnote[n] = l['text']
                continue
            actual[n, l['shape_id'], l['kind'], l.get('row', 0)] = l.get('cells', l.get('text'))
    common = expected.keys() & actual.keys()
    mismatch = [k for k in sorted(common) if expected[k] != actual[k]]
    return {'file': p.name, 'success': r.success, 'expected_regions': len(expected), 'actual_regions': len(actual), 'exact_regions': len(common) - len(mismatch), 'missing_regions': list(sorted(expected.keys() - actual.keys()))[:20], 'extra_regions': list(sorted(actual.keys() - expected.keys()))[:20], 'mismatch_locations': mismatch, 'expected_nonempty_notes': len(notes), 'matching_notes': sum((actnote.get(k) == v for k, v in notes.items())), 'holds_count': len(r.metadata.get('coverage_holds', [])), 'holds_sample': r.metadata.get('coverage_holds', [])[:5]}

def legacy_xls(p):
    from python_calamine import CalamineWorkbook
    expected = {}
    wb = CalamineWorkbook.from_path(str(p))
    for name in wb.sheet_names:
        for i, row in enumerate(wb.get_sheet_by_name(name).to_python(skip_empty_area=False), 1):
            for j, v in enumerate(row):
                if v is not None and v != '':
                    expected[name, i, j] = v
    r = ExcelExtractor().extract(str(p))
    actual = {}
    for rec in r.records:
        if rec['type'] == 'register_row':
            d = rec['data']
            for k, v in d['content'].items():
                actual[d['sheet_name'], d['row_index'], int(k.split('_')[1])] = v
    common = expected.keys() & actual.keys()
    typed = serial = matches = 0
    for k in common:
        a, b = (expected[k], actual[k]['saved_value'])
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            matches += math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-12)
        elif a == b:
            matches += 1
        elif isinstance(a, date) and (not isinstance(a, datetime)) and isinstance(b, (int, float)):
            n = (a - date(1899, 12, 31)).days + (a >= date(1900, 3, 1))
            typed += 1
            serial += math.isclose(float(b), n, rel_tol=0, abs_tol=1e-10)
    return {'file': p.name, 'success': r.success, 'expected_coordinates': len(expected), 'matched_coordinates': len(common), 'actual_coordinates': len(actual), 'same_typed_or_scalar_values': matches, 'date_type_differences': typed, 'equivalent_raw_date_serials': serial, 'legacy_labeled_unverified': sum((v['status'] == 'LEGACY_VALUE_OR_CACHE_UNVERIFIED' for v in actual.values())), 'holds': r.metadata.get('coverage_holds')}

def corpus(directory, fetch):
    rows = [r for r in json.loads((ROOT / 'benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json').read_text())['artifacts'] if Path(r['file']).suffix.lower() in {'.xls', '.xlsx', '.xlsm', '.docx', '.pptx'}]
    if len(rows) != 12:
        raise ValueError('Expected twelve pinned Office sources')
    directory.mkdir(parents=True, exist_ok=True)
    archives = {}
    unavailable_sources = {}
    unavailable = []
    files = []
    for row in rows:
        path = directory / row['file']
        if path.name != row['file']:
            raise ValueError('Unsafe corpus member')
        if fetch and (not path.exists()):
            url = row['source_url']
            if not url.startswith('https://'):
                raise ValueError('HTTPS source required')
            if url not in archives and url not in unavailable_sources:
                try:
                    with urllib.request.urlopen(url, timeout=90) as response:
                        data = response.read(32 * 1024 * 1024 + 1)
                    if len(data) > 32 * 1024 * 1024:
                        raise ValueError('Source budget exceeded')
                    archives[url] = data
                except (urllib.error.URLError, TimeoutError) as exc:
                    # A publisher denial is not an extractor result. Preserve
                    # the failed source explicitly and check independent files.
                    unavailable_sources[url] = str(exc)
            if url in unavailable_sources:
                unavailable.append({"file":row["file"], "source_url":url,
                                    "status":"SOURCE_UNAVAILABLE", "error":unavailable_sources[url]})
                continue
            payload = archives[url]
            if row.get('archive_member'):
                with zipfile.ZipFile(io.BytesIO(payload)) as z:
                    member = row['archive_member']
                    if Path(member).name != member or z.getinfo(member).file_size != row['bytes']:
                        raise ValueError('Archive identity changed')
                    payload = z.read(member)
            if hashlib.sha256(payload).hexdigest() != row['sha256']:
                raise ValueError('Source hash changed')
            path.write_bytes(payload)
        if hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
            raise ValueError('Source hash mismatch: ' + path.name)
        files.append(path)
    return files, unavailable

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--fetch', action='store_true')
    parser.add_argument('--require-bounded', action='store_true')
    args = parser.parse_args()
    files, unavailable = corpus(args.directory, args.fetch)
    sheets = [probe(p) for p in files if p.suffix in {'.xlsx', '.xlsm'}]
    shared = [shared_probe(p) for p in files if p.name in {'estimate-24.xlsx', 'blank_fee_ige-spreadsheet-04may2022.xlsm'}]
    legacy = [legacy_xls(p) for p in files if p.suffix == '.xls']
    documents = [word(p) if p.suffix == '.docx' else ppt(p) for p in files if p.suffix in {'.docx', '.pptx'}]
    print(json.dumps({'expected_files':12,'verified_source_files':len(files),'source_unavailable':unavailable,'spreadsheet_xml': sheets, 'shared_array_formulas': shared, 'legacy_xls': legacy, 'logical_office_text': documents}, indent=2, ensure_ascii=False))
    if args.require_bounded:
        for r in sheets:
            k = r['checks']
            assert r['success'] and r['expected_coordinates'] == r['matched_coordinates'] == r['actual_coordinates']
            assert k.get('value_checked', 0) == k.get('value_match', 0)
            assert k.get('literal_formula_checked', 0) == k.get('literal_formula_match', 0)
            assert k.get('formula_cells', 0) == k.get('cache_checked', 0) == k.get('cache_match', 0) == k.get('cache_labeled_unverified', 0)
        for r in shared:
            k = r['counts']
            assert not r['mismatch_locations'] and (not k.get('oracle_unresolved', 0))
            assert k.get('shared_followers_expected', 0) == k.get('shared_followers_matching', 0)
            assert k.get('array_expected', 0) == k.get('array_matching', 0)
        assert sum((r['checks'].get('formula_expansion_or_special_unverified', 0) for r in sheets)) == sum((r['counts'].get('shared_followers_expected', 0) + r['counts'].get('array_expected', 0) for r in shared))
        for r in legacy:
            assert r['success'] and r['expected_coordinates'] == r['matched_coordinates'] == r['actual_coordinates'] == r['legacy_labeled_unverified']
            assert r['date_type_differences'] == r['equivalent_raw_date_serials']
            assert r['same_typed_or_scalar_values'] + r['equivalent_raw_date_serials'] == r['expected_coordinates']
        for r in documents:
            assert r['success']
            if r['file'].endswith('.docx'):
                assert r['expected_locations'] == r['actual_locations'] == r['exact_locations'] + 1
                assert r['mismatch_locations'] == ['Paragraph 7193'] and any(('Paragraph 7193: visual content not read' == h for h in r['holds_sample']))
            else:
                assert r['expected_regions'] == r['actual_regions'] == r['exact_regions']
                assert r['expected_nonempty_notes'] == r['matching_notes']
        if unavailable or len(files)!=12:
            raise SystemExit('Full pinned Office corpus gate remains blocked by unavailable publisher sources; subset is not full acceptance.')
if __name__ == '__main__':
    main()
