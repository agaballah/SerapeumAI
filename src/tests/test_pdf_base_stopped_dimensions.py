from copy import deepcopy
from src.tests.test_pdfium_dimension_relationships import path,input_pair
from src.engine.extractors.pdf_base_stopped_dimensions import discover
from src.engine.extractors import pdf_outlined_dimension_review as review


def fixture():
    g,_=input_pair()
    p=[path("0",[(20,37),(20,60)]),path("1",[(80,37),(80,60)]),
       path("2",[(26,40),(44,40)]),path("3",[(56,40),(74,40)]),
       path("4",[(26,38.5),(20,40),(26,41.5),(26,38.5)],2),
       path("5",[(74,38.5),(80,40),(74,41.5),(74,38.5)],2),
       path("6",[(48,37),(50,43),(52,37)])]
    for q in p:q.update(stroke=True,local_dash=[])
    g["paths"]=p;return g


def test_base_stopped_shaft_preserves_both_parts_not_synthetic_line():
    g=fixture();r,=discover(g)
    assert r["arrow_tip_interval"]==[[20,40],[80,40]] and not r["interval_is_painted_shaft"]
    assert [q["source_occurrence"] for q in r["source_shaft_parts"]]==["2","3"]
    assert [q["source_occurrence"] for q in r["glyph_paths"]]==["6"] and not r["can_govern_quantity"]
    hold=review.review(None,g,"eng",allow_notched=False,render_allowed=False)
    assert hold["reason"]=="DOCUMENT_OUTLINED_REVIEW_BUDGET" and hold["geometry_shafts"]==1


def test_missing_extension_or_ink_across_gap_holds():
    g=fixture();g["paths"][0]["visibility"]="EXPLICIT_CLIP_REVIEW_REQUIRED"
    assert not discover(g)
    g=fixture();q=path("7",[(44,40),(56,40)]);q["local_dash"]=[];g["paths"].append(q)
    assert not discover(g)
    g=fixture();g["paths"][5]["source_occurrence"]="10"
    assert not discover(g)


def test_missing_source_glyph_does_not_promote_dimension_guess():
    g=fixture();g["paths"].pop()
    assert not discover(g)
    assert review.review(None,g,"eng",allow_notched=False)["status"]=="NO_QUALIFIED_OUTLINED_SHAFT"


def test_quote_typography_keeps_raw_ocr_and_review_authority():
    c=review._source_mark_candidate({"raw_text":"22”","words":[]})
    assert c["literal"]=='22"' and c["original_ocr"]=="22”" and c["authority"]=="OCR_REVIEW_ONLY"
