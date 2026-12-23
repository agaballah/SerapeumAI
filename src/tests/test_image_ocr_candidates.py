from PIL import Image
from src.engine.extractors import local_ocr
from src.engine.extractors.image_extractor import ImageExtractor

def test_inverse_rotation_and_source_scale():
    r=local_ocr._map_candidate_box([10,20,30,40],(100,60),(200,120),(200,120),0)
    assert r[0]==[5,10,15,20]
    r=local_ocr._map_candidate_box([20,140,40,180],(100,60),(200,120),(120,200),90)
    assert r[0]==[10,10,30,20]
    assert local_ocr._map_candidate_box([0,0,1,1],(100,100),(100,100),(142,142),45) is None

def test_candidates_are_separate_and_configuration_language_baseline_unchanged(tmp_path,monkeypatch):
    image=tmp_path/'plan.png';Image.new('RGB',(100,80),'white').save(image)
    primary={"status":"OCR_UNVERIFIED","words":[{"text":"900","bbox_px":[10,10,20,20]}]}
    monkeypatch.setattr(local_ocr,'requested_languages',lambda:'eng+ara')
    monkeypatch.setattr(local_ocr,'recognize_evidence',lambda image,lang:('900',primary))
    monkeypatch.setattr(local_ocr,'require_languages',lambda lang:None)
    tsv='level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t20\t20\t20\t20\t90\t800\n'
    calls=[]
    def mocked(image,lang,timeout,psm):
        calls.append((image.size,lang,psm))
        return '800',tsv
    monkeypatch.setattr(local_ocr,'_recognize_text_and_regions',mocked)
    result=ImageExtractor().extract(str(image))
    data=result.records[0]['data']; assert data['text_content']=='900'
    assert data['metadata']['ocr_regions']==primary
    c=data['metadata']['ocr_candidates'];assert c['status']=='OCR_CANDIDATES_UNVERIFIED'
    assert c['passes'][0]['words'][0]['bbox_px']==[10,10,20,20]
    assert all(x[1]=='eng' for x in calls)
    assert c['passes'][0]['words'][0]['text']=='800'
    assert data['metadata']['ocr_languages']=='eng+ara'
    assert data['metadata']['evidence_quality']=='OCR_UNVERIFIED'

def test_candidate_budget_and_arabic_only(monkeypatch):
    monkeypatch.setattr(local_ocr,'require_languages',lambda lang:None)
    c=local_ocr.recognize_image_candidates(Image.new('RGB',(100,80)), 'ara',budget_seconds=0)
    assert all(x['status']=='NOT_RUN' and x['languages']=='ara' for x in c['passes'])
