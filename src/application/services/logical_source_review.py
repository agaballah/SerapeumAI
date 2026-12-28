"""Exact original source observations, never inferred semantics or authority.

A shared recapture of existing protected readers verifies persisted logical
text and native receipts before an existing linked-evidence review can use them.
No historical PPT atoms, speaker notes, OCR or converted text are promoted.
"""
import copy,hashlib,json,math,re,shutil,tempfile
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from src.application.services.source_quantity_observations import _source
from src.application.services.engineering_boq_workflow import _identity
from src.infra.services.document_reader_process import execute_reader
from src.engine.extractors.pdfium_vector_evidence import canonical

ROUTES={'.dxf':'dxf','.txt':'text','.md':'text','.log':'text','.csv':'csv','.tsv':'csv',
        '.json':'json','.xml':'xml','.yaml':'yaml','.yml':'yaml',
        '.docx':'word','.pptx':'pptx','.ppt':'ppt_legacy'}
CLASSIFICATION='EXACT_LOGICAL_SOURCE_REVIEW_ONLY'

_CACHE=ContextVar('exact_logical_review_snapshot',default=None)
_SOURCE_BUDGET=8*1024*1024
_SCOPE_BUDGET=24*1024*1024

def _receipt_fingerprint(db,row,route):
    """Hash exact persisted inputs used by the existing protected comparison.
    Length-delimited canonical rows prevent ambiguous concatenation. Oversize
    sources are simply not cached; no source evidence is dropped or weakened.
    """
    vid=row['file_version_id'];run=row['run_id']
    if route=='dxf':
        queries=[('SELECT handle,raw_json FROM cad_text_annotations WHERE file_version_id=? ORDER BY handle',(vid,)),
                 ('SELECT raw_json FROM cad_drawings WHERE file_version_id=? ORDER BY drawing_id',(vid,))]
    else:
        queries=[('SELECT page_no,text_content,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no',(vid,))]
        if route in ('ppt_legacy','text','csv','json','xml','yaml'):
            typ='legacy_ppt_text_atom' if route=='ppt_legacy' else 'structured_literal_source_chunk'
            queries.append(('SELECT ordinal,record_type,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=? ORDER BY ordinal',(vid,run,typ)))
    digest=hashlib.sha256();size=0
    def feed(value):
        nonlocal size
        b=canonical(value).encode('utf-8');size+=len(b)
        if size>_SOURCE_BUDGET:return False
        digest.update(len(b).to_bytes(8,'big'));digest.update(b);return True
    if not feed(row):return None
    for sql,args in queries:
        if not feed(sql):return None
        for record in db.execute(sql,args):
            if not feed(list(record)):return None
    return digest.hexdigest(),size

def _check_cached(entry,row=None):
    db,vid,route,fingerprint,_,_,_=entry
    if row is None:row,_=_source(db,vid)  # current mounted original and exact archive SHA on every use
    if ROUTES.get(row['file_ext'].lower())!=route or _receipt_fingerprint(db,row,route)!=fingerprint:
        raise ValueError('Source evidence changed during the selected review; regenerate.')

@contextmanager
def logical_review_snapshot():
    """Cache verified read-only projections only inside one snapshot invocation.

    A new independent execution/check/export receives a new scope. Every use
    and the final snapshot exit re-checks current file, archive and exact
    persisted records. A detected change poisons the scope even if reverted.
    """
    cache={'entries':{},'bytes':0,'invalid':False};token=_CACHE.set(cache)
    try:
        yield
        if cache['invalid']:raise ValueError('Source evidence changed during the selected review; regenerate.')
        for entry in cache['entries'].values():_check_cached(entry)
    finally:_CACHE.reset(token)

def records(db,vid):
    cache=_CACHE.get();key=(id(db),db.project_id,vid)
    entry=cache['entries'].get(key) if cache is not None else None
    try:row,archive=_source(db,vid)
    except (ValueError,OSError,KeyError,TypeError):
        if entry is not None:cache['invalid']=True
        raise
    ext=row['file_ext'].lower();route=ROUTES.get(ext)
    if not route:raise ValueError('No exact logical review route.')
    if cache is None:return _read_original(db,row,archive,vid,ext,route)
    if entry is not None:
        try:_check_cached(entry,row)
        except (ValueError,OSError,KeyError,TypeError):cache['invalid']=True;raise
        return copy.deepcopy(entry[4]),copy.deepcopy(entry[5])
    before=_receipt_fingerprint(db,row,route)
    result=_read_original(db,row,archive,vid,ext,route)
    if before is not None:
        try:
            current,_=_source(db,vid)
            if _receipt_fingerprint(db,current,route)!=before:raise ValueError('Source evidence changed during original recapture; regenerate.')
        except (ValueError,OSError,KeyError,TypeError):cache['invalid']=True;raise
        # Bound both receipt and projection. We store detached immutable copies
        # and return new copies so no caller can mutate the cached proof.
        total=before[1]+len(canonical(result[1]).encode('utf-8'))
        if total<=_SOURCE_BUDGET and cache['bytes']+total<=_SCOPE_BUDGET:
            cache['entries'][key]=(db,vid,route,before,copy.deepcopy(result[0]),copy.deepcopy(result[1]),total)
            cache['bytes']+=total
    return result

def _read_original(db,row,archive,vid,ext,route):
    if not route:raise ValueError('No exact logical review route.')
    with tempfile.TemporaryDirectory(prefix='logical-evidence-') as tmp:
        path=Path(tmp)/('original'+ext);shutil.copyfile(archive,path)
        fresh=execute_reader(route,path,{'doc_id':'logical-review','file_version_id':vid,
            'source_sha256':row['sha256'],'run_id':row['run_id']},include_appenders=False)
    if not fresh.success:raise ValueError('Protected original logical read unavailable.')
    if route=='dxf':
        # Native drawing notes are not assembled into a synthetic paragraph.
        # Preserve physical handle, exact layout/layer and source insertion
        # coordinates; these are not asserted WCS room boundaries or scale.
        def stable(r):return {k:v for k,v in r.items() if k!='source_file'}
        native=[stable(r['data']) for r in fresh.records if r['type'] in ('dxf_text','dxf_mtext')]
        saved=[stable(json.loads(r[0])) for r in db.execute('SELECT raw_json FROM cad_text_annotations WHERE file_version_id=? ORDER BY handle',(vid,))]
        if len({x['handle'] for x in native})!=len(native) or canonical(sorted(native,key=lambda x:x['handle']))!=canonical(saved):
            raise ValueError('Persisted native CAD notes differ from the exact original.')
        drawings=db.execute('SELECT raw_json FROM cad_drawings WHERE file_version_id=?',(vid,)).fetchall()
        ins=fresh.metadata.get('insunits');stored=json.loads(drawings[0][0]) if len(drawings)==1 else {}
        if type(ins) is not int or stored.get('insunits')!=ins:
            raise ValueError('Native drawing insertion unit receipt differs.')
        out=[]
        for r in sorted(native,key=lambda x:x['handle']):
            if 'error' in r or not isinstance(r.get('text'),str):continue
            keys=('x','y','z','rotation_deg','height');pos=[r.get(k) for k in keys]
            if any(type(x) not in (int,float) or not math.isfinite(x) for x in pos):continue
            if not isinstance(r.get('layout'),str) or not isinstance(r.get('layer'),str) or not r.get('handle'):continue
            selector={'handle':r['handle'],'entity_type':r['entity_type'],'layout':r['layout'],'layer':r['layer'],
                      'insertion_xyz':pos[:3],'rotation_deg':pos[3],'text_height':pos[4],'insunits':ins}
            loc=f"DXF {r['layout']} / {r['layer']}, {r['entity_type']} handle {r['handle']}, native insertion XYZ {pos[:3]} (INSUNITS {ins})"
            out.append({'record_index':1,'selector':selector,'location':loc,'original_literal':r['text']})
            if len(out)>200_000:raise ValueError('Native note review exceeds bounded inventory.')
        return row,out
    pages=[(r['data']['page_no'],r['data']['text_content'],r['data']['metadata']) for r in fresh.records if r['type']=='pdf_page']
    saved=[(r[0],r[1],json.loads(r[2])) for r in db.execute('SELECT page_no,text_content,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no',(vid,))]
    if route=='word':
        # Historical rows predate exact word_source_v1 locations. Verify the
        # entire persisted legacy projection against original protected reader;
        # only an absent new field is allowed. Newly stored native locations
        # must exactly match the original as well.
        if len(pages)!=len(saved):raise ValueError('Persisted logical records differ from original.')
        for (fp,ft,fm),(sp,st,sm) in zip(pages,saved):
            expected=fm if 'word_source_v1' in sm else {k:v for k,v in fm.items() if k!='word_source_v1'}
            if fp!=sp or ft!=st or canonical(expected)!=canonical(sm):raise ValueError('Persisted logical records differ from original.')
    elif canonical(pages)!=canonical(saved):raise ValueError('Persisted logical records differ from original.')
    natives=[(r['data']['ordinal'],r['data']['record_type'],r['data']['raw'],r['data']['derivative_sha256']) for r in fresh.records if r['type']=='native_reader_record']
    if route in ('ppt_legacy','text','csv','json','xml','yaml'):
        typ='legacy_ppt_text_atom' if route=='ppt_legacy' else 'structured_literal_source_chunk'
        current=[(r[0],r[1],json.loads(r[2]),r[3]) for r in db.execute('SELECT ordinal,record_type,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=? ORDER BY ordinal',(vid,row['run_id'],typ))]
        if not natives or canonical(natives)!=canonical(current):raise ValueError('Original native record inventory differs.')
    out=[]
    def entry(page,selector,location,literal):
        if len(out)>=200_000:raise ValueError("Logical source review record budget exceeded; narrow source using File Inspector.")
        return {'record_index':page,'selector':selector,'location':location,'original_literal':literal}
    if route=='ppt_legacy':
        for _,_,atom,_ in natives:
            slide=atom['slide_ordinal'];literal=atom['literal']
            if slide is None or atom['text_header_offset'] is None or atom['role'] not in ('CURRENT_SLIDE','CURRENT_DOCUMENT_SLIDE_LIST') or not isinstance(literal,str):continue
            out.append(entry(slide,{'atom_offset':atom['offset'],'raw_sha256':atom['raw_sha256'],'role':atom['role']},f"Original PPT slide {slide}, text atom byte {atom['offset']}",literal))
    elif route=='pptx':
        for page,_,meta in pages:
            if meta.get('evidence_quality')!='NATIVE_LOGICAL':raise ValueError('Native slide logical location unavailable.')
            for i,region in enumerate(meta.get('logical_regions',[])):
                if region['kind']=='text':out.append(entry(page,{'region':i,'shape_id':region['shape_id']},f"Slide {page}, shape {region['shape_id']}",region['text']))
                elif region['kind']=='table_row':
                    for j,cell in enumerate(region['cells'],1):out.append(entry(page,{'region':i,'shape_id':region['shape_id'],'cell':j},f"Slide {page}, shape {region['shape_id']}, row {region['row']}, cell {j}",cell))
    elif route=='word':
        for page,value,meta in pages:
            if meta.get('evidence_quality')!='NATIVE_LOGICAL':continue
            kind=meta.get('location_kind');native=meta.get('word_source_v1')
            if kind=='paragraph':
                e=entry(page,{'kind':'paragraph'},meta['location'],value);e['word_source']=native;out.append(e)
            elif kind=='table_row':
                if not isinstance(native,dict) or not isinstance(native.get('cells'),list):raise ValueError('Exact native Word cell identity unavailable.')
                cells=native['cells']
                if [c['cell'] for c in cells]!=list(range(1,len(cells)+1)) or '\n'.join(f"Cell {c['cell']}: {c['literal']}" for c in cells)!=value:raise ValueError('Exact original Word cell projection differs.')
                for c in cells:
                    if '\n'.join(q['literal'] for q in c['paragraphs'])!=c['literal']:raise ValueError('Exact Word cell paragraph projection differs.')
                    select={'kind':'cell','part':native['part'],'table':native['table'],'row':native['row'],'cell':c['cell']}
                    e=entry(page,select,f"{meta['location']}, physical cell {c['cell']}",c['literal']);e['word_source']={**select,'paragraphs':c['paragraphs'],**({'scope_hold':c['scope_hold']} if c.get('scope_hold') else {})};out.append(e)
            elif kind in ('header','footer'):
                if not isinstance(native,dict):raise ValueError('Exact Word header/footer location unavailable.')
                select={'kind':kind,'part':native['part'],'paragraph':native['paragraph']}
                e=entry(page,select,meta['location'],value);e['word_source']=native;out.append(e)
    elif route in ('text','csv'):
        for _,_,chunk,_ in natives:
            for item in chunk['items']:
                if route=='text':out.append(entry(1,{'line':item['line'],'byte_span':item['byte_span']},f"Line {item['line']}",item['text']))
                else:
                    for j,cell in enumerate(item['cells'],1):out.append(entry(1,{'row':item['row'],'cell':j,'line_start':item['line_start'],'line_end':item['line_end']},f"Row {item['row']}, cell {j} (source lines {item['line_start']}–{item['line_end']})",cell))
    else:
        if route=='json':
            # Minified JSON often has one multi-kilobyte line. Existing
            # exact literal chunks already retain duplicate member ordinals,
            # paths and decoded scalar values. Review the actual string field
            # at that exact path rather than treating the entire line as a note.
            for _,_,chunk,_ in natives:
                for item in chunk['items']:
                    if item.get('kind')!='string' or not isinstance(item.get('value'),str):continue
                    path=item['path']
                    location='JSON string $'+''.join(f"[{x['index']}]" if 'index' in x else f"[{json.dumps(x['key'],ensure_ascii=False)}] (member {x['member']+1})" for x in path)
                    if len(location)>1000:continue
                    out.append(entry(1,{'json_path':path,'value_kind':'string'},location,item['value']))
        # Add exact authored key/value source observations without replacing
        # historical decoded JSON string receipts or the original raw-line lane.
        if route in ("json","yaml"):
            if len(pages)!=1:raise ValueError("Exact structured source raw text unavailable.")
            raw_text=pages[0][1];manifest=(fresh.metadata.get("structured_literal_source") or {})
            if manifest.get("location_version")==1:
                enc=manifest["encoding"]
                for _,_,chunk,_ in natives:
                    for i,item in enumerate(chunk["items"]):
                        if route=="json":
                            if item.get("kind") not in ("string","number","boolean","null") or not item.get("path") or "key" not in item["path"][-1] or "key_char_span" not in item:continue
                            key_text=item["path"][-1]["key"];document=None
                        else:
                            if item.get("event") not in ("ScalarEvent","AliasEvent") or "mapping_key" not in item or "key_char_span" not in item:continue
                            key_text=item["mapping_key"];document=item["document_index"]
                        lo=item["key_char_span"][0];hi=item["char_span"][1]
                        blo=item["key_byte_span"][0];bhi=item["byte_span"][1]
                        if not 0<=lo<=hi<=len(raw_text) or bhi-blo!=len(raw_text[lo:hi].encode(enc)):raise ValueError("Exact structured source lexical range differs.")
                        path=item["path"];location=f"{route.upper()} authored field {key_text}, document {document+1 if document is not None else 1}, source chars {lo+1}–{hi}, bytes {blo}–{bhi} (end exclusive), path {json.dumps(path,ensure_ascii=False)}"
                        if len(location)>2000:continue
                        select={"structured_path":path,"document_index":document,"item_index":chunk["first_item"]+i,
                                "source_char_span":[lo,hi],"source_byte_span":[blo,bhi],
                                "value_char_span":item["char_span"],"value_byte_span":item["byte_span"],
                                "key_char_span":item["key_char_span"],"key_byte_span":item["key_byte_span"],"source_encoding":enc,
                                "literal_source_kind":item.get("kind",item.get("event"))}
                        e=entry(1,select,location,raw_text[lo:hi]);e["structured_exact_key"]=key_text
                        out.append(e)
        # Preserve the original raw-line lane for existing saved observations.
        # No guessed field, property, unit or schema.
        for page,value,_ in pages:
            for i,line in enumerate(value.splitlines(keepends=True),1):out.append(entry(page,{'raw_line':i},f"Original source text line {i}",line))
    return row,out

def evidence(row,record,match):
    exact=record['original_literal'];start,end=match
    if not 0<=start<end<=len(exact):raise ValueError('Exact source span unavailable.')
    literal=exact[start:end]
    e=_identity(row,'selected original logical text',record['location'],literal)
    native_span={'char_start':start,'char_end_exclusive':end,'exact_text':literal}
    selector=record['selector']
    if 'source_char_span' in selector:
        c=selector['source_char_span'][0];b=selector['source_byte_span'][0];enc=selector['source_encoding']
        native_span.update(absolute_source_char_span=[c+start,c+end],
                           absolute_source_byte_span=[b+len(exact[:start].encode(enc)),b+len(exact[:end].encode(enc))])
    return {**e,'classification':CLASSIFICATION,'page_no':record['record_index'],
            'selector':selector,'original_native_span':native_span}

def candidates(db,vid,topic):
    row,source=records(db,vid);pat=re.compile(r'(?<!\w)'+re.escape(topic)+r'(?!\w)',re.I)
    out=[];oversize=False
    exact=[r for r in source if isinstance(r.get('structured_exact_key'),str) and r['structured_exact_key'].casefold()==topic.casefold()]
    if exact:
        for record in exact:
            literal=record['original_literal']
            if not literal or len(literal)>400:oversize=True;continue
            out.append(evidence(row,record,(0,len(literal))))
            if len(out)>20:return row,out[:20],True
        return row,out,oversize
    for record in source:
        if 'structured_exact_key' in record:continue
        if isinstance(record.get('word_source'),dict) and record['word_source'].get('scope_hold'):
            if pat.search(record['original_literal']):oversize=True
            continue
        for m in re.finditer(r'[^\r\n]+',record['original_literal']):
            if not pat.search(m.group()):continue
            if len(m.group())>400:oversize=True;continue
            out.append(evidence(row,record,m.span()))
            if len(out)>20:return row,out[:20],True
    return row,out,oversize

def verify(db,vid,receipt):
    row,source=records(db,vid)
    found=[r for r in source if r['record_index']==receipt['page_no'] and r['selector']==receipt['selector']]
    if len(found)!=1:raise ValueError('Exact logical source occurrence missing or ambiguous.')
    span=receipt['original_native_span'];e=evidence(row,found[0],(span['char_start'],span['char_end_exclusive']))
    if canonical(e)!=canonical(receipt):raise ValueError('Exact logical source receipt changed.')
    return row,e
