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

def test_diagonal_source_glyph_orientation_required():
    import math
    g,w=input_pair()
    # Endpoints (20,60),(80,30) and exact filled triangles directed along shaft.
    a,b=[20,60],[80,30];length=math.dist(a,b);u=[(b[k]-a[k])/length for k in (0,1)];n=[-u[1],u[0]]
    def add(p,x,y):return [p[k]+x*u[k]+y*n[k] for k in (0,1)]
    g["paths"]=[path("0",[a,b]),path("1",[add(a,6,-1.5),a,add(a,6,1.5)],1),
                path("2",[add(b,-6,-1.5),b,add(b,-6,1.5)],1),
                path("3",[(20,57),(20,72)]),path("4",[(80,27),(80,42)])]
    mid=[50,45];boxes=[]
    for i,x in enumerate((-5,0,5)):
        cx,cy=add(mid,x,-5)
        boxes.append({"source_char_index":i+1,"literal":"600"[i],"bbox":[cx-2,cy-2,cx+2,cy+2]})
    w["candidates"][0].update(source_glyph_boxes=boxes,
        bbox=[min(g["bbox"][0] for g in boxes),min(g["bbox"][1] for g in boxes),max(g["bbox"][2] for g in boxes),max(g["bbox"][3] for g in boxes)])
    row,=discover_dimension_relationships(g,w)["relationships"]
    assert row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" and row["shaft"]["axis"] is None
    assert not row["can_govern_quantity"]
    del w["candidates"][0]["source_glyph_boxes"]
    held,=discover_dimension_relationships(g,w)["relationships"]
    assert held["status"]=="CONTEXT_HELD"

def test_external_arrow_tails_preserve_unpainted_interval():
    g,w=input_pair();g["paths"]=[
        path("0",[(5,40),(20,40)]),path("1",[(35,40),(55,40)]),
        path("2",[(14,38.5),(20,40),(14,41.5)],1),path("3",[(41,38.5),(35,40),(41,41.5)],1),
        path("4",[(20,37),(20,60)]),path("5",[(35,37),(35,60)])]
    w["candidates"][0]["bbox"]=[40,33,51,37]
    row,=discover_dimension_relationships(g,w)["relationships"]
    assert row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert row["geometry_class"]=="EXTERNAL_ARROW_TAILS" and row["shaft"] is None
    assert row["arrow_tip_interval"]==[[20,40],[35,40]] and not row["interval_is_painted_shaft"]
    assert not row["can_govern_quantity"]


def test_filled_bar_tick_relation_preserves_source_crossing():
    g,w=input_pair()
    g["paths"]=[path("bar",[(19,39.8),(81,39.8),(81,40.2),(19,40.2),(19,39.8)],1),
        path("l1",[(16,44),(20,40)]),path("l2",[(20,40),(24,36)]),
        path("r1",[(76,44),(80,40)]),path("r2",[(80,40),(84,36)]),
        path("e1",[(20,37),(20,60)]),path("e2",[(80,37),(80,60)])]
    row,=discover_dimension_relationships(g,w)["relationships"]
    assert row["geometry_class"]=="FILLED_BAR_TICK_MARKS"
    assert row["arrow_tip_interval"]==[[20,40],[80,40]]
    assert row["source_painted_bar"]["source_occurrence"]=="bar"
    assert row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert not row["can_govern_quantity"]
    del g["paths"][4]
    assert discover_dimension_relationships(g,w)["relationships"]==[]


def test_positioned_newline_digits_are_spatially_bounded():
    from src.engine.extractors.pdf_written_observation import positioned_newline_digit_groups
    text="3\r\n2\r\n5\r\n0"
    boxes={i:[10,y,14,y+4] for i,y in zip((0,3,6,9),(10,15,20,25))}
    assert list(positioned_newline_digit_groups(text,boxes.__getitem__))==[[0,3,6,9]]
    boxes[6]=[50,50,54,54];boxes[9]=[50,55,54,59]
    assert list(positioned_newline_digit_groups(text,boxes.__getitem__))==[[0,3],[6,9]]


def test_two_triangle_gapped_shaft_requires_exact_source_primitives():
    g,w=input_pair()
    def tick(loc,x,y):
        v=[(x+1.68,y-1.32),(x+1.32,y-1.68),(x-1.32,y+1.68),
           (x+1.68,y-1.32),(x+1.32,y-1.68),(x-1.32,y+1.68),
           (x-1.68,y+1.32),(x+1.32,y-1.68)]
        p=path(loc,v,2);p["stroke"]=True
        for i in (0,4):p["points"][i][1]=2
        for i in (3,7):p["points"][i][4]=True
        return p
    g["paths"]=[path("0",[(20,40),(44,40)]),path("1",[(56,40),(80,40)]),
                tick("2",20,40),tick("3",80,40),path("4",[(20,37),(20,60)]),path("5",[(80,37),(80,60)])]
    w["candidates"][0]["bbox"]=[45,38,55,42]
    r,=discover_dimension_relationships(g,w)["relationships"]
    assert r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert r["arrow_tip_interval"]==[[20,40],[80,40]]
    assert r["unpainted_gap"]==[[44,40],[56,40]]
    assert [s["source_occurrence"] for s in r["source_painted_shaft_parts"]]==["0","1"]
    assert not r["interval_is_painted_shaft"] and not r["can_govern_quantity"]
    for i in (1,2,4):
        broken=deepcopy(g);del broken["paths"][i]
        assert not discover_dimension_relationships(broken,w)["relationships"]
    dashed=deepcopy(g);dashed["paths"][0]["local_dash"]=[2,2]
    assert not discover_dimension_relationships(dashed,w)["relationships"]
    duplicate=deepcopy(w);duplicate["candidates"].append({**w["candidates"][0],"source_char_range":[10,13]})
    assert all(r["status"]!="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for r in discover_dimension_relationships(g,duplicate)["relationships"])


def test_thin_stroked_shaft_and_thick_split_ticks_are_source_supported():
    g,w=input_pair()
    def styled(loc,pts,width):
        return {**path(loc,pts),"local_stroke_width":width,"local_dash":[],
                "object_matrix_in_pdf_space":[1.,0.,0.,1.,0.,0.]}
    g["paths"]=[styled("shaft",[(14,40),(86,40)],.24),
        styled("l1",[(16,44),(20,40)],1.2),styled("l2",[(20,40),(24,36)],1.2),
        styled("r1",[(76,44),(80,40)],1.2),styled("r2",[(80,40),(84,36)],1.2),
        styled("e1",[(20,37),(20,60)],.24),styled("e2",[(80,37),(80,60)],.24)]
    result=discover_dimension_relationships(g,w)
    row,=result["relationships"]
    assert row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert row["geometry_class"]=="STROKED_SHAFT_SPLIT_THICK_TICKS"
    assert row["arrow_tip_interval"]==[[20,40],[80,40]]
    assert row["source_painted_shaft"]["points"]==[[14,40],[86,40]]
    assert not row["interval_is_painted_shaft"] and not row["can_govern_quantity"]
    for i in (1,4,5):
        missing=deepcopy(g);del missing["paths"][i]
        assert not discover_dimension_relationships(missing,w)["relationships"]
    for field,value in (("local_dash",[1,1]),("local_stroke_width",1.2),("object_matrix_in_pdf_space",[2,0,0,1,0,0])):
        wrong=deepcopy(g);wrong["paths"][0][field]=value
        assert not discover_dimension_relationships(wrong,w)["relationships"]
    double=deepcopy(w);double["candidates"].append({**w["candidates"][0],"source_char_range":[8,11]})
    row,=discover_dimension_relationships(g,double)["relationships"]
    assert row["status"]=="CONTEXT_HELD"


def test_gapped_filled_arrow_pairs_preserve_source_and_hold_ambiguity():
    g,w=input_pair()
    g["paths"][0:1]=[path("lshaft",[(20,40),(44,40)]),path("rshaft",[(56,40),(80,40)])]
    w["candidates"][0]["bbox"]=[45,38,55,42]
    row,=discover_dimension_relationships(g,w)["relationships"]
    assert row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert row["geometry_class"]=="GAPPED_NATIVE_SHAFT_FILLED_ARROWS"
    assert row["arrow_tip_interval"]==[[20,40],[80,40]]
    assert row["unpainted_gap"]==[[44,40],[56,40]]
    assert [x["source_occurrence"] for x in row["source_painted_shaft_parts"]]==["lshaft","rshaft"]
    assert not row["interval_is_painted_shaft"] and not row["can_govern_quantity"]
    for i in (0,1,2,4):
        broken=deepcopy(g);del broken["paths"][i]
        assert not any(r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for r in discover_dimension_relationships(broken,w)["relationships"])
    for box in ([45,20,55,24],[12,38,17,42],[33,38,67,42]):
        misplaced=deepcopy(w);misplaced["candidates"][0]["bbox"]=box
        assert not any(r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for r in discover_dimension_relationships(g,misplaced)["relationships"])
    dash=deepcopy(g);dash["paths"][0]["local_dash"]=[2,2]
    assert not discover_dimension_relationships(dash,w)["relationships"]
    ink=deepcopy(g);ink["paths"].append(path("inside-gap",[(48,40),(52,40)]))
    assert not discover_dimension_relationships(ink,w)["relationships"]
    collision=deepcopy(w);collision["candidates"].append({**w["candidates"][0],"source_char_range":[9,12]})
    assert all(x["status"]!="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for x in discover_dimension_relationships(g,collision)["relationships"])
    alternative=deepcopy(w);label=alternative["candidates"].pop()
    label["kind"]="PRINTED_VARIABLE_DIMENSION_EXPRESSION";alternative["conditional_dimension_observations"]=[label]
    row,=discover_dimension_relationships(g,alternative)["relationships"]
    assert row["status"]=="CONTEXT_HELD_CONDITIONAL_DIMENSION"


def test_gapped_chain_common_junction_is_not_cross_joined():
    g,w=input_pair()
    g["paths"]=[path("a",[(8,40),(20,40)]),path("b",[(30,40),(45,40)]),
       path("c",[(45,40),(61,40)]),path("d",[(71,40),(94,40)]),
       path("a1",[(14,38.5),(8,40),(14,41.5)],1),path("b1",[(39,38.5),(45,40),(39,41.5)],1),
       path("c1",[(51,38.5),(45,40),(51,41.5)],1),path("d1",[(88,38.5),(94,40),(88,41.5)],1),
       *[path("e"+str(x),[(x,37),(x,60)]) for x in (8,45,94)]]
    w["candidates"]=[{**w["candidates"][0],"bbox":[21,38,29,42],"source_char_range":[1,4]},
                     {**w["candidates"][0],"bbox":[62,38,70,42],"source_char_range":[5,8]}]
    rows=[x for x in discover_dimension_relationships(g,w)["relationships"] if x["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"]
    assert [x["arrow_tip_interval"] for x in rows]==[[[8,40],[45,40]],[[45,40],[94,40]]]
    assert [x["arrow_pairs"][0][1]["source_occurrence"] for x in rows]==["b1","d1"]


def test_external_arrow_inline_label_ends_at_observed_tail():
    g,w=input_pair()
    g["paths"]=[path("0",[(5,40),(20,40)]),path("1",[(35,40),(55,40)]),
        path("2",[(14,38.5),(20,40),(14,41.5)],1),path("3",[(41,38.5),(35,40),(41,41.5)],1),
        path("4",[(20,37),(20,60)]),path("5",[(35,37),(35,60)])]
    w["candidates"][0]["bbox"]=[56,38,63,42]
    row,=discover_dimension_relationships(g,w)["relationships"]
    assert row["geometry_class"]=="EXTERNAL_ARROW_TAILS" and row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert row["arrow_tip_interval"]==[[20,40],[35,40]]
    assert not row["interval_is_painted_shaft"] and not row["can_govern_quantity"]
    w["candidates"][0]["bbox"]=[64,38,71,42]
    assert not discover_dimension_relationships(g,w)["relationships"]
    w["candidates"][0].update(bbox=[56,38,63,42],kind="BARE_NATIVE_NUMBER",unit=None)
    assert not discover_dimension_relationships(g,w)["relationships"]

def test_filled_notched_arrow_exact_duplicate_shafts_and_oblique_extensions():
    g,w=input_pair()
    g["paths"]=[path("0",[(20,40),(80,40)]),
        path("1",[(20,40),(26,38.5),(25.7,40),(26,41.5)],1),
        path("2",[(80,40),(74,38.5),(74.3,40),(74,41.5)],1),
        path("3",[(16,34),(24,46)]),path("4",[(76,34),(84,46)]),
        path("5",[(20,40),(80,40)])]
    r,=discover_dimension_relationships(g,w)["relationships"]
    assert r["geometry_class"]=="PAINTED_NOTCHED_ARROW_SHAFT"
    assert r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert r["distinct_arrow_geometry_pairs"]==1
    assert all(r["extension_candidates"])
    assert {x["source_occurrence"] for x in r["shaft"]["equivalent_source_segments"]}=={"0","5"}
    assert len(r["arrow_pairs"][0][0]["vertices"])==4
    assert not r["can_govern_quantity"]
    # Convex quadrilateral is not a notched arrow.
    g["paths"][1]=path("1",[(20,40),(26,38.5),(26.8,40),(26,41.5)],1)
    assert not any(x.get("geometry_class")=="PAINTED_NOTCHED_ARROW_SHAFT" for x in discover_dimension_relationships(g,w)["relationships"])

def test_external_arrow_tails_can_contain_centered_native_dimension_in_empty_interval():
    g,w=input_pair()
    g["paths"]=[path("0",[(5,40),(20,40)]),path("1",[(35,40),(55,40)]),
        path("2",[(14,38.5),(20,40),(14,41.5)],1),path("3",[(41,38.5),(35,40),(41,41.5)],1),
        path("4",[(20,37),(20,60)]),path("5",[(35,37),(35,60)])]
    w["candidates"][0].update(bbox=[23,38,32,42],kind="PRINTED_DIMENSION")
    row,=discover_dimension_relationships(g,w)["relationships"]
    assert row["geometry_class"]=="EXTERNAL_ARROW_TAILS"
    assert row["arrow_tip_interval"]==[[20,40],[35,40]] and not row["interval_is_painted_shaft"]
    assert row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    g["paths"].append(path("6",[(24,40),(30,40)]))
    assert not any(r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for r in discover_dimension_relationships(g,w)["relationships"])

def test_qualified_native_inline_gap_preserves_numeric_and_full_label_spans():
    geo,w=input_pair()
    # Label's actual numeric glyphs are left of centre; its printed
    # qualifier fills the rest of the gap.
    geo["paths"][0]=path("0",[(20,40),(39,40)])
    geo["paths"].append(path("9",[(64,40),(80,40)]))
    label=w["candidates"][0]
    label.update(literal='8"',bbox=[40,38,45,42],source_dimension_qualifier={
        "literal":" norm.","axis":0,"combined_bbox":[40,38,63,42],"status":"SOURCE_BASELINE_QUALIFIER_REVIEW_ONLY",
        "source_char_range":[4,10],"source_glyph_boxes":[],"can_govern_quantity":False})
    rows=discover_dimension_relationships(geo,w)["relationships"]
    r=next(q for q in rows if q.get("geometry_class")=="GAPPED_NATIVE_SHAFT_FILLED_ARROWS")
    assert r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert r["label_candidates"][0]["bbox"]==[40,38,45,42]
    assert r["label_candidates"][0]["source_dimension_qualifier"]["combined_bbox"]==[40,38,63,42]
    invalid=deepcopy(w);invalid["candidates"][0]["source_dimension_qualifier"]["axis"]=1
    assert not any(q.get("geometry_class")=="GAPPED_NATIVE_SHAFT_FILLED_ARROWS" and q["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for q in discover_dimension_relationships(geo,invalid)["relationships"])

def test_perpendicular_leader_requires_source_dot_and_qualified_label():
    geo,w=input_pair()
    # Actual fill circle drawn through four cubic Bezier segments.
    x,y,r=50.,40.,1.5;k=.55228475*r
    vertices=[(x+r,y),(x+r,y-k),(x+k,y-r),(x,y-r),(x-k,y-r),(x-r,y-k),(x-r,y),
              (x-r,y+k),(x-k,y+r),(x,y+r),(x+k,y+r),(x+r,y+k),(x+r,y)]
    dot={"source_occurrence":"6","stroke":False,"fill_mode":1,
         "points":[[i,2 if i==0 else 1,a,100-b,i==12] for i,(a,b) in enumerate(vertices)],
         "visibility":"CLIPPING_NOT_CERTIFIED"}
    geo["paths"] += [path("5",[(50,40),(50,23)]),dot]
    label=w["candidates"][0]
    label.update(literal='8"',bbox=[48,16,52,21],source_dimension_qualifier={
        "literal":" norm.","axis":1,"combined_bbox":[47,6,53,21],"status":"SOURCE_BASELINE_QUALIFIER_REVIEW_ONLY",
        "source_char_range":[4,10],"source_glyph_boxes":[],"can_govern_quantity":False})
    row=discover_dimension_relationships(geo,w)["relationships"][0]
    assert row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert row["source_label_leader"][0]["dot"]["source_occurrence"]=="6"
    assert row["source_label_leader"][0]["leader"]["source_occurrence"]=="5" and not row["can_govern_quantity"]
    missing=deepcopy(geo);missing["paths"].pop()
    assert discover_dimension_relationships(missing,w)["relationships"][0]["status"]=="CONTEXT_HELD"
    missing_qualifier=deepcopy(w);del missing_qualifier["candidates"][0]["source_dimension_qualifier"]
    assert discover_dimension_relationships(geo,missing_qualifier)["relationships"][0]["status"]=="CONTEXT_HELD"

def _curve_source(loc,control):
    return {"source_occurrence":str(loc),"stroke":True,"fill_mode":0,"local_dash":[],
            "local_stroke_width":.24,"object_matrix_in_pdf_space":[1,0,0,1,0,0],"visibility":"CLIPPING_NOT_CERTIFIED",
            "points":[[i,2 if i==0 else 1,x,100-y,False] for i,(x,y) in enumerate(control)]}

def _curved_group(tip=(20,40),direction=-1,base_id=10):
    # Closed outline assembled from three independently painted cubic
    # source curves and a directly observed degenerate tip closure.
    x,y=tip;d=-direction
    def p(a,b):return x+d*a,y+b
    cap=[p(3.3,-.55),p(3.03,-.25),p(3.03,.25),p(3.3,.55)]
    leg1=[p(0,0),p(1.1,0),p(2.2,.18),p(3.3,.55)]
    leg2=[p(3.3,-.55),p(2.2,-.18),p(1.1,0),p(0,0)]
    return [_curve_source(base_id+i,c) for i,c in enumerate([cap,leg1,leg2,[p(0,0)]*4])]

def test_curved_outline_marker_uses_actual_source_cubics_and_holds_ambiguity():
    from src.application.services.pdfium_dimension_relationships import _curved_stroke_arrow
    paths=_curved_group()
    a=_curved_stroke_arrow(paths,lambda q:[q[2],100-q[3]])
    assert a["marker_type"]=="OBSERVED_CURVED_STROKE_ARROW"
    assert a["source_occurrences"]==["10","11","12","13"] and a["tip"]==[20,40]
    bad=deepcopy(paths);bad[2]["points"][-1][2]+=1
    assert _curved_stroke_arrow(bad,lambda q:[q[2],100-q[3]]) is None
    bad=deepcopy(paths);bad[1]["local_dash"]=[1,2]
    assert _curved_stroke_arrow(bad,lambda q:[q[2],100-q[3]]) is None
    bad=deepcopy(paths);bad[3]["source_occurrence"]="14"
    assert _curved_stroke_arrow(bad,lambda q:[q[2],100-q[3]]) is None

def test_actual_curved_markers_link_transverse_label_only_with_extension_evidence():
    g,w=input_pair()
    g["paths"]=[path("0",[(20,40),(43,40)]),path("1",[(57,40),(80,40)]),
                path("2",[(20,37),(20,60)]),path("3",[(80,37),(80,60)])]+_curved_group()+_curved_group((80,40),1,20)
    label=w["candidates"][0]
    label.update(literal="6''",value="6",unit="in",bbox=[48,34,52,46],
                 source_glyph_boxes=[{"literal":"6","source_char_index":1,"bbox":[48,34,52,37]},
                    {"literal":"'","source_char_index":2,"bbox":[48,39,49,42]},
                    {"literal":"'","source_char_index":3,"bbox":[48,43,49,46]}])
    rows=discover_dimension_relationships(g,w)["relationships"]
    a,=[q for q in rows if q.get("geometry_class")=="GAPPED_NATIVE_SHAFT_CURVED_ARROWS"]
    assert a["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" and not a["interval_is_painted_shaft"]
    assert len(a["arrow_pairs"][0][0]["source_cubic_paths"])==4 and not a["can_govern_quantity"]
    bad=deepcopy(g);bad["paths"].pop(2)
    assert not any(q["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for q in discover_dimension_relationships(bad,w)["relationships"])

def test_transverse_caption_in_conventional_arrow_gap_requires_both_extensions():
    g,w=input_pair()
    g["paths"][0]=path("0",[(20,40),(45,40)])
    g["paths"].append(path("8",[(55,40),(80,40)]))
    label=w["candidates"][0]
    label.update(literal='6"',value="6",unit="in",bbox=[48,34,52,46],
                 source_glyph_boxes=[{"literal":"6","source_char_index":1,"bbox":[48,34,52,37]},
                    {"literal":'"',"source_char_index":2,"bbox":[48,41,49,46]}])
    r,=[q for q in discover_dimension_relationships(g,w)["relationships"] if q.get("geometry_class")=="GAPPED_NATIVE_SHAFT_FILLED_ARROWS"]
    assert r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"
    assert not r["interval_is_painted_shaft"] and not r["can_govern_quantity"]
    # Actual oblique extension ending at the arrow tip remains evidence.
    g["paths"][4]=path("4",[(80,40),(85,60)])
    assert any(q["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for q in discover_dimension_relationships(g,w)["relationships"])
    g["paths"].pop(4)
    assert not any(q["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" for q in discover_dimension_relationships(g,w)["relationships"])
