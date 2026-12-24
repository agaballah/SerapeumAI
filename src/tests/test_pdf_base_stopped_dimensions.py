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


def test_external_opposed_arrows_centered_label_after_and_real_elbow_segment():
    g,_=input_pair()
    p=[path("0",[(40,32),(40,58)]),path("1",[(58,32),(58,58)]),
       path("2",[(34,40),(27,40),(27,47)]),path("3",[(64,40),(71,40)]),
       path("4",[(34,38.5),(40,40),(34,41.5),(34,38.5)],2),
       path("5",[(64,38.5),(58,40),(64,41.5),(64,38.5)],2),
       path("6",[(46,32),(49,38),(52,32)])]
    for q in p:q.update(stroke=True,local_dash=[])
    g["paths"]=p;r,=discover(g)
    assert r["geometry_class"]=="BASE_STOPPED_TRIANGLE_EXTERNAL"
    assert r["source_shaft_parts"][0]["source_segment"]==[0,1]
    assert r["source_shaft_parts"][0]["points"]==[[34,40],[27,40]]
    assert r["glyph_paths"][0]["source_occurrence"]=="6"
    g["paths"][0]["visibility"]="EXPLICIT_CLIP_REVIEW_REQUIRED"
    assert not discover(g)


def test_source_digit_shape_only_matches_identical_topology():
    from src.engine.extractors.pdf_stroke_fraction_review import _similar_digit_shape
    a=[(2,0.,0.,False),(0,1.,0.,False),(0,1.,3.,False),(0,0.,3.,False)]
    b=[(2,0.,0.,False),(0,2.,0.,False),(0,2.,6.,False),(0,0.,6.,False)]
    assert _similar_digit_shape(a,b)
    assert not _similar_digit_shape(a,b,source_mark=True)  # no rescaling a unit mark
    c=list(b);c[2]=(0,3.,5.,False)
    assert not _similar_digit_shape(a,c)
    c=list(b);c[2]=(1,2.,6.,False)
    assert not _similar_digit_shape(a,c)


def test_compound_marker_preserves_actual_subpath_indices_and_holds():
    from src.engine.extractors.pdf_base_stopped_dimensions import compound_marker_pairs
    g,_=input_pair()
    q=path("0",[(26,38.5),(20,40),(26,41.5),(26,38.5),
                (74,38.5),(80,40),(74,41.5),(74,38.5)],2)
    q["stroke"]=False;q["points"][4][1]=2
    q["points"][3][4]=True;q["points"][7][4]=True;g["paths"]=[q]
    r,=compound_marker_pairs(g)
    assert r["source_occurrence"]=="0"
    assert [v["source_segment"] for v in r["arrow_pair"]]==[[0,1,2,3],[4,5,6,7]]
    hold=review.review(None,g,"eng",allow_notched=False)
    assert hold["status"]=="HOLD" and hold["reason"]=="COMPOUND_MARKER_SHAFT_AND_TEXT_REVIEW_REQUIRED"
    q["points"][7][4]=False
    assert not compound_marker_pairs(g)
