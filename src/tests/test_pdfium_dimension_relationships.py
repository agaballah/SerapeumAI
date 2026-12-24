"""Relationship source proof and ambiguity controls, no quantity authority."""
from copy import deepcopy
from src.application.services.pdfium_dimension_relationships import discover_dimension_relationships
from src.engine.extractors.pdf_written_observation import select_written_text,split_bare_native_token

def path(loc,pts,fill=0):
    return {"source_occurrence":loc,"stroke":not fill,"fill_mode":fill,
            "points":[[i,2 if i==0 else 0,x,100-y,False] for i,(x,y) in enumerate(pts)],
            "visibility":"CLIPPING_NOT_CERTIFIED"}

def input_pair():
    # Source shaft 20--80, left/right outward arrowheads, separate extension strokes.
    paths=[path("0",[(20,40),(80,40)]),path("1",[(26,38.5),(20,40),(26,41.5)],1),
           path("2",[(74,38.5),(80,40),(74,41.5)],1),
           path("3",[(20,37),(20,60)]),path("4",[(80,37),(80,60)])]
    geometry={"status":"PROJECTED_SOURCE_PATHS","source_sha256":"a"*64,"page_no":1,"chunk_set_sha256":"b"*64,
              "page_frame":{"box":[0.,0.,100.,100.],"rotation":0,"size":[100,100]},"paths":paths}
    text={"source_sha":"a"*64,"page_no":1,"coordinate_frame":"pdfium_unrotated_crop_relative_points",
          "page_frame":{"page_box":[0,0,100,100],"rotation_degrees":0},"candidates":[{"literal":"600","bbox":[45,33,55,37],
          "value":"600","unit":"mm","source_char_range":[1,4],"kind":"PRINTED_DIMENSION"}],"unit_notes":[],
          "source_text_origin":"EMBEDDED_TEXT_ORIGIN_UNVERIFIED"}
    return geometry,text

def test_exact_source_relationship_and_duplicate_arrow_occurrences():
    geo,written=input_pair()
    initial=discover_dimension_relationships(geo,written)
    row,=initial["relationships"]
    assert row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" and not row["can_govern_quantity"]
    assert initial["calibration"]=="UNVERIFIED" and initial["visibility"]=="NOT_CERTIFIED"
    duplicate=deepcopy(geo["paths"][1]);duplicate["source_occurrence"]="5";geo["paths"].append(duplicate)
    observed=discover_dimension_relationships(geo,written);row,=observed["relationships"]
    assert row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert len(row["arrow_pairs"])==2 and row["distinct_arrow_geometry_pairs"]==1
    assert {pair[0]["source_occurrence"] for pair in row["arrow_pairs"]}=={"1","5"}
    written["source_dimension_relationships"]=observed
    selected=select_written_text(written,(50,35))
    assert selected["source_dimension_context"]["status"]=="SOURCE_CANDIDATE_FOUND"
    assert selected["engineering_dimension_verified"] is False
    assert selected["source_dimension_context"]["can_govern_quantity"] is False

def test_ambiguous_labels_or_source_identity_held():
    g,w=input_pair();w["candidates"].append({"literal":"599","bbox":[45,43,55,47],"value":"599","unit":"mm","source_char_range":[9,12]})
    row,=discover_dimension_relationships(g,w)["relationships"]
    assert row["status"]=="CONTEXT_HELD" and len(row["label_candidates"])==2
    g["source_sha256"]="c"*64
    assert discover_dimension_relationships(g,w)["reason"]=="SOURCE_IDENTITY_MISMATCH"

def test_exact_discontinuous_numeric_glyphs():
    boxes=[[50,20,55,24],[56,20,61,24],[10,20,15,24],[16,20,21,24]]
    assert split_bare_native_token(0,4,lambda i:boxes[i])==[(0,2),(2,4)]
    normal=[[10,20,15,24],[16,20,21,24],[22,20,27,24]]
    assert split_bare_native_token(0,3,lambda i:normal[i])==[(0,3)]
