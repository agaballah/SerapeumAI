"""Post-extraction source-only oracle for two rendered official Arabic table pages."""
import argparse,hashlib,json,re,sqlite3,subprocess,unicodedata,xml.etree.ElementTree as ET
from pathlib import Path
from PIL import Image
from src.engine.extractors.raster_table_candidates import validate_table_receipt
PDF_SHA='bf131e8b2f11330c2eccf7fa4cd9f984ed37b89d8cee92c78460b950b37be080'


def numeric(value):
    out=''
    for ch in value:
        if ch.isdecimal():out+=str(unicodedata.decimal(ch))
        elif ch in '.,،٫':out+='.'
        elif ch=='م' or ch.isspace() or unicodedata.category(ch)=='Cf':continue
        else:return None
    return out if any(c.isdecimal() for c in out) else None


def score(work,pdf,prior):
    work,pdf,prior=map(Path.resolve,(work,pdf,prior))
    assert hashlib.sha256(pdf.read_bytes()).hexdigest()==PDF_SHA
    ops=json.loads((work/'operation-results.json').read_text());out=[]
    for n in (26,27):
        op=next(q for q in ops if q['file']==f'page{n}.png');assert op['archive_exact'] and op['independent_restore_exact']
        project=next(p for p in work.glob('project_'+op['expected_sha256'][:12]+'_*') if not p.name.endswith('__original'))
        source=project/op['file'];assert hashlib.sha256(source.read_bytes()).hexdigest()==op['expected_sha256']
        with Image.open(source) as im:
            w,h=im.size;pixel_hash=hashlib.sha256(im.convert('RGB').tobytes()).hexdigest()
        db=next(project.rglob('*.sqlite3'))
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as cn:
            primary,metadata=cn.execute('select text_content,metadata_json from pdf_pages').fetchone()
            meta=json.loads(metadata);candidate=next(p for p in meta['ocr_candidates']['passes'] if p.get('strategy')=='INDEPENDENT_RAPIDOCR')
            assert candidate['rgb_pixel_sha256']==pixel_hash and candidate['authority']=='OCR_REVIEW_ONLY'
            table=candidate['table_review'];assert table['status']=='UNVERIFIED_TABLE_CANDIDATES';validate_table_receipt(table,w,h)
            assert cn.execute('select count(*) from facts').fetchone()[0]==0
            assert cn.execute('pragma integrity_check').fetchone()[0]=='ok' and not cn.execute('pragma foreign_key_check').fetchall()
            archive=project/'.serapeum'/cn.execute('select archive_relpath from file_versions').fetchone()[0]
            assert hashlib.sha256(archive.read_bytes()).hexdigest()==op['expected_sha256']
        cells=[c for grid in table['grids'] for c in grid['cells']]
        if n==26:
            anchors=json.loads(prior.read_text())['public_rendered_page']['anchors']
        else:
            # A second page's independently enumerated native numeric and unit
            # tokens. This is evaluation only, never a detector/reader input.
            xml=subprocess.run(['pdftotext','-f','27','-l','27','-bbox',str(pdf),'-'],capture_output=True,check=True,timeout=30).stdout
            anchors=[]
            for wd in ET.fromstring(xml).findall('.//{*}word'):
                x,y,X,Y=[float(wd.attrib[k]) for k in ('xMin','yMin','xMax','yMax')];t=wd.text or ''
                if 215<y<545 and 55<x<220 and (re.fullmatch(r'\d+(?:\.\d+)?',t) or t=='م'):
                    anchors.append({'kind':'unit_native_pdf_oracle' if t=='م' else 'numeric_native_pdf_oracle','expected':t,'bbox_pts':[x,y,X,Y]})
            assert len(anchors)==32
        for a in anchors:
            x,y,X,Y=a['bbox_pts'];cx=(x+X)/2*w/595.32;cy=(y+Y)/2*h/841.92
            matches=[c for c in cells if c['box_px'][0]<=cx<=c['box_px'][2] and c['box_px'][1]<=cy<=c['box_px'][3]];assert len(matches)<=1
            c=matches[0] if matches else None;lines=c['lines'] if c else []
            raw=[t for l in lines for t in l['raw_text_candidates']]
            glyphs=[l['numeric_glyph_candidate'] for l in lines if l.get('numeric_glyph_candidate')]
            if a['kind']=='numeric_native_pdf_oracle':
                ocr_match=any(numeric(t)==a['expected'] for t in raw);glyph_match=any(g['normalized_number_candidate']==a['expected'] for g in glyphs)
            elif a['kind']=='unit_native_pdf_oracle':
                ocr_match=any('م' in t for t in raw);glyph_match=any(g['unit_symbol_candidate']=='م' for g in glyphs)
            else:
                ocr_match=a['expected'] in ' '.join(raw);glyph_match=False
            a.update({'cell':[c['row'],c['col']] if c else None,'cell_ocr_observed':raw,'cell_ocr_match':ocr_match,'cell_glyph_match':glyph_match,
                      'glyph_visual_order':[g['visual_order_candidate'] for g in glyphs],'combined_candidate_match':ocr_match if a['kind']=='visual_arabic_label_oracle' else glyph_match})
        out.append({'page':n,'source_sha256':op['expected_sha256'],'rgb_pixel_sha256':pixel_hash,'primary_text_sha256':hashlib.sha256(primary.encode()).hexdigest(),
                    'metadata_sha256':hashlib.sha256(metadata.encode()).hexdigest(),'geometry':table,'anchors':anchors,'operation':op,'facts_created':0,
                    'cell_ocr_correct':sum(a['cell_ocr_match'] for a in anchors),'combined_candidate_correct':sum(a['combined_candidate_match'] for a in anchors),'expected':len(anchors)})
    return {'scope':'Two actual rendered official Arabic engineering PDF pages, independent native numeric and unit tokens and pre-existing visual room label anchors. Grid and glyph candidate only, no truth promotion or installed Windows acceptance. Grid detection receives pixels only; oracle is post-extraction. Numeric equivalence does not certify original typography.','pdf_sha256':PDF_SHA,'results':out}


def main():
    p=argparse.ArgumentParser();p.add_argument('--work',type=Path,required=True);p.add_argument('--pdf',type=Path,required=True);p.add_argument('--prior',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args();out=score(a.work,a.pdf,a.prior);a.output.write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n');print([(q['page'],q['cell_ocr_correct'],q['combined_candidate_correct'],q['expected']) for q in out['results']])
if __name__=='__main__':main()
