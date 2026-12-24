from PIL import Image,ImageDraw
from src.engine.extractors import localized_ocr as r

def _word(text,box,conf=90):
    return {"text":text,"bbox_px":box,"confidence_raw":conf,"source_polygon_px":[box[:2],[box[2],box[1]],box[2:],[box[0],box[3]]],"source_contrast_p95_p05":100,"source_pixel_area":100}

def test_selected_lane_preserves_unique_source_regions_and_holds_conflicts():
    def line(i,angle,text,box,conf):
        return {"region_id":i,"angle":angle,"text":text,"line_confidence":conf,"words":[_word(text,box,conf)]}
    lines=[line("h",0,"حديد",[0,0,20,10],92),line("a",20,"other",[1,1,21,11],91),
           line("v",-90,'6"',[50,50,60,70],88),line("c",0,"45",[100,100,120,110],93),
           line("d",0,"46",[101,100,121,110],91),line("l",0,"bad",[200,200,210,210],29)]
    words,holds=r._select(lines)
    assert [q["text"] for q in words]==["حديد",'6"']
    assert {q["reason"] for q in holds}=={"OVERLAPPING_ROTATED_ALTERNATIVE","CONFLICTING_LOCALIZED_OBSERVATIONS","LOW_LINE_OCR_CONFIDENCE"}
    assert all(q["authority"]=="OCR_REVIEW_ONLY" for q in words)

def test_localized_source_region_has_exact_pixel_provenance_and_selected_lang(monkeypatch):
    im=Image.new("RGB",(600,500),"white");d=ImageDraw.Draw(im)
    for x in (200,212,224):d.rectangle((x,200,x+5,218),fill="black")
    monkeypatch.setattr(r.local_ocr,"require_languages",lambda lang:None)
    def batch(crops,lang,timeout,psm=7):
        assert lang=="eng+ara"
        out=[]
        for c in crops:
            out.append([{"text":"123","confidence_raw":95,"crop_bbox_px":[0,0,min(c.width,20),min(c.height,20)]}])
        return out,"f"*64
    monkeypatch.setattr(r,"_batch",batch)
    result=r.review(im,"eng+ara",budget_seconds=5)
    assert result["authority"]=="OCR_REVIEW_ONLY" and result["baseline_unchanged"]
    assert result["lines"] and result["rgb_pixel_sha256"]==r._digest(im)
    assert all(len(x["crop_rgb_sha256"])==64 for x in result["lines"])
    assert result["languages"]=="eng+ara"

def test_confident_faint_photographic_texture_is_not_selected():
    w=_word("0",[0,0,10,10],97);w["source_contrast_p95_p05"]=20
    chosen,holds=r._select([{"region_id":"a","angle":0,"text":"0","line_confidence":97,"words":[w]}])
    assert not chosen and holds[0]["reason"]=="SOURCE_INK_CONTRAST_OR_PIXEL_HOLD"

def test_transparent_drawing_ocr_canvas_preserves_visible_black_ink():
    from src.engine.extractors.image_extractor import _ocr_canvas
    src=Image.new("RGBA",(20,20),(0,0,0,0))
    ImageDraw.Draw(src).rectangle((5,5,10,10),fill=(0,0,0,255))
    out,receipt=_ocr_canvas(src)
    assert out.getpixel((0,0))==(255,255,255) and out.getpixel((6,6))==(0,0,0)
    assert src.getpixel((0,0))==(0,0,0,0)
    assert receipt["source_original_unchanged"] and len(receipt["source_alpha_sha256"])==64
    opaque=Image.new("RGBA",(5,5),(10,20,30,255))
    out,receipt=_ocr_canvas(opaque)
    assert receipt is None and out.getpixel((0,0))==(10,20,30)


def test_elongated_horizontal_fragment_defers_to_complete_orthogonal_source_word():
    def line(i,angle,text,box,conf):
        return {"region_id":i,"angle":angle,"text":text,"line_confidence":conf,"words":[_word(text,box,conf)]}
    fragment=line("horizontal",0,"8",[10,5,30,50],83)
    vertical=line("vertical",-90,'24"',[11,10,29,41],96)
    words,holds=r._select([fragment,vertical])
    assert [q["text"] for q in words]==['24"']
    assert holds[0]["competing_region_ids"]==["horizontal"]
    assert holds[0]["reason"]=="SOURCE_ORIENTATION_FRAGMENT_SUPERSEDED_REVIEW_ONLY"
    assert words[0]["authority"]=="OCR_REVIEW_ONLY"
    # No displacement of a genuine multi-character or equally confident word.
    for control in [line("horizontal",0,"88",[10,5,30,50],83),line("horizontal",0,"8",[10,5,30,50],95)]:
        words,holds=r._select([control,vertical])
        assert words[0]["text"]==control["text"]
        assert holds[0]["reason"]=="OVERLAPPING_ROTATED_ALTERNATIVE"
    # A different oblique read is not the orthogonal source rule.
    words,holds=r._select([fragment,line("oblique",20,'24"',[11,10,29,41],96)])
    assert words[0]["text"]=="8"
