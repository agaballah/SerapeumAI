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

def test_atlas_only_maps_words_inside_actual_source_region(monkeypatch):
    from PIL import ImageDraw
    source=Image.new("RGB",(100,60),"white")
    d=ImageDraw.Draw(source)
    for x in (10,16,22):d.rectangle((x,20,x+2,27),fill="black")
    tsv="level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t20\t18\t8\t8\t90\tVAL\n5\t1\t1\t1\t1\t2\t1\t1\t5\t5\t90\tGUTTER\n"
    monkeypatch.setattr(local_ocr,"_recognize_text_and_regions",lambda *a,**k:("VAL GUTTER",tsv))
    words,count=local_ocr._line_atlas_candidates(source,"eng",0,5)
    assert count==1 and len(words)==1 and words[0]["text"]=="VAL"
    assert all(0<=x<=100 for x,y in words[0]["source_polygon_px"])
    assert all(0<=y<=60 for x,y in words[0]["source_polygon_px"])

def test_tesseract_literal_inch_mark_cannot_swallow_following_words():
    lines=['level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext',
           '5\t1\t1\t1\t1\t1\t5\t10\t6\t10\t90\t"',
           '5\t1\t2\t1\t1\t1\t20\t20\t10\t10\t91\t12',
           '5\t1\t3\t1\t1\t1\t30\t30\t12\t10\t92\t6"',
           '5\t1\t4\t1\t1\t1\t60\t40\t12\t10\t93\t900']
    words=local_ocr._parse_regions('\n'.join(lines)+'\n',100,100)
    assert [x['text'] for x in words]==['"','12','6"','900']
    assert [x['bbox_px'] for x in words]==[[5,10,11,20],[20,20,30,30],[30,30,42,40],[60,40,72,50]]
    assert len(words)==4

def test_malformed_ocr_tsv_is_not_silently_merged():
    import pytest
    tsv='level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t20\t20\t20\t20\t90\tbroken\textra\n'
    with pytest.raises(ValueError,match='Malformed OCR TSV row'):
        local_ocr._parse_regions(tsv,100,100)


def test_primary_timeout_does_not_start_second_full_page_pass(monkeypatch):
    import subprocess
    monkeypatch.setattr(local_ocr,"require_languages",lambda *a:None)
    def timed_out(*a,**k):raise subprocess.TimeoutExpired("tesseract",60)
    monkeypatch.setattr(local_ocr,"_recognize_text_and_regions",timed_out)
    def forbidden(*a,**k):raise AssertionError("Repeated full-page call after timeout")
    monkeypatch.setattr(local_ocr,"recognize",forbidden)
    text,region=local_ocr.recognize_evidence(Image.new("RGB",(100,100)),"eng")
    assert not text and region["reason"]=="PRIMARY_OCR_TIME_BUDGET"
