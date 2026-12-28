"""Frozen visual source-region OCR accuracy on actual mounted/restored records."""
import hashlib,json,sqlite3,sys,unicodedata,re
from pathlib import Path
from tools.run_successor_operation import one,score_literal_regions,score_persisted_ocr_lanes
def norm(s):return re.sub(r'\s+',' ',unicodedata.normalize('NFKC',s).strip()).casefold()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
root=Path(sys.argv[1]).resolve();manifest=Path(sys.argv[2]).resolve();work=Path(sys.argv[3]).resolve();output=Path(sys.argv[4]).resolve()
reuse=len(sys.argv)>5 and sys.argv[5]=="--existing-op"
if reuse:
    prior={x["file"]:x for x in json.loads((work/"operation-results.json").read_text())}
else:
    work.mkdir()
d=json.loads(manifest.read_text());results=[]
for x in d['sources']:
    p=root/x["file"];assert sha(p)==x["sha256"];op=prior[x["file"]] if reuse else one(x,root,work,"pdfium");assert op["expected_sha256"]==x["sha256"];checks=[];metrics=None;strict=None;lanes=[]
    if x.get('anchors') and op.get('independent_restore_exact'):
        project=next(z for z in work.glob('project_'+x['sha256'][:12]+'_'+x['extension'][1:]+'_*') if not z.name.endswith('__original'))
        with sqlite3.connect(next(project.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as c:
            assert c.execute('pragma integrity_check').fetchone()[0]=='ok'
            row=c.execute('select metadata_json from pdf_pages order by page_no limit 1').fetchone()
        metadata=json.loads(row[0]) if row else {}
        region=metadata.get("ocr_regions") or {}
        lanes=score_persisted_ocr_lanes(x["anchors"],metadata,x["reference_dimensions"],typography_quotes=bool(x.get("typography_quotes",False)),complete_scope=bool(x.get("complete_literal_region_scope",False)))
        words=region.get('words') or []; width,height=region.get('width',0),region.get('height',0)
        if width and height:
            fx,fy=width/x['reference_dimensions'][0],height/x['reference_dimensions'][1]
            strict=score_literal_regions(x["anchors"],words,(fx,fy),typography_quotes=bool(x.get("typography_quotes",False)),
                complete_scope=bool(x.get("complete_literal_region_scope",False)))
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
    results.append({'file':x['file'],'extension':x['extension'],'source_sha256':x['sha256'],'operation':op,'score':metrics,'strict_source_region_score':strict,'persisted_lane_comparison':lanes,'checks':checks})
    output.write_text(json.dumps({'frozen_manifest_sha256':sha(manifest),'results':results},indent=2,ensure_ascii=False)+'\n')
    print(x['file'],op['operation'],None if metrics is None else (metrics['correct_normalized_exact'],metrics['expected_regions'],metrics['observed_nonempty_regions']),flush=True)
