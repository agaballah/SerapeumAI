"""Post-extraction oracle for derived Arabic raster PDF and actual public scanned-page slice."""
import argparse,hashlib,json,re,sqlite3,unicodedata
from importlib.metadata import version
from pathlib import Path
import pypdfium2
from src.engine.extractors.raster_table_candidates import validate_table_receipt

LOC_SHA='775c1fc053f14c66cd7bfcc8ca50704ae3afc05db053df8f2e3c48d950042af7'
MOMAH_SHA='bf131e8b2f11330c2eccf7fa4cd9f984ed37b89d8cee92c78460b950b37be080'
# Independently read from visible physical page 7 before running candidates;
# native hidden OCR supplies approximate position only, not expected wording.
LOC_ANCHORS=[("28'8\"",[475,600,517,617]),("77'3\"",[146,614,195,629]),("55'3\"",[488,614,530,629]),
             ("22'8\"",[158,624,200,641]),("16'1\"",[146,637,190,653]),("10'9\"",[446,636,488,653]),("9'6\"",[482,649,525,665])]


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def norm(s):return re.sub(r'\s+','',unicodedata.normalize('NFKC',s)).translate(str.maketrans({'′':"'",'’':"'",'‘':"'",'″':'"','”':'"','“':'"'}))
def render(page):
    b=page.render(scale=150/72)
    try:
        im=b.to_pil().convert('RGB');return im.size,hashlib.sha256(im.tobytes()).hexdigest()
    finally:b.close()

def native(page):
    p=page.get_textpage()
    try:return p.get_text_range().replace('\r\n','\n').strip()
    finally:p.close()

def observed(words,box):
    x,y,X,Y=box
    return ' '.join(w['text'] for w in words if x<=(w['bbox_px'][0]+w['bbox_px'][2])/2<=X and y<=(w['bbox_px'][1]+w['bbox_px'][3])/2<=Y)

def score(work,oracle,loc,momah,baseline_work,arabic_work=None):
    work,oracle,loc,momah,baseline_work=map(Path.resolve,(work,oracle,loc,momah,baseline_work))
    assert sha(loc)==LOC_SHA and sha(momah)==MOMAH_SHA
    prior=json.loads(oracle.read_text());ops=json.loads((work/'operation-results.json').read_text());results=[]
    if arabic_work:
        arabic_work=arabic_work.resolve()
        ops=[op for op in ops if op['file']!='MOMAH_RASTER_DERIVED.pdf']+json.loads((arabic_work/'operation-results.json').read_text())
    for op in ops:
        assert op['archive_exact'] and op['independent_restore_exact']
        run_root=arabic_work if arabic_work and op['file']=='MOMAH_RASTER_DERIVED.pdf' else work
        project=next(p for p in run_root.glob('project_'+op['expected_sha256'][:12]+'_*') if not p.name.endswith('__original'));source=project/op['file'];assert sha(source)==op['expected_sha256']
        db=next(project.rglob('*.sqlite3'))
        with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as cn:
            rows=cn.execute('select page_no,text_content,metadata_json from pdf_pages order by page_no').fetchall()
            archive=project/'.serapeum'/cn.execute('select archive_relpath from file_versions').fetchone()[0]
            assert sha(archive)==op['expected_sha256']
            fact_rows=cn.execute('select fact_type,status,method_id,confidence,value_type,value_num,value_text,value_bool,value_json,unit from facts order by fact_type').fetchall()
            assert all(row[0].startswith('document.') and row[2]=='document_builder_v2' for row in fact_rows)
            assert cn.execute('pragma integrity_check').fetchone()[0]=='ok' and not cn.execute('pragma foreign_key_check').fetchall()
        baseline_project=next(p for p in baseline_work.glob('project_'+op['expected_sha256'][:12]+'_*') if not p.name.endswith('__original'))
        baseline_db=next(baseline_project.rglob('*.sqlite3'))
        with sqlite3.connect(baseline_db.as_uri()+'?mode=ro',uri=True) as bc:
            baseline_rows=bc.execute('select page_no,text_content,metadata_json from pdf_pages order by page_no').fetchall()
            baseline_facts=bc.execute('select fact_type,status,method_id,confidence,value_type,value_num,value_text,value_bool,value_json,unit from facts order by fact_type').fetchall()
            assert baseline_facts==fact_rows
        assert [(x[0],x[1]) for x in baseline_rows]==[(x[0],x[1]) for x in rows]
        for original,new in zip(baseline_rows,rows):
            bm=json.loads(original[2]);cm=json.loads(new[2]);assert 'ocr_candidates' not in bm
            assert bm['ocr_regions']==cm['ocr_regions'] and bm['text_layer_evidence']==cm['text_layer_evidence']
        pages=[]
        with pypdfium2.PdfDocument(archive) as actual:
            for page_no,text,mj in rows:
                m=json.loads(mj);receipt=m['pdf_independent_ocr_render'];candidate=m['ocr_candidates']['passes'][0]
                assert receipt['source_sha256']==op['expected_sha256'] and receipt['physical_page_no']==page_no and receipt['pdf_page_backend']=='pdfium'
                p=actual[page_no-1];dimensions,digest=render(p);n=native(p);rot=p.get_rotation();p.close()
                assert tuple(dimensions)==(receipt['width'],receipt['height']) and receipt['rgb_pixel_sha256']==digest==candidate['rgb_pixel_sha256']
                assert rot==receipt['page_rotation_degrees'] and candidate['authority']=='OCR_REVIEW_ONLY' and candidate['status']=='UNVERIFIED'
                assert m['ocr_regions']['render_dpi']==150 and receipt['presentation_points_per_pixel']==72/150
                layer=m['text_layer_evidence'];assert m['evidence_quality'] in ('OCR_UNVERIFIED','OCR_REQUIRED')
                for k in ('native','ocr'):
                    part=layer[k]
                    if part['char_start'] is not None:
                        s=text[part['char_start']:part['char_end']];assert hashlib.sha256(s.encode()).hexdigest()==part['sha256_utf8']
                        if k=='native':assert s==n
                assert layer['native']['status']==('RAW_NATIVE_TEXT' if n else 'NO_NATIVE_TEXT')
                scale=150/72;table=candidate.get('table_review');validate_table_receipt(table,*dimensions)
                if op['file']=='MOMAH_RASTER_DERIVED.pdf':
                    assert not n and m['composition']=='scanned';original=next(q for q in prior['results'] if q['page']==page_no+25);anchors=original['anchors'];cells=[c for g in table.get('grids',[]) for c in g['cells']];scored=[]
                    for a in anchors:
                        x,y,X,Y=a['bbox_pts'];cx=(x+X)/2*scale;cy=(y+Y)/2*scale
                        match=[c for c in cells if c['box_px'][0]<=cx<=c['box_px'][2] and c['box_px'][1]<=cy<=c['box_px'][3]];assert len(match)<=1
                        cell=match[0] if match else None;lines=cell['lines'] if cell else []
                        raw=[s for l in lines for s in l['raw_text_candidates']];glyph=[l['numeric_glyph_candidate'] for l in lines if l.get('numeric_glyph_candidate')]
                        if a['kind']=='numeric_native_pdf_oracle':correct=any(g['normalized_number_candidate']==a['expected'] for g in glyph)
                        elif a['kind']=='unit_native_pdf_oracle':correct=any(g['unit_symbol_candidate']==a['expected'] for g in glyph)
                        else:correct=a['expected'] in ' '.join(raw)
                        comparisons=[l['numeric_candidate_comparison'] for l in lines if l.get('numeric_candidate_comparison')]
                        if a['kind']=='numeric_native_pdf_oracle':other=any(c['ocr_normalized_number_candidate']==a['expected'] for c in comparisons)
                        elif a['kind']=='unit_native_pdf_oracle':other=any(c['ocr_unit_symbol_candidate']==a['expected'] for c in comparisons)
                        else:other=correct
                        scored.append({'kind':a['kind'],'expected':a['expected'],'bbox_pts':a['bbox_pts'],'observed_ocr':raw,'observed_glyph':[g['visual_order_candidate'] for g in glyph],'cell':[cell['row'],cell['col']] if cell else None,'match':correct,'alternate_match':other,'candidate_union_match_not_certified':correct or other,'comparisons':comparisons})
                    geometry={'grid_cell_counts':[len(g['cells']) for g in table.get('grids',[])],'geometry_holds':table.get('geometry_holds',[])}
                else:
                    assert n and m['composition']=='combined'
                    with pypdfium2.PdfDocument(loc) as original:
                        original_page=original[6];assert render(original_page)==(dimensions,digest) and native(original_page)==n;original_page.close()
                    scored=[]
                    for expected,points in LOC_ANCHORS:
                        box=[v*scale for v in points];primary=observed(m['ocr_regions'].get('words',[]),box);independent=observed(candidate.get('words',[]),box)
                        scored.append({'expected':expected,'bbox_presentation_points':points,'primary_observed':primary,'independent_observed':independent,
                                       'primary_match':norm(expected) in norm(primary),'match':norm(expected) in norm(independent)})
                    geometry={'table_status':table['status'],'grid_cell_counts':[len(g.get('cells',[])) for g in table.get('grids',[])],'geometry_holds':table.get('geometry_holds',[])}
                pages.append({'page_no':page_no,'composition':m['composition'],'primary_evidence_quality':m['evidence_quality'],'native_span_sha256':layer['native']['sha256_utf8'],'render':receipt,'table_geometry':geometry,
                              'anchors':scored,'correct':sum(q['match'] for q in scored),'expected':len(scored),'candidate_word_count':len(candidate['words']),'candidate_geometry_holds_count':len(candidate['geometry_holds']),'metadata_sha256':hashlib.sha256(mj.encode()).hexdigest(),'upstream_physical_page_no':page_no+25 if op['file']=='MOMAH_RASTER_DERIVED.pdf' else 7})
        results.append({'source':op['file'],'source_sha256':op['expected_sha256'],'operation':op,'pages':pages,'candidate_induced_facts':0,'existing_document_facts':[{'fact_type':f[0],'status':f[1],'method':f[2]} for f in fact_rows],'baseline_primary_and_fact_values_exact':True,'baseline_fact_values_sha256':hashlib.sha256(json.dumps(fact_rows,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()})
    return {'scope':'Source-only PDFium visual candidate path, exact rendered pixel/channel identity independently re-rendered from restored archived PDF, no source fact authority. MOMAH is a derived raster-only PDF made from actual published pages at original page size (180 DPI source render, 150 DPI normal app OCR); LOC is an exact one-page slice of genuine public scanned report with native hidden OCR, original page 7 pixel/text parity. Selected anchor recall only.','pdfium_package_version':version('pypdfium2'),'original_momah_sha256':MOMAH_SHA,'original_momah_url':'https://momah.gov.sa/sites/default/files/2024-07/ashtratat%20a%27nsha%20almbany%20alsknyt%20almnshwrt%20%60ly%20mwq%60%20alwzart%20.pdf','original_loc_sha256':LOC_SHA,'original_loc_url':'https://cdn.loc.gov/master/pnp/habshaer/il/il0300/il0323/data/il0323data.pdf','results':results}

def main():
    p=argparse.ArgumentParser();p.add_argument('--work',type=Path,required=True);p.add_argument('--arabic-oracle',type=Path,required=True);p.add_argument('--loc-original',type=Path,required=True);p.add_argument('--momah-original',type=Path,required=True);p.add_argument('--baseline-work',type=Path,required=True);p.add_argument('--arabic-work',type=Path);p.add_argument('--output',type=Path,required=True);a=p.parse_args();r=score(a.work,a.arabic_oracle,a.loc_original,a.momah_original,a.baseline_work,a.arabic_work);a.output.write_text(json.dumps(r,ensure_ascii=False,indent=2)+'\n');print([(q['source'],[(p['page_no'],p['correct'],p['expected']) for p in q['pages']]) for q in r['results']])
if __name__=='__main__':main()
