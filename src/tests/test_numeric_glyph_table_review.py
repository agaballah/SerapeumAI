from PIL import Image
from src.engine.extractors import numeric_glyph_table_review as review


def test_source_review_is_optional_and_frozen_never_uses_override(monkeypatch,tmp_path):
    monkeypatch.delenv('SERAPEUM_NUMERIC_GLYPH_SOURCE_FONTS',raising=False)
    image=Image.new('RGB',(100,100),'white')
    assert review.source_numeric_glyph_candidate(image) is None
    monkeypatch.setenv('SERAPEUM_NUMERIC_GLYPH_SOURCE_FONTS',str(tmp_path))
    result=review.source_numeric_glyph_candidate(image)
    assert result['status']=='UNAVAILABLE' and not result['can_govern_truth'] and not result['rows']
    monkeypatch.setattr(review.sys,'frozen',True,raising=False)
    assert review.source_numeric_glyph_candidate(image) is None


def test_numeric_review_is_separate_from_primary_image_text(monkeypatch,tmp_path):
    from src.engine.extractors.image_extractor import ImageExtractor
    from src.engine.extractors import local_ocr
    p=tmp_path/'scan.png';Image.new('RGB',(100,100),'white').save(p)
    primary={'status':'OCR_UNVERIFIED','words':[]}
    monkeypatch.setattr(local_ocr,'requested_languages',lambda:'eng+ara')
    monkeypatch.setattr(local_ocr,'recognize_evidence',lambda *a:('0',primary))
    monkeypatch.setattr(local_ocr,'recognize_image_candidates',lambda *a:{'status':'OCR_CANDIDATES_UNVERIFIED','passes':[]})
    candidate={'strategy':'SOURCE_NUMERIC_GLYPH_TABLE','status':'UNVERIFIED','authority':'OCR_REVIEW_ONLY','words':[],'rows':[{'hypotheses':[{'script':'ARABIC_INDIC','visual_order_candidate':'5'},{'script':'LATIN','visual_order_candidate':'0'}]}],'can_govern_truth':False}
    monkeypatch.setattr(review,'source_numeric_glyph_candidate',lambda *a:candidate)
    data=ImageExtractor().extract(str(p)).records[0]['data']
    assert data['text_content']=='0' and data['metadata']['ocr_regions']==primary
    assert data['metadata']['ocr_candidates']['passes']==[candidate]


def test_grid_split_requires_complete_thin_divider():
    import pytest
    np=pytest.importorskip('numpy')
    g=np.full((60,80),255,dtype='uint8');g[:,39:41]=0
    assert review._split_cell(g,[0,0,80,60])==[[0,0,37,60],[43,0,80,60]]
    g[:20,39:41]=255
    assert review._split_cell(g,[0,0,80,60])==[[0,0,80,60]]
