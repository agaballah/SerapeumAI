"""Independent OCR uses the already rendered PDF page and never rewrites primary text."""
import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image
from src.engine.extractors import local_ocr,independent_ocr
from src.engine.extractors.pdf_extractor import UniversalPdfExtractor


def _pages(result):
    assert result.success,result.diagnostics
    return [(r['data']['page_no'],r['data']['text_content'],json.loads(r['data']['metadata'])) for r in result.records if r['type']=='pdf_page']


def _fixture(tmp_path):
    import fitz
    img=tmp_path/'scan.png';Image.new('RGB',(200,120),'white').save(img)
    p=tmp_path/'fixture.pdf'
    with fitz.open() as d:
        q=d.new_page(width=300,height=220);q.insert_text((15,30),'Native only engineering note')
        q=d.new_page(width=300,height=220);q.insert_text((15,30),'Native --OCR-- marker');q.insert_image(fitz.Rect(30,60,230,180),filename=str(img))
        q=d.new_page(width=300,height=220);q.insert_image(q.rect,filename=str(img));q.set_rotation(90)
        d.save(p)
    return p


@pytest.mark.parametrize('backend',['pymupdf','pdfium'])
def test_visual_candidate_same_render_native_text_and_rotation(tmp_path,monkeypatch,backend):
    p=_fixture(tmp_path);sha=hashlib.sha256(p.read_bytes()).hexdigest();primary_calls=[];candidate_calls=[]
    monkeypatch.setattr(independent_ocr,'source_candidate_enabled',lambda:True)
    monkeypatch.setattr(local_ocr,'requested_languages',lambda:'eng+ara')
    def primary(image,lang):
        primary_calls.append((image.size,hashlib.sha256(image.convert('RGB').tobytes()).hexdigest(),lang))
        return 'PRIMARY OBSERVATION 875',{'status':'OCR_UNVERIFIED','words':[]}
    def candidate(image):
        h=hashlib.sha256(image.tobytes()).hexdigest();candidate_calls.append((image.size,h))
        return {'status':'UNVERIFIED','authority':'OCR_REVIEW_ONLY','strategy':'INDEPENDENT_RAPIDOCR','width':image.width,'height':image.height,'rgb_pixel_sha256':h,'words':[{'text':'INDEPENDENT 999'}],'table_review':{'status':'NO_COMPLETE_GRID','authority':'OCR_REVIEW_ONLY'}}
    monkeypatch.setattr(local_ocr,'recognize_evidence',primary);monkeypatch.setattr(independent_ocr,'independent_image_candidate',candidate)
    result=UniversalPdfExtractor(page_backend=backend).extract(str(p),{'source_sha256':sha});rows=_pages(result)
    assert len(primary_calls)==len(candidate_calls)==2
    assert [(x[0],x[1]) for x in primary_calls]==candidate_calls and all(x[2]=='eng+ara' for x in primary_calls)
    assert rows[0][1]=='Native only engineering note' and 'ocr_candidates' not in rows[0][2] and 'pdf_independent_ocr_render' not in rows[0][2]
    assert rows[1][1]=='Native --OCR-- marker\n--OCR--\nPRIMARY OBSERVATION 875' and rows[2][1]=='PRIMARY OBSERVATION 875'
    for index,(page,text,meta) in enumerate(rows[1:]):
        render=meta['pdf_independent_ocr_render'];candidate_meta=meta['ocr_candidates']['passes'][0]
        assert render['source_sha256']==sha and render['physical_page_no']==page and render['pdf_page_backend']==backend
        assert render['rgb_pixel_sha256']==candidate_meta['rgb_pixel_sha256']==candidate_calls[index][1]
        assert (render['width'],render['height'])==candidate_calls[index][0]
        assert render['presentation_points_per_pixel']==72/150 and render['page_rotation_degrees']==(90 if index else 0)
        assert meta['ocr_regions']['words']==[] and 'INDEPENDENT' not in text and candidate_meta['authority']=='OCR_REVIEW_ONLY'
        assert meta['text_layer_evidence']['ocr']['status']=='OCR_REVIEW_ONLY'


def test_primary_failure_retains_independent_render_but_not_candidate_text(tmp_path,monkeypatch):
    p=_fixture(tmp_path);sha=hashlib.sha256(p.read_bytes()).hexdigest()
    monkeypatch.setattr(independent_ocr,'source_candidate_enabled',lambda:True)
    def missing(*a):raise RuntimeError('Configured Arabic data unavailable')
    monkeypatch.setattr(local_ocr,'recognize_evidence',missing)
    monkeypatch.setattr(independent_ocr,'independent_image_candidate',lambda im:{'status':'UNVERIFIED','authority':'OCR_REVIEW_ONLY','width':im.width,'height':im.height,'rgb_pixel_sha256':hashlib.sha256(im.tobytes()).hexdigest(),'words':[{'text':'UNVERIFIED 999'}]})
    result=UniversalPdfExtractor(page_backend='pdfium').extract(str(p),{'source_sha256':sha});pages=_pages(result)
    assert result.metadata['partial'] and pages[1][1]=='Native --OCR-- marker' and pages[2][1]==''
    for _,t,m in pages[1:]:
        assert m['evidence_quality']=='OCR_REQUIRED' and m['text_layer_evidence']['ocr']['status']=='OCR_REQUIRED_HELD'
        assert m['ocr_regions']['primary_ocr_failed'] and m['ocr_candidates']['passes'][0]['authority']=='OCR_REVIEW_ONLY'
        assert 'UNVERIFIED 999' not in t and m['pdf_independent_ocr_render']['source_sha256']==sha


def test_independent_candidate_bad_render_does_not_change_primary(tmp_path,monkeypatch):
    p=_fixture(tmp_path);monkeypatch.setattr(independent_ocr,'source_candidate_enabled',lambda:True)
    monkeypatch.setattr(local_ocr,'recognize_evidence',lambda *a:('PRIMARY',{'status':'OCR_UNVERIFIED','words':[]}))
    monkeypatch.setattr(independent_ocr,'independent_image_candidate',lambda im:{'status':'UNVERIFIED','width':im.width,'height':im.height,'rgb_pixel_sha256':'wrong'})
    rows=_pages(UniversalPdfExtractor(page_backend='pdfium').extract(str(p)))
    assert rows[2][1]=='PRIMARY' and rows[2][2]['ocr_candidates']['passes'][0]['status']=='UNAVAILABLE'


def test_primary_scanned_pdf_frame_available_without_independent_engine(tmp_path,monkeypatch):
    p=_fixture(tmp_path);sha=hashlib.sha256(p.read_bytes()).hexdigest()
    monkeypatch.setattr(independent_ocr,"source_candidate_enabled",lambda:False)
    monkeypatch.setattr(local_ocr,"recognize_evidence",lambda im,lang:("PRINTED 200",{"status":"OCR_UNVERIFIED","words":[],"width":im.width,"height":im.height}))
    monkeypatch.setattr("src.engine.extractors.localized_ocr.needs_review",lambda *a:False)
    rows=_pages(UniversalPdfExtractor(page_backend="pdfium").extract(str(p),{"source_sha256":sha}))
    assert "pdf_independent_ocr_render" not in rows[0][2]
    for page,text,meta in rows[1:]:
        frame=meta["pdf_independent_ocr_render"]
        assert frame["source_sha256"]==sha and frame["physical_page_no"]==page
        assert frame["width"]==meta["ocr_regions"]["width"]
        assert "PRINTED 200" in text
        assert not any(q.get("strategy")=="INDEPENDENT_RAPIDOCR" for q in (meta.get("ocr_candidates") or {}).get("passes",[]))
