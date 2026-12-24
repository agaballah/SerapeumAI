"""Source-local relationship candidates, never scale or measurement authority.

A printed number is linked only to an observed shaft with opposed filled
triangular arrowheads at both ends and perpendicular extension-line evidence.
Every referenced path occurrence and segment index survives. Source visibility
is not certified; missing or ambiguous context is held rather than guessed.
"""
from __future__ import annotations
import math
from collections import defaultdict

TOL=.65
MAX_PATHS=25000
MAX_STROKES=100000
MAX_RELATIONSHIPS=1000


def _axis(a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    if abs(dy)<=TOL and abs(dx)>2:return 0
    if abs(dx)<=TOL and abs(dy)>2:return 1
    return None


def _triangle(points):
    if len(points)==4 and math.dist(points[0],points[-1])<=.01:points=points[:-1]
    if len(points)!=3:return None
    sides=[(math.dist(points[i],points[j]),i,j) for i,j in ((0,1),(1,2),(2,0))]
    base,i,j=min(sides)
    if not .4<=base<=6:return None
    tip=points[3-i-j];mid=[(points[i][k]+points[j][k])/2 for k in (0,1)]
    dx,dy=tip[0]-mid[0],tip[1]-mid[1]
    length=math.hypot(dx,dy)
    if not (1.2<=length<=12 and 1.25<=length/base<=6):return None
    axis=0 if abs(dy)<=TOL and abs(dx)>=1.2 else 1 if abs(dx)<=TOL and abs(dy)>=1.2 else None
    if axis is None:return None
    # Base must actually be perpendicular; do not infer triangles from text.
    if abs(points[i][axis]-points[j][axis])>TOL:return None
    return {"tip":tip,"base_midpoint":mid,"vertices":sorted(points),"axis":axis,"direction":1 if tip[axis]>mid[axis] else -1}


def discover_dimension_relationships(projected,written):
    base={"schema":"pdfium-dimension-relationship/v1","use":"SOURCE_REVIEW_ONLY","can_govern_quantity":False,"calibration":"UNVERIFIED","visibility":"NOT_CERTIFIED","relationships":[]}
    if projected.get("status")!="PROJECTED_SOURCE_PATHS":return {**base,"status":"HOLD","reason":projected.get("reason","SOURCE_GEOMETRY_UNAVAILABLE")}
    if (projected.get("source_sha256")!=written.get("source_sha") or projected.get("page_no")!=written.get("page_no")):
        return {**base,"status":"HOLD","reason":"SOURCE_IDENTITY_MISMATCH"}
    if written.get("source_text_origin")=="PDF_PRODUCER_REPORTS_OCR":return {**base,"status":"HOLD","reason":"SOURCE_TEXT_ORIGIN_OCR_UNVERIFIED"}
    try:
        box=projected["page_frame"]["box"];w,h=box[2]-box[0],box[3]-box[1]
        if written["page_frame"]!={"page_box":[0,0,w,h],"rotation_degrees":projected["page_frame"]["rotation"]}:
            return {**base,"status":"HOLD","reason":"PAGE_FRAME_MISMATCH"}
        paths=projected["paths"]
        if len(paths)>MAX_PATHS:return {**base,"status":"HOLD","reason":"PATH_BUDGET"}
        def point(q):return [q[2]-box[0],box[3]-q[3]]
        def grid(v):return math.floor(v/TOL)
        arrows=defaultdict(list);strokes=[];by_axis=defaultdict(list)
        for p in paths:
            # Existing source scope only. An exposed clip is held, not a
            # declaration of visible ink. Form geometry remains review-only.
            if p.get("visibility")=="EXPLICIT_CLIP_REVIEW_REQUIRED":continue
            loc=p["source_occurrence"];seq=p["points"]
            if p.get("fill_mode") and len(seq) in (3,4) and seq[0][1]==2 and all(q[1]==0 for q in seq[1:]):
                a=_triangle([point(q) for q in seq])
                if a:
                    t=a["tip"];arrows[(a["axis"],grid(t[0]),grid(t[1]))].append({**a,"source_occurrence":loc})
            if not p.get("stroke") or p.get("fill_mode"):continue
            for q,s in zip(seq,seq[1:]):
                if s[1]!=0:continue
                a,b=point(q),point(s);axis=_axis(a,b)
                if axis is None:continue
                if a[axis]>b[axis]:a,b=b,a
                row={"source_occurrence":loc,"source_segment":[q[0],s[0]],"points":[a,b],"axis":axis}
                strokes.append(row);by_axis[(axis,grid((a[1-axis]+b[1-axis])/2))].append(row)
                if len(strokes)>MAX_STROKES:return {**base,"status":"HOLD","reason":"STROKE_BUDGET"}
        def arrow_hits(axis,t):
            return [a for i in range(grid(t[0])-1,grid(t[0])+2) for j in range(grid(t[1])-1,grid(t[1])+2)
                    for a in arrows.get((axis,i,j),[]) if math.dist(a["tip"],t)<=TOL]
        def extensions(axis,t):
            opposite=1-axis
            found=[]
            for i in range(grid(t[axis])-1,grid(t[axis])+2):
                for s in by_axis.get((opposite,i),[]):
                    a,b=s["points"]
                    if abs((a[axis]+b[axis])/2-t[axis])<=TOL and a[opposite]-TOL<=t[opposite]<=b[opposite]+TOL:
                        found.append(s)
                        if len(found)>32:raise ValueError("AMBIGUOUS_EXTENSION_BUDGET")
            return found
        relationships=[]
        candidates=[*written.get("candidates",[]),*written.get("conditional_dimension_observations",[])]
        for shaft in strokes:
            axis=shaft["axis"];a,b=shaft["points"]
            left,right=arrow_hits(axis,a),arrow_hits(axis,b)
            opposed=[(l,r) for l in left for r in right if l["direction"]!=r["direction"] and l["source_occurrence"]!=r["source_occurrence"]]
            if not opposed:continue
            # A shaft whose endpoints are the two arrow tips supports only
            # arrows whose bases lie inside that exact shaft interval.
            # Opposing inward-tipped alternatives at chain junctions remain
            # visible but never govern this bounded association.
            pairs=[(l,r) for l,r in opposed if l["direction"]==-1 and r["direction"]==1
                   and a[axis]<l["base_midpoint"][axis]<=b[axis] and a[axis]<=r["base_midpoint"][axis]<b[axis]]
            other=[(l,r) for l,r in opposed if (l,r) not in pairs]
            # Some CAD exports paint the exact same triangle more than once.
            # Preserve every raw occurrence/pair, but count only strictly
            # identical projected vertices as one geometric hypothesis.
            # No tolerance-based union of nearby shapes.
            geometry_groups=defaultdict(list)
            for l,r in pairs:
                key=(tuple(tuple(pt) for pt in l["vertices"]),tuple(tuple(pt) for pt in r["vertices"]))
                geometry_groups[key].append([l,r])
            if len(relationships)>=MAX_RELATIONSHIPS:return {**base,"status":"HOLD","reason":"RELATIONSHIP_BUDGET"}
            span=b[axis]-a[axis];mid=(a[axis]+b[axis])/2;perp=(a[1-axis]+b[1-axis])/2
            labels=[]
            for label in candidates:
                bbox=label["bbox"];c=[(bbox[0]+bbox[2])/2,(bbox[1]+bbox[3])/2]
                along=bbox[axis+2]-bbox[axis];cross=bbox[3-axis]-bbox[1-axis]
                if along<.8*cross:continue
                if not a[axis]-2<=c[axis]<=b[axis]+2 or abs(c[axis]-mid)>max(3.,min(12.,span*.2)):continue
                distance=max(bbox[1-axis]-perp,perp-bbox[3-axis],0.)
                if not .15<=distance<=min(9.,max(3.5,1.4*cross)):continue
                labels.append(label)
            ends=[extensions(axis,a),extensions(axis,b)]
            status="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" if len(geometry_groups)==1 and len(labels)==1 and all(ends) else "CONTEXT_HELD"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_VARIABLE_DIMENSION_EXPRESSION":
                status="CONTEXT_HELD_CONDITIONAL_DIMENSION"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_DIMENSION_CHAIN" and not labels[0].get("printed_arithmetic_consistent"):
                status="CONTEXT_HELD_CHAIN_CONTRADICTION"
            relationships.append({"shaft":shaft,"arrow_pairs":[list(p) for p in pairs],"other_opposed_pairs":[list(p) for p in other],"distinct_arrow_geometry_pairs":len(geometry_groups),"extension_candidates":ends,
                                  "label_candidates":labels,"status":status,"can_govern_quantity":False})
        counts=defaultdict(int)
        for r in relationships:
            if r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY":
                counts[tuple(r["label_candidates"][0]["source_char_range"])]+=1
        for r in relationships:
            if r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" and counts[tuple(r["label_candidates"][0]["source_char_range"])]!=1:
                r["status"]="CONTEXT_HELD_AMBIGUOUS_LABEL"
        return {**base,"status":"SOURCE_RELATIONSHIPS_CAPTURED","source_sha":written["source_sha"],"page_no":written["page_no"],
                "source_manifest_sha256":projected["chunk_set_sha256"],"coordinate_frame":written["coordinate_frame"],
                "relationships":relationships}
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
        return {**base,"status":"HOLD","reason":str(exc)[:180]}


def attach_dimension_relationships(db,version,page_no,written):
    """Reuse the exact restored archive and raw vector evidence at review time."""
    from src.application.services.pdfium_path_coordinates import read_projected_page
    evidence=read_projected_page(db,version,page_no)
    return {**written,"source_dimension_relationships":discover_dimension_relationships(evidence,written)}
