"""Frozen visual source-region OCR accuracy on actual mounted/restored records."""
import hashlib,json,sqlite3,sys,unicodedata,re
from pathlib import Path
from tools.run_successor_operation import one
def norm(s):return re.sub(r'\s+',' ',unicodedata.normalize('NFKC',s).strip()).casefold()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
root=Path(sys.argv[1]).resolve();manifest=Path(sys.argv[2]).resolve();work=Path(sys.argv[3]).resolve();output=Path(sys.argv[4]).resolve();work.mkdir()
d=json.loads(manifest.read_text());results=[]
for x in d['sources']:
    p=root/x['file'];assert sha(p)==x['sha256'];op=one(x,root,work,'pdfium');checks=[];metrics=None
    if x.get('anchors') and op.get('independent_restore_exact'):
        project=next(z for z in work.glob('project_'+x['sha256'][:12]+'_'+x['extension'][1:]+'_*') if not z.name.endswith('__original'))
        with sqlite3.connect(next(project.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as c:
            assert c.execute('pragma integrity_check').fetchone()[0]=='ok'
            row=c.execute('select metadata_json from pdf_pages order by page_no limit 1').fetchone()
        region=(json.loads(row[0]).get('ocr_regions') or {}) if row else {}
        words=region.get('words') or []; width,height=region.get('width',0),region.get('height',0)
        if width and height:
            fx,fy=width/x['reference_dimensions'][0],height/x['reference_dimensions'][1]
            for a in x['anchors']:
                l,t,r,b=a['bbox_px'];box=[l*fx,t*fy,r*fx,b*fy]
                seen=[]
                for w in words:
                    l,t,r,b=w['bbox_px']
                    if box[0]<=(l+r)/2<=box[2] and box[1]<=(t+b)/2<=box[3]:seen.append(w['text'])
                value=' '.join(seen)
                checks.append({'id':a['id'],'expected':a['literal'],'observed':value,'reference_bbox_px':a['bbox_px'],'source_pixel_box':box,'exact':value==a['literal'],'normalized_exact':norm(value)==norm(a['literal']),'missing':not value})
            n=len(checks);ok=sum(v['normalized_exact'] for v in checks);observed=sum(bool(v['observed']) for v in checks)
            metrics={'expected_regions':n,'observed_nonempty_regions':observed,'correct_normalized_exact':ok,'correct_literal_exact':sum(v['exact'] for v in checks),'wrong_regions':observed-ok,'missing_regions':n-observed,'recall_pct':100*ok/n,'precision_pct':100*ok/observed if observed else None,'scope':'One expected region per predeclared label, normalized whitespace/case/Unicode only. Extra/wrong text in region fails exact match. Precision limited to these regions.'}
    results.append({'file':x['file'],'extension':x['extension'],'source_sha256':x['sha256'],'operation':op,'score':metrics,'checks':checks})
    output.write_text(json.dumps({'frozen_manifest_sha256':sha(manifest),'results':results},indent=2,ensure_ascii=False)+'\n')
    print(x['file'],op['operation'],None if metrics is None else (metrics['correct_normalized_exact'],metrics['expected_regions'],metrics['observed_nonempty_regions']),flush=True)
