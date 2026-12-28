"""Independent OCR source route is advisory, bounded and fail-closed."""
import json
from PIL import Image
import pytest
from src.engine.extractors import independent_ocr, local_ocr
from src.engine.extractors.image_extractor import ImageExtractor


def test_source_override_cannot_activate_in_frozen_app(monkeypatch):
    monkeypatch.setenv('SERAPEUM_RAPID_OCR_SOURCE_ASSETS','not-an-approved-directory')
    monkeypatch.setattr(independent_ocr.sys,'frozen',True,raising=False)
    assert independent_ocr.independent_image_candidate(Image.new('RGB',(100,100))) is None


def test_model_integrity_hold_prevents_worker_launch(tmp_path,monkeypatch):
    monkeypatch.setenv('SERAPEUM_RAPID_OCR_SOURCE_ASSETS',str(tmp_path))
    for name in independent_ocr.PINS:(tmp_path/name).write_bytes(b'not pinned data')
    def forbidden(*a,**k):raise AssertionError('Tampered assets must not launch a worker')
    monkeypatch.setattr(independent_ocr.subprocess,'run',forbidden)
    result=independent_ocr.independent_image_candidate(Image.new('RGB',(40,40)))
    assert result['status']=='UNAVAILABLE' and result['authority']=='OCR_REVIEW_ONLY'
    assert 'identity mismatch' in result['reason']


def test_geometry_identity_gate():
    row={'text':'875','confidence_raw':.9,'source_polygon_px':[[1,2],[10,2],[10,15],[1,15]],'bbox_px':[1,2,10,15],
         'block':1,'paragraph':1,'line':1,'word':1}
    independent_ocr._validate_observation(row,20,20,False)
    with pytest.raises(ValueError,match='bounding box'):
        independent_ocr._validate_observation({**row,'bbox_px':[2,2,10,15]},20,20,False)
    with pytest.raises(ValueError,match='disposition'):
        independent_ocr._validate_observation(row,9,20,False)
    independent_ocr._validate_observation({**row,'reason':'OUTSIDE_SOURCE_PIXELS'},9,20,True)


def test_independent_ocr_cannot_replace_primary_or_auto_promote(tmp_path,monkeypatch):
    path=tmp_path/'source.png';Image.new('RGB',(50,40),'white').save(path)
    primary={'status':'OCR_UNVERIFIED','width':50,'height':40,'words':[]}
    monkeypatch.setattr(local_ocr,'requested_languages',lambda:'eng+ara')
    monkeypatch.setattr(local_ocr,'recognize_evidence',lambda *a:('850',primary))
    monkeypatch.setattr(local_ocr,'recognize_image_candidates',lambda *a:{'status':'OCR_CANDIDATES_UNVERIFIED','width':50,'height':40,'passes':[]})
    candidate={'status':'UNVERIFIED','strategy':'INDEPENDENT_RAPIDOCR','authority':'OCR_REVIEW_ONLY','words':[{'text':'875'}]}
    monkeypatch.setattr(independent_ocr,'independent_image_candidate',lambda *a,**k:candidate)
    r=ImageExtractor().extract(str(path));row=r.records[0]['data'];meta=row['metadata']
    assert row['text_content']=='850' and meta['ocr_regions']==primary and meta['evidence_quality']=='OCR_UNVERIFIED'
    assert meta['ocr_candidates']['passes']==[candidate]
    assert not r.metadata['partial']


def test_incumbent_unavailable_disposition_preserved(tmp_path,monkeypatch):
    path=tmp_path/'source.png';Image.new('RGB',(50,40),'white').save(path)
    monkeypatch.setattr(local_ocr,'requested_languages',lambda:'eng+ara')
    monkeypatch.setattr(local_ocr,'recognize_evidence',lambda *a:('850',{'status':'OCR_UNVERIFIED','words':[]}))
    monkeypatch.setattr(local_ocr,'recognize_image_candidates',lambda *a,**k:{'status':'UNAVAILABLE','reason':'incumbent timeout','passes':[]})
    monkeypatch.setattr(independent_ocr,'independent_image_candidate',lambda *a,**k:{'status':'UNAVAILABLE','strategy':'INDEPENDENT_RAPIDOCR','reason':'asset missing','words':[]})
    row=ImageExtractor().extract(str(path)).records[0]['data'];candidate=row['metadata']['ocr_candidates']
    assert candidate['incumbent_candidate_disposition']['reason']=='incumbent timeout'
    assert candidate['passes'][0]['reason']=='asset missing' and row['text_content']=='850'


def test_table_candidate_geometry_and_non_authority():
    from src.engine.extractors.raster_table_candidates import validate_table_receipt,FONT_PINS,ARABIC_MODEL_SHA
    from copy import deepcopy
    bands=[[0,1,0,100],[40,41,0,100],[90,91,0,100]]
    glyph={'authority':'OCR_REVIEW_ONLY','status':'UNVERIFIED_GLYPH_CANDIDATE','distance_is_not_certified_confidence':True,
           'visual_order_candidate':'1','normalized_number_candidate':'1','unit_symbol_candidate':None,
           'glyphs':[{'box_px':[8,8,13,17],'candidates':[{'canonical_symbol':'1','font':'DejaVuSans.ttf','distance':.01},{'canonical_symbol':'7','font':'DejaVuSans.ttf','distance':.02}]}]}
    line={'source_box_px':[6,6,20,20],'authority':'OCR_REVIEW_ONLY','raw_text_candidates':['١'],'confidence_raw':[.8],'numeric_glyph_candidate':glyph}
    row={'status':'UNVERIFIED_TABLE_CANDIDATES','authority':'OCR_REVIEW_ONLY','schema':'raster-ruled-grid/v1','arabic_recognition_model_sha256':ARABIC_MODEL_SHA,'font_sha256':FONT_PINS,'geometry_holds':[],
         'grids':[{'intersection_status':'COMPLETE_RECTANGULAR_SUBGRID','horizontal_bands':bands,'vertical_bands':bands,'cells':[{'row':1,'col':1,'box_px':[3,3,39,39],'lines':[line]}]}]}
    validate_table_receipt(row,101,101)
    bad=deepcopy(row);bad['grids'][0]['cells'][0]['lines'][0]['numeric_glyph_candidate']['normalized_number_candidate']='7'
    with pytest.raises(ValueError,match='normalization'):validate_table_receipt(bad,101,101)
    bad=deepcopy(row);bad['grids'][0]['cells'][0]['lines'][0]['source_box_px']=[0,0,100,100]
    with pytest.raises(ValueError,match='source box'):validate_table_receipt(bad,101,101)
    bad=deepcopy(row);bad['authority']='CERTIFIED_FACT'
    with pytest.raises(ValueError,match='authority'):validate_table_receipt(bad,101,101)


def test_numeric_comparison_flags_conflict_without_selecting_truth():
    from src.engine.extractors.raster_table_candidates import compare_numeric_readings
    glyph={'normalized_number_candidate':'9.8','unit_symbol_candidate':None,'glyphs':[{'distance_margin':.001}]}
    c=compare_numeric_readings(['٢،٨'],glyph)
    assert c['status']=='CONFLICT_REVIEW_REQUIRED' and c['ocr_normalized_number_candidate']=='2.8' and c['glyph_normalized_number_candidate']=='9.8'
    assert c['minimum_template_distance_margin']==.001 and not c['can_govern_truth']
    glyph['normalized_number_candidate']='2.8';glyph['unit_symbol_candidate']='م'
    assert compare_numeric_readings(['٢،٨'],glyph)['status']=='UNIT_EVIDENCE_DIFFERS_REVIEW_REQUIRED'
    assert compare_numeric_readings(['٢،٨ م'],glyph)['status']=='AGREE_UNVERIFIED'
    assert compare_numeric_readings(['unclear'],glyph)['status']=='SINGLE_OR_UNPARSED_READING_REVIEW_REQUIRED'
