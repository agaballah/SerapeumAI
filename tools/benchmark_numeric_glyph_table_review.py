"""Measure separate Arabic-Indic hypotheses, never combine or select truth."""
import hashlib,json,sqlite3,sys,unicodedata
from pathlib import Path
from PIL import Image
from src.infra.adapters.pdfium_page_reader import PdfiumDocument
from tools.benchmark_pdf_font_mapping_source import ANCHORS


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def norm(s):return ''.join(str(unicodedata.decimal(c)) if c.isdecimal() else '.' if c in '.,،٫' else c.lower() for c in s if not c.isspace() and unicodedata.category(c)!='Cf').replace('×','x')

def main(root):
    work=root/'mounted';ops=json.loads((work/'operation-results.json').read_text());assert len(ops)==2
    frozen=json.loads((root/'holdout-oracle.json').read_text());assert sha(root/'holdout-oracle.json')=='9fc6620e297942fb9ffa530226396eb53c5a1787a95b47907d89805a13546b1e'
    assert sha(root/frozen['source_file'])==frozen['source_sha256']
    from pypdf import PdfReader
    assert sha(root/'momah.pdf')==frozen['source_pdf_sha256']
    source=PdfReader(root/'momah.pdf').pages[frozen['page']-1]['/Resources']['/XObject']
    obj=next(ref.get_object() for ref in source.values() if getattr(ref,'idnum',None)==frozen['object'])
    assert obj.get('/Filter')=='/DCTDecode' and hashlib.sha256(obj._data).hexdigest()==frozen['source_sha256']
    results=[]
    for op in ops:
        p=root/op['file'];project=next(q for q in work.glob('project_*_'+p.stem) if not q.name.endswith('__original'))
        assert op['archive_exact'] and op['independent_restore_exact'] and not op['failed_jobs']
        with sqlite3.connect(next(project.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as db:
            assert db.execute('pragma integrity_check').fetchone()[0]=='ok' and not db.execute('pragma foreign_key_check').fetchall()
            text,raw=db.execute('select text_content,metadata_json from pdf_pages').fetchone();meta=json.loads(raw)
            assert meta['evidence_quality']=='OCR_UNVERIFIED' and meta['ocr_candidates']['baseline_unchanged']
            assert all(t in ('document.page_count','document.block_count','document.has_text','document.profile','document.headings','document.abstract') for t, in db.execute('select fact_type from facts'))
        if p.suffix=='.pdf':
            sparse=next(x for x in meta['ocr_candidates']['passes'] if x['strategy']=='PDF_NATIVE_DENSITY_SPARSE');review=sparse['numeric_glyph_table_review']
            doc=PdfiumDocument(str(p));page=doc[0];image=page.get_pixmap(dpi=sparse['source_render']['render_dpi']).image;page.close();doc.close()
            anchors=[{'id':i,'box':b,'expected':v} for i,b,v in ANCHORS];refwidth,refheight=2483,3510
        else:
            review=next(x for x in meta['ocr_candidates']['passes'] if x.get('strategy')=='SOURCE_NUMERIC_GLYPH_TABLE');image=Image.open(p).convert('RGB');anchors=frozen['anchors'];refwidth,refheight=image.size
        assert review['rgb_pixel_sha256']==hashlib.sha256(image.tobytes()).hexdigest() and not review['can_govern_truth']
        for row in review['rows']:
            assert row['script_resolution']=='NOT_RESOLVED' and not row['can_govern_truth'] and row['authority']=='OCR_REVIEW_ONLY'
            assert row['source_crop_rgb_sha256']==hashlib.sha256(image.crop(row['source_box_px']).tobytes()).hexdigest()
        W,H=image.size
        def in_anchor(box,anchor,w,h):
            x,y,X,Y=anchor;return x<=(box[0]+box[2])/2*refwidth/w<=X and y<=(box[1]+box[3])/2*refheight/h<=Y
        checks=[]
        for a in anchors:
            seen=[r for r in review['rows'] if in_anchor(r['source_box_px'],a['box'],W,H)];obs=[h['visual_order_candidate'] for r in seen for h in r['hypotheses'] if h['script']=='ARABIC_INDIC']
            raw=meta['ocr_regions'];word_hits=[v for v in raw['words'] if in_anchor(v['bbox_px'],a['box'],raw['width'],raw['height'])];primary=' '.join(v['text'] for v in sorted(word_hits,key=lambda v:v['bbox_px'][0]))
            checks.append({**a,'arabic_hypotheses':obs,'arabic_candidate_exact':obs==[a['expected']],'primary':primary,'primary_exact':norm(primary)==a['expected'],'review_regions':seen})
        results.append({'operation':op,'source_rgb_sha256':review['rgb_pixel_sha256'],'scope':'Arabic-Indic hypothesis only; no script selection or truth promotion','expected':len(anchors),'arabic_candidate_exact':sum(r['arabic_candidate_exact'] for r in checks),'primary_exact':sum(r['primary_exact'] for r in checks),'regions':len(review['rows']),'cell_count':review['cell_count'],'checks':checks})
    return {'checkpoint':'EV246','status':'OPEN','scope':'Source-only deterministic separate script hypotheses; original raw OCR unchanged and no engineering truth. Distinct low-resolution publisher scan is a frozen holdout on unseen source page.','holdout_oracle':frozen,'holdout_oracle_sha256':sha(root/'holdout-oracle.json'),'results':results,'remaining':'Fails 95% on rendered control and genuine low-resolution scan, retains wrong candidate and missing mixed-unit fields explicitly; do not adopt as authoritative OCR, not installed. Other DGN/RVT/vector gaps remain.'}

if __name__=='__main__':
    r=main(Path(sys.argv[1]));Path(sys.argv[2]).write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n');print([(x['operation']['file'],x['primary_exact'],x['arabic_candidate_exact'],x['expected']) for x in r['results']])
