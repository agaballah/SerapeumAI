"""Separate post-run audit of documented stored index boundary trimming.
Do not rewrite the original strict oracle results. Verify exact source position,
full non-whitespace coverage and distinguish literal vs trim-equivalent spans.
"""
import hashlib,json,re,sqlite3,sys
from pathlib import Path
root=Path(sys.argv[1]).resolve();manifest=json.loads(Path(sys.argv[2]).read_text());sources=Path(sys.argv[3]).resolve()
out=[]
for x in manifest['sources']:
    p=sources/x['file'];raw=p.read_bytes();assert hashlib.sha256(raw).hexdigest()==x['sha256']
    text=raw.decode('utf-8' if x['oracle_encoding']=='UTF-8' else 'latin-1')
    project=next(q for q in root.glob('project_'+x['sha256'][:12]+'_*') if not q.name.endswith('__original'))
    masks=bytearray(len(text));exact=trimmed=0;bad=[]
    with sqlite3.connect(next(project.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as c:
        assert ''.join(q[0] or '' for q in c.execute('select text_content from pdf_pages order by page_no'))==text
        for h,t in c.execute('select heading_title,text from doc_blocks'):
            m=re.fullmatch(r'Lines (\d+)-(\d+), chars (\d+)-(\d+)',h or '')
            if not m:bad.append(h);continue
            first,last,start,end=map(int,m.groups());i=start-1
            if not 0<=i<end<=len(text) or first!=text.count('\n',0,i)+1 or last!=text.count('\n',0,end)+1:bad.append(h);continue
            span=text[i:end]
            if t==span:exact+=1
            elif t==span.strip():trimmed+=1
            else:bad.append(h);continue
            masks[i:end]=b'\1'*(end-i)
    expected=sum(not q.isspace() for q in text)
    covered=sum(bool(masks[i]) and not q.isspace() for i,q in enumerate(text))
    out.append({'file':x['file'],'source_sha256':x['sha256'],'literal_blocks':exact,'boundary_trim_equivalent_blocks':trimmed,'wrong_blocks':bad,
                'correct_nonwhitespace_positions':covered,'expected_nonwhitespace_positions':expected,'note':'Original source range is preserved, literal body has documented leading/trailing whitespace trimming only; strict result retained separately.'})
Path(sys.argv[4]).write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
