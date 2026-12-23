"""Independent legacy binary source text benchmarks, not full field/visual fidelity.
DOC: pinned Debian Antiword; PPT: parse live MS-PPT persist directory and
slide TextCharsAtom/TextBytesAtom using olefile solely for CFB stream access.
Do not include deleted edits, masters, or notes in the slide text denominator.
"""
from pathlib import Path
import argparse,collections,hashlib,json,os,re,sqlite3,struct,subprocess,unicodedata
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def norm(s):return ' '.join(unicodedata.normalize('NFKC',s).split())
def token_counts(s):return collections.Counter(re.findall(r'\w+|[^\w\s]',norm(s).casefold()))
def compare(ref,actual):
    n=sum(ref.values());m=sum(actual.values());correct=sum((ref&actual).values())
    return {'expected':n,'observed':m,'matching':correct,'recall_pct':round(100*correct/n,4) if n else None,
            'observed_overlap_pct':round(100*correct/m,4) if m else None}
def ppt_live_shapes(path):
    import olefile
    with olefile.OleFileIO(path) as o:
        data=o.openstream('PowerPoint Document').read()
        current=o.openstream('Current User').read()
    assert len(data)<=128*1024*1024
    def header(offset):
        v,t,n=struct.unpack_from('<HHI',data,offset)
        if offset+8+n>len(data):raise ValueError('record outside stream')
        return v,t,n
    def direct(start,end):
        while start<end:
            if start+8>end:raise ValueError('truncated record')
            v,t,n=header(start)
            if start+8+n>end:raise ValueError('record outside container')
            yield start,v,t,n
            start+=8+n
    def walk(start,end,depth=0):
        if depth>100:raise ValueError('container depth budget')
        for offset,v,t,n in direct(start,end):
            yield offset,v,t,n
            if v&15==15 or t==0xf00d:
                yield from walk(offset+8,offset+8+n,depth+1)
    edit=struct.unpack_from('<I',current,16)[0];ids={};seen=set();docid=None
    while edit:
        if edit in seen:raise ValueError('edit cycle')
        seen.add(edit)
        assert header(edit)[1]==4085
        prev,pdir,did=struct.unpack_from('<III',data,edit+16)
        if docid is None:docid=did
        assert header(pdir)[1]==6002
        pos=pdir+8;end=pos+header(pdir)[2]
        while pos<end:
            val=struct.unpack_from('<I',data,pos)[0];pos+=4
            for i in range(val>>20):
                off=struct.unpack_from('<I',data,pos)[0];pos+=4
                ids.setdefault((val&0xfffff)+i,off)
        if pos!=end:raise ValueError('persist directory length mismatch')
        edit=prev
    root=ids[docid];assert header(root)[1]==1000
    lists=[(off,n) for off,v,t,n in direct(root+8,root+8+header(root)[2]) if t==0xff0 and v>>4==0]
    assert len(lists)==1
    off,n=lists[0];slides=[];outline=[]
    def atom(a,t,n):
        return data[a+8:a+8+n].decode('utf-16le' if t==4000 else 'latin1',errors='strict')
    for a,v,t,n in direct(off+8,off+8+n):
        if t==1011:
            slides.append(struct.unpack_from('<I',data,a+8)[0]);outline.append([])
        elif t in (4000,4008):
            if not outline:raise ValueError('outline without slide')
            outline[-1].append(atom(a,t,n))
    result=[];number_placeholders=[]
    for i,sid in enumerate(slides):
        a=ids[sid];assert header(a)[1]==1006
        texts=list(outline[i]);number_offsets=set()
        records=list(walk(a+8,a+8+header(a)[2]))
        for b,v,t,n in records:
            if t==0xf00d:
                inside=list(direct(b+8,b+8+n))
                if any(tt==0xfd8 for _,_,tt,_ in inside):
                    for x,_,tt,nn in inside:
                        if tt in (4000,4008) and atom(x,tt,nn)=="*":
                            number_offsets.add(x)
        for b,v,t,n in records:
            if t in (4000,4008):
                texts.append(atom(b,t,n))
        result.append(texts);number_placeholders.append(len(number_offsets))
    return result,number_placeholders
def db_for(work,ext):
    q=next(q for q in work.glob('project_*_'+ext+'_*') if not q.name.endswith('__original'))
    return sqlite3.connect(next(q.rglob('*.sqlite3')))
def main():
    p=argparse.ArgumentParser();p.add_argument('--corpus',type=Path,required=True);p.add_argument('--work',type=Path,required=True);p.add_argument('--antiword',type=Path,required=True);p.add_argument('--antiword-home',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    doc=a.corpus/'InputOutputReference.doc';ppt=a.corpus/'geodesy_fundamentals.ppt'
    assert sha(doc)=='73bf09e56b312e13d4f88207f952ba2d87b2f56d78dd9615f32f180ada2aac45'
    assert sha(ppt)=='d83aec25f8dc59b6f8a49c203fda6594b9c38d244e19046af469cde639807c7c'
    ref=subprocess.run([str(a.antiword.resolve()),'-m','UTF-8.txt',str(doc.resolve())],check=True,capture_output=True,text=True,encoding='utf-8',env={**os.environ,'ANTIWORDHOME':str(a.antiword_home.resolve())}).stdout
    c=db_for(a.work,'doc');rows=c.execute('select text_content,metadata_json from pdf_pages order by page_no').fetchall();c.close()
    actual='\n'.join(x[0] or '' for x in rows)
    dynamic=[x for _,m in rows for x in json.loads(m).get('converted_dynamic_field_observations',[])]
    docmetric=compare(token_counts(ref),token_counts(actual))
    docmetric.update({'file':doc.name,'sha256':sha(doc),'reference':'Antiword 0.37 independent text output; order-insensitive tokens, not exact formatting or complete source field fidelity','original_date_anchor_present_in_reference':'September 24, 2010' in ref,'original_date_anchor_in_extraction':'September 24, 2010' in actual,'converted_dynamic_fields_observed':dynamic,'logical_record_count':len(rows)})
    expected,number_placeholders=ppt_live_shapes(ppt)
    c=db_for(a.work,'ppt');rows=c.execute('select page_no,metadata_json from pdf_pages order by page_no').fetchall();c.close()
    actual={i:[t for v in json.loads(m).get('logical_regions',[]) for t in ([v['text']] if v['kind']=='text' else v.get('cells',[]) if v['kind']=='table_row' else [])] for i,m in rows}
    metrics=[]
    for i,texts in enumerate(expected,1):
        e=collections.Counter(norm(t) for t in texts if norm(t));obs=collections.Counter(norm(t) for t in actual.get(i,[]) if norm(t))
        metric=compare(e,obs);meta_count=number_placeholders[i-1]
        paired=min(meta_count,e['*'],obs['<number>'])
        metric.update({'confirmed_number_placeholder_pairs':paired,'content_expected_excluding_confirmed_placeholders':metric['expected']-paired,'content_matching':metric['matching'],'slide':i,'missing_region_count':sum((e-obs).values()),'unmatched_observed_regions':sum((obs-e).values()),'native_placeholder_asterisk_count':e['*'],'converted_number_placeholder_count':obs['<number>']})
        metrics.append(metric)
    n=sum(x['expected'] for x in metrics);m=sum(x['observed'] for x in metrics);correct=sum(x['matching'] for x in metrics)
    pptmetric={'file':ppt.name,'sha256':sha(ppt),'reference':'MS-PPT live slide persist IDs and source text atoms (excluding masters and notes); exact normalized whole-region match per slide','expected_slides':len(expected),'observed_slides':len(rows),'expected_regions':n,'observed_regions':m,'exact_regions':correct,'recall_pct':round(100*correct/n,4),'observed_overlap_pct':round(100*correct/m,4),'confirmed_slide_number_placeholder_pairs':sum(x['confirmed_number_placeholder_pairs'] for x in metrics),'nonplaceholder_regions_expected':n-sum(x['confirmed_number_placeholder_pairs'] for x in metrics),'nonplaceholder_regions_matching':correct,'by_slide':metrics}
    a.output.write_text(json.dumps({'scope':'Independent original text checks; both routes remain converted review-only. Extra observations can be converter artifacts or other legitimate content; not semantic accuracy.','doc':docmetric,'ppt':pptmetric},ensure_ascii=False,indent=2)+'\n')
if __name__=='__main__':main()
