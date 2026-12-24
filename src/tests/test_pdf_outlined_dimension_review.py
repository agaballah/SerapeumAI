from types import SimpleNamespace
from PIL import Image
from src.infra.adapters.pdfium_page_reader import PdfiumRaster
from src.engine.extractors import pdf_outlined_dimension_review as r
from src.tests.test_pdfium_dimension_relationships import path,input_pair

def test_outlined_review_retains_source_path_occurrences_and_does_not_promote_ocr(monkeypatch):
    g,w=input_pair()
    g["paths"]=[path("0",[(20,40),(80,40)]),
        path("1",[(20,40),(26,38.5),(25.7,40),(26,41.5)],1),
        path("2",[(80,40),(74,38.5),(74.3,40),(74,41.5)],1),
        path("3",[(20,37),(20,60)]),path("4",[(80,37),(80,60)]),
        path("5",[(49,32),(53,32),(53,37),(49,37)],1)]
    page=SimpleNamespace(get_pixmap=lambda dpi:PdfiumRaster(Image.new("RGB",(417,417),"white")))
    monkeypatch.setattr(r,"_batch",lambda crops,lang:([[{"text":"6\"","bbox_px":[20,20,22,22],"crop_bbox_px":[0,0,2,2]}] for _ in crops],"a"*64))
    d=r.review(page,g,"eng+ara")
    assert d["status"]=="OCR_CANDIDATES_UNVERIFIED" and d["authority"]=="OCR_REVIEW_ONLY"
    assert not d["can_govern_quantity"]
    o,=d["observations"]
    assert o["raw_text"]=='6"' and o["source_path_occurrences"]==["5"]
    assert o["shaft"]["arrow_source_occurrences"]==["1","2"]
    assert "source_char_range" not in o and d["source_sha256"]==g["source_sha256"]

def test_dash_candidate_requires_exact_source_rectangle_between_foot_and_inches():
    meta={"raw_text":"1' _ 6\"","words":[{"text":"1'","crop_bbox_px":[2,5,40,52]},
        {"text":"_","crop_bbox_px":[66,32,86,38]},{"text":"6\"","crop_bbox_px":[110,5,166,52]}],
        "glyph_paths":[{"source_occurrence":"23","filled_rectangle":True,"oriented_crop_bbox_px":[67,32,85,38]}]}
    v=r._source_mark_candidate(meta)
    assert v["literal"]=="1' - 6\"" and v["original_ocr"]==meta["raw_text"]
    assert v["source_mark_occurrences"]==["23"] and v["authority"]=="OCR_REVIEW_ONLY"
    meta["glyph_paths"][0]["filled_rectangle"]=False
    assert r._source_mark_candidate(meta) is None
    meta["glyph_paths"][0].update(filled_rectangle=True,oriented_crop_bbox_px=[67,46,85,52])
    assert r._source_mark_candidate(meta) is None

def test_outlined_review_corrupt_raw_candidate_holds_not_whole_pdf_failure():
    ans=r.from_capture(None,{"status":"RAW_VECTOR_CAPTURED","chunk_set_sha256":"a"*64},
       [{"data":{"raw":"broken-json","derivative_sha256":"b"*64}}],"eng")
    assert ans["status"]=="HOLD" and ans["authority"]=="OCR_REVIEW_ONLY"
