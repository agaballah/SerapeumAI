"""Exact native font-map conflict audit plus OCR challenge on visible source.

Oracle: independent fontTools cmap, PDF text-show operands and source-render
visual numeric fields. No font copies published; source-only review evidence.
"""
import collections,csv,hashlib,io,json,sqlite3,sys,unicodedata
from pathlib import Path
from pypdf import PdfReader
from pypdf._cmap import get_encoding
from fontTools.ttLib import TTFont
from PIL import Image

SOURCE='https://i.momah.gov.sa/sites/default/files/2025-07/dlyl-tsmym-mwaqf-alsyarat.pdf'
# All visible body numeric cells (including angles and parenthesized 90),
# manually read on original Poppler 300dpi render; visual left-to-right.
ANCHORS=[('parallel-2way',[360,2305,790,2462],'7'),('parallel-1way',[798,2305,1228,2462],'4'),('parallel-size',[1235,2305,1668,2462],'2.5x6.5'),
 ('angled-2way',[360,2475,790,2698],'7.2'),('angled-1way',[798,2475,1228,2698],'5'),('angled-size',[1235,2475,1668,2698],'5.5x2.8'),
 ('angle-30',[1680,2475,1850,2544],'30'),('angle-45',[1680,2550,1850,2620],'45'),('angle-60',[1680,2630,1850,2698],'60'),
 ('perpendicular-2way',[360,2710,790,2890],'7.50'),('perpendicular-1way',[798,2710,1228,2890],'7.50'),('perpendicular-size',[1235,2710,1668,2890],'5.5x2.8'),('angle-90',[1710,2740,1790,2840],'(90)')]

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def norm(s):
    return ''.join(str(unicodedata.decimal(c)) if c.isdecimal() else '.' if c in '.,،٫' else c.lower() for c in s if not c.isspace() and unicodedata.category(c)!='Cf').replace('×','x')
def score(words,W,H,key):
    checks=[]
    for name,(x,y,X,Y),expected in ANCHORS:
        seen=[w for w in words if x<=sum(w[key][::2])/2*2483/W<=X and y<=sum(w[key][1::2])/2*3510/H<=Y]
        observed=' '.join(w['text'] for w in sorted(seen,key=lambda w:w[key][0]))
        checks.append({'id':name,'box':[x,y,X,Y],'expected':expected,'observed':observed,'exact':norm(observed)==expected})
    return {'expected':len(checks),'matched':sum(q['exact'] for q in checks),'checks':checks}

def run(root):
    w=root/'mounted-final';ops=json.loads((w/'operation-results.json').read_text());assert len(ops)==2
    original=PdfReader(root/'parking.pdf').pages[9];derived=PdfReader(root/'parking-page10.pdf').pages[0]
    assert sha(root/'parking.pdf')=='5ca68ce89a4b38af460fc437e20608c5e86eb35791ad1a8e19ac5d99a9356d8f'
    assert original.get_contents().get_data()==derived.get_contents().get_data()
    assert sha(root/'p300-10.png')==sha(root/'copied-1.png')
    result={'checkpoint':'EV245','status':'OPEN','source_url':SOURCE,'source_sha256':sha(root/'parking.pdf'),'source_physical_page':10,
            'native_page_render_parity_sha256':sha(root/'p300-10.png'),'native_source_content_sha256':hashlib.sha256(original.get_contents().get_data()).hexdigest(),
            'scope':'Official native Page 10 copied with exact content/render and separate explicitly rasterized 300dpi control. Independent fontTools and source glyph operands, not a claim of general OCR quality.'}
    for op in ops:
        p=root/op['file'];project=next(q for q in w.glob('project_*_'+p.stem) if not q.name.endswith('__original'))
        assert op['archive_exact'] and op['independent_restore_exact'] and not op['failed_jobs']
        with sqlite3.connect(next(project.rglob('*.sqlite3')).resolve().as_uri()+'?mode=ro',uri=True) as db:
            assert db.execute('pragma integrity_check').fetchone()[0]=='ok' and not db.execute('pragma foreign_key_check').fetchall()
            meta=json.loads(db.execute('select metadata_json from pdf_pages').fetchone()[0]);facts=db.execute('select fact_type,status from facts').fetchall()
            if p.stem.endswith('-raster'):
                candidate=next(x for x in meta['ocr_candidates']['passes'] if x['strategy']=='PDF_NATIVE_DENSITY_SPARSE')
                primary=meta['ocr_regions'];s=candidate['source_render'];result['raster']={'operation':op,'primary':score(primary['words'],primary['width'],primary['height'],'bbox_px'),'sparse':score(candidate['words'],s['width'],s['height'],'source_render_bbox_px')}
                # Diagnostic Arabic-only full-page sparse raw OCR; not integrated/adopted.
                words=[]
                for r in csv.DictReader(open(root/'ara300.tsv'),delimiter='\t'):
                    if not r['text'].strip():continue
                    x,y,ww,hh=(int(r[k]) for k in ('left','top','width','height'));words.append({'text':r['text'],'box':[x,y,x+ww,y+hh]})
                result['raster']['arabic_only_probe']=score(words,2483,3510,'box')
                continue
            assert meta['evidence_quality']=='NATIVE_FONT_MAPPING_UNVERIFIED'
            assert db.execute('select distinct source_type from doc_blocks').fetchall()==[('pdf_native_mapping_unverified',)]
            assert not any(t not in ('document.page_count','document.block_count','document.has_text','document.profile') for t,_ in facts)
            from src.infra.adapters.pdfium_page_reader import iter_native_text_pages
            content,=db.execute('select text_content from pdf_pages').fetchone();native=meta['text_layer_evidence']['native']
            direct=next(iter(iter_native_text_pages(p))).replace('\r\n','\n').strip()
            assert content[native['char_start']:native['char_end']]==direct
            evidence=meta['native_font_mapping_evidence'];operations=original.get_contents().operations
            fonts=original['/Resources']['/Font'];checked=conflicts=0;perfont={}
            for row in evidence['rows']:
                f=fonts[row['font_resource']].get_object();font=f['/DescendantFonts'][0].get_object()['/FontDescriptor']['/FontFile2'].get_data();tu=f['/ToUnicode'].get_data()
                assert hashlib.sha256(font).hexdigest()==row['font_sha256'] and hashlib.sha256(tu).hexdigest()==row['to_unicode_sha256']
                if row['font_resource'] not in perfont:
                    tt=TTFont(io.BytesIO(font));rev=collections.defaultdict(set)
                    for cp,g in tt.getBestCmap().items():rev[tt.getGlyphID(g)].add(unicodedata.normalize('NFKC',chr(cp)))
                    perfont[row['font_resource']]=rev,get_encoding(f)[1]
                rev,decl=perfont[row['font_resource']];args,operator=operations[row['operation_index']];item=args[0][row['operand_index']] if operator==b'TJ' else args[-1];raw=item.original_bytes
                assert raw.hex()==row['operand_hex'] and operator.decode()==row['operator']
                for glyph in row['glyphs']:
                    off=glyph['byte_offset'];g=int.from_bytes(raw[off:off+2],'big');assert g==glyph['cid_gid']
                    value=glyph['embedded_cmap_unicode_candidate'];assert value is None or rev[g]=={value}
                    assert glyph['declared_unicode']==decl.get(chr(g));checked+=1
                    if glyph['numeric_conflict']:assert value.isdecimal() and (not decl[chr(g)].isdecimal() or unicodedata.decimal(value)!=unicodedata.decimal(decl[chr(g)]));conflicts+=1
            assert conflicts==evidence['numeric_conflict_count']==19
            result['native']={'operation':op,'source_operands_verified':len(evidence['rows']),'source_glyphs_verified':checked,'numeric_conflicts_verified':conflicts,'fact_types':facts,
                         'status':'FONT_CONFLICT_REVIEW_ONLY','source_text_unchanged':True}
    return result

if __name__=='__main__':
    r=run(Path(sys.argv[1]));Path(sys.argv[2]).write_text(json.dumps(r,indent=2,ensure_ascii=False)+'\n');print(r['native']['numeric_conflicts_verified'],[(k,v['matched']) for k,v in r['raster'].items() if isinstance(v,dict) and 'matched' in v])
