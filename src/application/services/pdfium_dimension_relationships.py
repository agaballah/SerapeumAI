"""Source-local relationship candidates, never scale or measurement authority.

A printed number is linked only to an observed shaft with opposed filled
triangular arrowheads at both ends and observed nonparallel extension-line evidence.
Every referenced path occurrence and segment index survives. Source visibility
is not certified; missing or ambiguous context is held rather than guessed.
"""
from __future__ import annotations
import math
from collections import defaultdict

TOL=.65
ALIGN=.995
MAX_PATHS=25000
MAX_STROKES=100000
MAX_RELATIONSHIPS=1000


def _axis(a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    if abs(dy)<=TOL and abs(dx)>2:return 0
    if abs(dx)<=TOL and abs(dy)>2:return 1
    return None


def _dot(a,b):return a[0]*b[0]+a[1]*b[1]


def _sub(a,b):return [a[0]-b[0],a[1]-b[1]]


def _unit(a):
    n=math.hypot(*a)
    return [v/n for v in a] if n else None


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
    # The base must be perpendicular to the tip direction, including diagonal
    # strokes. Only the exact source vertices determine the direction.
    u=_unit([dx,dy])
    if abs(_dot(_sub(points[i],points[j]),u))>TOL:return None
    return {"tip":tip,"base_midpoint":mid,"vertices":sorted(points),"axis":axis,
            "direction":(1 if tip[axis]>mid[axis] else -1) if axis is not None else None,"direction_vector":u}




def _notched_arrow(points):
    """Strict filled dart arrow: tip, two fins and an inward base notch.

    Four actual painted vertices, not a triangle reconstructed from line art.
    Retain the original notch and both fins in source coordinates.
    """
    if len(points)==5 and math.dist(points[0],points[-1])<=.01:points=points[:-1]
    if len(points)!=4:return None
    for i in range(4):
        tip,fin1,notch,fin2=[points[(i+j)%4] for j in range(4)]
        a=_triangle([tip,fin1,fin2])
        if not a:continue
        u=a["direction_vector"];v=_sub(notch,a["base_midpoint"])
        length=math.dist(tip,a["base_midpoint"])
        along=_dot(v,u);perp=abs(v[0]*u[1]-v[1]*u[0])
        # A genuine recess toward the tip and centered between the fins.
        if not .04<=along<=.35*length or perp>.20:continue
        return {**a,"vertices":sorted(points),"notch":notch,"marker_type":"OBSERVED_FILLED_NOTCHED_ARROW"}
    return None


def _curved_stroke_arrow(group,point):
    """Four consecutive source cubic paths form an outlined arrow marker.

    Keep every control point and occurrence. A closed, symmetric, narrow
    curved marker is evidence only; no filled triangle is synthesized.
    """
    if len(group)!=4:return None
    curves=[];style=[];locs=[]
    for p in group:
        seq=p["points"];loc=p["source_occurrence"];locs.append(loc)
        if not p.get("stroke") or p.get("fill_mode") or p.get("local_dash")!=[] or p.get("visibility")=="EXPLICIT_CLIP_REVIEW_REQUIRED" or len(seq)!=4 or [z[1] for z in seq]!=[2,1,1,1]:return None
        m=p.get("object_matrix_in_pdf_space",[]);width=p.get("local_stroke_width")
        if len(m)!=6 or type(width) not in (int,float) or width<=0:return None
        a,b,c,d,_,_=m;u=math.hypot(a,b);v=math.hypot(c,d)
        if u<=0 or not math.isclose(u,v,rel_tol=1e-5) or abs(a*c+b*d)>1e-5*u*v:return None
        style.append(width*u);curves.append([point(z) for z in seq])
    parents=[q.rpartition("/") for q in locs]
    if len({q[0] for q in parents})!=1 or any(not q[2].isdecimal() for q in parents) or [int(q[2]) for q in parents]!=list(range(int(parents[0][2]),int(parents[0][2])+4)):return None
    if not all(math.isclose(x,style[0],rel_tol=.01,abs_tol=.001) for x in style):return None
    close=curves[3];tip=close[0]
    if any(math.dist(tip,p)>.015 for p in close):return None
    # Match the two side curves at the directly observed tip and
    # the cap curve at their opposite ends. Do not snap source geometry.
    cap=curves[0]
    legs=[]
    for c in curves[1:3]:
        if math.dist(c[0],tip)<=.035:legs.append(c)
        elif math.dist(c[-1],tip)<=.035:legs.append(list(reversed(c)))
        else:return None
    f1,f2=legs[0][-1],legs[1][-1]
    if math.dist(f1,cap[0])<=.035 and math.dist(f2,cap[-1])<=.035:pass
    elif math.dist(f1,cap[-1])<=.035 and math.dist(f2,cap[0])<=.035:cap=list(reversed(cap))
    else:return None
    mid=[(f1[k]+f2[k])/2 for k in (0,1)]
    axis=_axis(mid,tip)
    if axis is None:return None
    cross=1-axis;length=abs(tip[axis]-mid[axis]);base=abs(f1[cross]-f2[cross])
    if not 1.5<=length<=12 or not .35<=base<=4 or not 1.8<=length/base<=6 or abs(f1[axis]-f2[axis])>.07 or abs(tip[cross]-mid[cross])>.07:return None
    direction=1 if tip[axis]>mid[axis] else -1
    if not .025<=style[0]<=min(.65,.5*base):return None
    # Side tangents start on the centreline and bow monotonically to
    # mirrored fins; their longitudinal controls must match on both sides.
    for leg in legs:
        t=[direction*(tip[axis]-q[axis]) for q in leg]
        lateral=[q[cross]-tip[cross] for q in leg];side=1 if lateral[-1]>0 else -1
        lateral=[side*v for v in lateral]
        if not 0<t[1]<t[2]<t[3] or abs(t[1]/length-1/3)>.14 or abs(t[2]/length-2/3)>.14:return None
        if abs(lateral[1])>.12 or not -.05<=lateral[2]<=lateral[3] or not .12*base<=lateral[2]<=.42*base:return None
    for a,b in zip(legs[0],legs[1]):
        if abs(a[axis]-b[axis])>.08 or abs(a[cross]+b[cross]-2*tip[cross])>.09:return None
    cap_in=[direction*(q[axis]-mid[axis]) for q in cap[1:3]]
    if not all(.05*length<=v<=.25*length for v in cap_in) or abs(cap_in[0]-cap_in[1])>.08:return None
    if abs(cap[1][cross]+cap[2][cross]-2*mid[cross])>.09:return None
    if not min(f1[cross],f2[cross])<cap[1][cross]<max(f1[cross],f2[cross]) or not min(f1[cross],f2[cross])<cap[2][cross]<max(f1[cross],f2[cross]):return None
    return {"tip":tip,"base_midpoint":mid,"vertices":sorted(q for c in curves for q in c),"axis":axis,
            "direction":direction,"direction_vector":[direction if k==axis else 0 for k in (0,1)],
            "marker_type":"OBSERVED_CURVED_STROKE_ARROW","source_occurrence":locs[3],"source_occurrences":locs,
            "source_cubic_paths":[{"source_occurrence":loc,"points":c} for loc,c in zip(locs,curves)],
            "effective_stroke_width":style[0],"base_midpoint_is_derived":True}


def _curved_diagonal_leader_arrow(group,point):
    """Validate the same curved source marker in a rotated local frame."""
    if len(group)!=4 or any(len(p.get("points",[]))!=4 for p in group):return None
    cap=[point(q) for q in group[0]["points"]];tip=point(group[3]["points"][0])
    mid=[(cap[0][k]+cap[-1][k])/2 for k in (0,1)]
    if _axis(mid,tip) is not None:return None
    u=_unit(_sub(tip,mid))
    if u is None or min(abs(v) for v in u)<.2:return None
    normal=[-u[1],u[0]]
    def local(q):
        d=_sub(point(q),tip);return [_dot(d,u),_dot(d,normal)]
    local_marker=_curved_stroke_arrow(group,local)
    if not local_marker:return None
    curves=[[point(q) for q in p["points"]] for p in group]
    return {**local_marker,"tip":tip,"base_midpoint":mid,"vertices":sorted(q for c in curves for q in c),
            "axis":None,"direction":None,"direction_vector":u,
            "source_cubic_paths":[{"source_occurrence":p["source_occurrence"],"points":c} for p,c in zip(group,curves)]}


def _curved_half_arrow(group,point):
    """A single side curve and directly observed degenerate tip marker."""
    if len(group)!=2:return None
    curves=[];locs=[];styles=[]
    for p in group:
        locs.append(p["source_occurrence"]);seq=p["points"]
        if not p.get("stroke") or p.get("fill_mode") or p.get("local_dash")!=[] or p.get("visibility")=="EXPLICIT_CLIP_REVIEW_REQUIRED" or len(seq)!=4 or [z[1] for z in seq]!=[2,1,1,1]:return None
        m=p.get("object_matrix_in_pdf_space",[]);width=p.get("local_stroke_width")
        if len(m)!=6 or type(width) not in (int,float) or width<=0:return None
        a,b,c,d,_,_=m;u=math.hypot(a,b);v=math.hypot(c,d)
        if u<=0 or not math.isclose(u,v,rel_tol=1e-5) or abs(a*c+b*d)>1e-5*u*v:return None
        styles.append(width*u);curves.append([point(z) for z in seq])
    l,r=[q.rpartition("/") for q in locs]
    if l[0]!=r[0] or not l[2].isdecimal() or not r[2].isdecimal() or int(r[2])!=int(l[2])+1 or not math.isclose(*styles,rel_tol=.01,abs_tol=.001):return None
    tip=curves[1][0];leg=curves[0]
    if any(math.dist(tip,q)>.015 for q in curves[1]):return None
    if math.dist(tip,leg[-1])<=.035:leg=list(reversed(leg))
    elif math.dist(tip,leg[0])>.035:return None
    fin=leg[-1];dx,dy=_sub(fin,tip);axis=0 if abs(dx)>abs(dy) else 1;cross=1-axis
    length=abs(fin[axis]-tip[axis]);half=abs(fin[cross]-tip[cross]);direction=1 if tip[axis]>fin[axis] else -1;side=1 if fin[cross]>tip[cross] else -1
    if not 1.5<=length<=12 or not .18<=half<=2 or not 1.8<=length/(2*half)<=6 or not .025<=styles[0]<=min(.65,half):return None
    t=[direction*(tip[axis]-q[axis]) for q in leg];c=[side*(q[cross]-tip[cross]) for q in leg]
    if not 0<t[1]<t[2]<t[3] or abs(t[1]/length-1/3)>.14 or abs(t[2]/length-2/3)>.14 or abs(c[1])>.12 or not .24*half<=c[2]<=.84*half:return None
    return {"marker_type":"OBSERVED_CURVED_HALF_ARROW","source_occurrence":locs[1],"source_occurrences":locs,"tip":tip,
            "axis":axis,"direction":direction,"side":side,"length":length,"half_width":half,"effective_stroke_width":styles[0],
            "source_cubic_paths":[{"source_occurrence":loc,"points":c} for loc,c in zip(locs,curves)]}


def _thin_axis_bar(path,point):
    """A narrow, filled polygon may be the CAD exporter’s painted line.
    Preserve its vertices; its center axis is a review-only geometric candidate.
    """
    seq=path["points"]
    if not path.get("fill_mode") or path.get("stroke") or not 4<=len(seq)<=8 or seq[0][1]!=2 or any(q[1]!=0 for q in seq[1:]):return None
    pts=[point(q) for q in seq]
    x,y=min(q[0] for q in pts),min(q[1] for q in pts)
    X,Y=max(q[0] for q in pts),max(q[1] for q in pts)
    dx,dy=X-x,Y-y
    axis=0 if dx>=3 and .04<=dy<=.8 and dx>=8*dy else 1 if dy>=3 and .04<=dx<=.8 and dy>=8*dx else None
    if axis is None:return None
    # At least two long edges must be directly painted along opposite sides
    # of the narrow envelope; a text-glyph fragment is not a bar by default.
    p=axis;q=1-axis;lo=min(v[q] for v in pts);hi=max(v[q] for v in pts);span=(dx,dy)[axis]
    edges=list(zip(pts,pts[1:]+pts[:1]))
    if not all(any(abs(a[q]-side)<=.03 and abs(b[q]-side)<=.03 and abs(a[p]-b[p])>=.8*span for a,b in edges) for side in (lo,hi)):return None
    center=(lo+hi)/2
    a=[x,center] if axis==0 else [center,y];b=[X,center] if axis==0 else [center,Y]
    return {"source_occurrence":path["source_occurrence"],"representation":"FILLED_THIN_BAR_SOURCE_CENTERLINE",
            "source_vertices":pts,"points":[a,b],"axis":axis,"centerline_is_derived":True}



def _circular_endpoint(path,point,filled=False):
    """Strict observed four-cubic circle with optional degenerate closing curve."""
    seq=path["points"]
    if ((not path.get("fill_mode") or path.get("stroke")) if filled else (not path.get("stroke") or path.get("fill_mode"))) or len(seq) not in (13,16) or seq[0][1]!=2 or any(v[1]!=1 for v in seq[1:]):return None
    pts=[point(q) for q in seq]
    if math.dist(pts[0],pts[12])>.03 or any(math.dist(v,pts[0])>.03 for v in pts[13:]):return None
    card=[pts[i] for i in (0,3,6,9)]
    x,y=min(v[0] for v in card),min(v[1] for v in card)
    X,Y=max(v[0] for v in card),max(v[1] for v in card)
    diam=(X-x+Y-y)/2
    if not 2<=diam<=8 or abs((X-x)-(Y-y))>.06*diam:return None
    center=[(x+X)/2,(y+Y)/2];rad=diam/2
    v=[_sub(t,center) for t in card]
    if any(abs(math.hypot(*t)-rad)>.06*rad for t in v):return None
    if any(abs(_dot(v[i],v[(i+1)%4]))>.08*rad*rad for i in range(4)):return None
    # Retain actual source Bezier controls; this is not a generated circle.
    for i in range(4):
        p0,p1,p2,p3=pts[3*i:3*i+4]
        if abs(_dot(_sub(p1,p0),v[i]))>.10*rad*rad or abs(_dot(_sub(p2,p3),v[(i+1)%4]))>.10*rad*rad:return None
        if any(not .45*rad<=math.dist(q,z)<=.65*rad for q,z in ((p0,p1),(p2,p3))):return None
    return {"crossing":center,"marker_type":"OBSERVED_FILLED_LEADER_DOT" if filled else "OBSERVED_CIRCULAR_ENDPOINT","source_occurrence":path["source_occurrence"],"source_curve_points":pts}



def _two_triangle_tick(path,point):
    """Two explicitly closed triangles sharing an edge form a narrow oblique tick."""
    seq=path["points"]
    if not path.get("fill_mode") or len(seq)!=8 or [q[1] for q in seq]!=[2,0,0,0,2,0,0,0] or not seq[3][4] or not seq[7][4]:return None
    pts=[point(q) for q in seq]
    if math.dist(pts[0],pts[3])>.01 or math.dist(pts[4],pts[7])>.01:return None
    a,b=set(map(tuple,pts[:3])),set(map(tuple,pts[4:7]))
    if len(a)!=3 or len(b)!=3 or len(a&b)!=2:return None
    shared=list(a&b);outer=[next(iter(a-b)),next(iter(b-a))]
    center=[sum(p[k] for p in a|b)/4 for k in (0,1)]
    if any(abs((pair[0][k]+pair[1][k])/2-center[k])>.12 for pair in (shared,outer) for k in (0,1)):return None
    lengths=sorted(math.dist(q,r) for q in a|b for r in a|b if q<r)
    if not (.08<=lengths[0]<=.9 and abs(lengths[0]-lengths[1])<=.12 and 2<=lengths[-1]<=10 and lengths[2]>=4*lengths[0]):return None
    u=_unit(_sub(shared[1],shared[0]))
    if not all(.4<=abs(v)<=.92 for v in u):return None
    return {"crossing":center,"marker_type":"OBSERVED_TWO_TRIANGLE_TICK","source_occurrence":path["source_occurrence"],"source_vertices":pts}


def _association_bbox(label,axis):
    """Only the verified native same-baseline qualifier broadens association."""
    q=label.get("source_dimension_qualifier")
    if q and q.get("status")=="SOURCE_BASELINE_QUALIFIER_REVIEW_ONLY" and q.get("axis")==axis:
        b=q.get("combined_bbox");a=label["bbox"]
        if isinstance(b,list) and len(b)==4 and all(type(v) in (int,float) and math.isfinite(v) for v in b) and b[0]<=a[0]<=a[2]<=b[2] and b[1]<=a[1]<=a[3]<=b[3]:
            return b
    return label["bbox"]


def _transverse_dimension_label(label,axis):
    if label.get("kind")!="PRINTED_DIMENSION" or not label.get("unit"):return False
    glyphs=label.get("source_glyph_boxes",[])
    if len(glyphs)<2:return False
    b=label["bbox"];along=b[axis+2]-b[axis];cross=b[3-axis]-b[1-axis]
    if not along<.8*cross:return False
    centres=[[(g["bbox"][0]+g["bbox"][2])/2,(g["bbox"][1]+g["bbox"][3])/2] for g in glyphs]
    d=_unit(_sub(centres[-1],centres[0]))
    return d is not None and abs(d[1-axis])>=.9 and max(q[axis] for q in centres)-min(q[axis] for q in centres)<=max(2.,along)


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
        arrows=defaultdict(list);diagonal_arrows=defaultdict(list);strokes=[];diagonal_strokes=[];by_axis=defaultdict(list);bars=[];bar_axes=defaultdict(list);circle_ends=[];leader_dots=defaultdict(list);triangle_ticks=defaultdict(list)
        for p in paths:
            # Existing source scope only. An exposed clip is held, not a
            # declaration of visible ink. Form geometry remains review-only.
            if p.get("visibility")=="EXPLICIT_CLIP_REVIEW_REQUIRED":continue
            loc=p["source_occurrence"];seq=p["points"]
            tick=_two_triangle_tick(p,point)
            if tick:
                t=tick["crossing"];triangle_ticks[(grid(t[0]),grid(t[1]))].append(tick)
            circle=_circular_endpoint(p,point)
            if circle:circle_ends.append(circle)
            dot=_circular_endpoint(p,point,filled=True)
            if dot:
                c=dot["crossing"];leader_dots[(grid(c[0]),grid(c[1]))].append(dot)
            bar=_thin_axis_bar(p,point)
            if bar:
                bars.append(bar);a,b=bar["points"];axis=bar["axis"];bar_axes[(axis,grid((a[1-axis]+b[1-axis])/2))].append(bar)
            if p.get("fill_mode") and len(seq) in (3,4,5) and seq[0][1]==2 and all(q[1]==0 for q in seq[1:]):
                vertices=[point(q) for q in seq]
                a=_triangle(vertices) or _notched_arrow(vertices)
                if a:
                    t=a["tip"];entry={**a,"source_occurrence":loc}
                    if a["axis"] is None:diagonal_arrows[(grid(t[0]),grid(t[1]))].append(entry)
                    else:arrows[(a["axis"],grid(t[0]),grid(t[1]))].append(entry)
            if not p.get("stroke") or p.get("fill_mode"):continue
            for q,s in zip(seq,seq[1:]):
                if s[1]!=0:continue
                a,b=point(q),point(s);axis=_axis(a,b)
                if axis is None:
                    if math.dist(a,b)>2:
                        if tuple(a)>tuple(b):a,b=b,a
                        diagonal_strokes.append({"source_occurrence":loc,"source_segment":[q[0],s[0]],"points":[a,b],"axis":None,"direction_vector":_unit(_sub(b,a))})
                    if len(diagonal_strokes)+len(strokes)>MAX_STROKES:return {**base,"status":"HOLD","reason":"STROKE_BUDGET"}
                    continue
                if a[axis]>b[axis]:a,b=b,a
                row={"source_occurrence":loc,"source_segment":[q[0],s[0]],"points":[a,b],"axis":axis}
                strokes.append(row);by_axis[(axis,grid((a[1-axis]+b[1-axis])/2))].append(row)
                if len(strokes)>MAX_STROKES:return {**base,"status":"HOLD","reason":"STROKE_BUDGET"}
        curved_leader_markers=defaultdict(list)
        for index in range(len(paths)-3):
            group=paths[index:index+4]
            a=_curved_stroke_arrow(group,point)
            if a:
                t=a["tip"];arrows[(a["axis"],grid(t[0]),grid(t[1]))].append(a)
            else:
                a=_curved_diagonal_leader_arrow(group,point)
                if a:
                    t=a["tip"];curved_leader_markers[(grid(t[0]),grid(t[1]))].append(a)
        def arrow_hits(axis,t):
            return [a for i in range(grid(t[0])-1,grid(t[0])+2) for j in range(grid(t[1])-1,grid(t[1])+2)
                    for a in arrows.get((axis,i,j),[]) if math.dist(a["tip"],t)<=TOL]
        def extensions(axis,t,allow_oblique=False):
            opposite=1-axis
            found=[]
            for i in range(grid(t[axis])-1,grid(t[axis])+2):
                for s in by_axis.get((opposite,i),[]):
                    a,b=s["points"]
                    if abs((a[axis]+b[axis])/2-t[axis])<=TOL and a[opposite]-TOL<=t[opposite]<=b[opposite]+TOL:
                        found.append(s)
                        if len(found)>32:raise ValueError("AMBIGUOUS_EXTENSION_BUDGET")
            if allow_oblique:
                for s in diagonal_strokes:
                    a,b=s["points"];u=s["direction_vector"];length=math.dist(a,b)
                    if abs(u[opposite])<.30:continue
                    along=_dot(_sub(t,a),u)
                    if not -TOL<=along<=length+TOL:continue
                    nearest=[a[k]+max(0.,min(length,along))*u[k] for k in (0,1)]
                    if math.dist(t,nearest)<=TOL:
                        found.append(s)
                        if len(found)>32:raise ValueError("AMBIGUOUS_EXTENSION_BUDGET")
            return found
        exact_strokes=defaultdict(list)
        for stroke in strokes:
            exact_strokes[(stroke["axis"],tuple(map(tuple,stroke["points"])))].append(stroke)
        reviewed_notched=set()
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
            notched=bool(pairs) and all(l.get("marker_type")==r.get("marker_type")=="OBSERVED_FILLED_NOTCHED_ARROW" for l,r in pairs)
            curved=bool(pairs) and all(l.get("marker_type")==r.get("marker_type")=="OBSERVED_CURVED_STROKE_ARROW" for l,r in pairs)
            if notched or curved:
                key=(axis,tuple(map(tuple,shaft["points"])))
                if key in reviewed_notched:continue
                reviewed_notched.add(key)
                # The same exact painted shaft may be repeated. All occurrence
                # IDs/segment indices remain traceable; no tolerance-based merge.
                shaft={**shaft,"equivalent_source_segments":[{"source_occurrence":q["source_occurrence"],"source_segment":q["source_segment"]} for q in exact_strokes[key]]}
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
                bbox=_association_bbox(label,axis);c=[(bbox[0]+bbox[2])/2,(bbox[1]+bbox[3])/2]
                along=bbox[axis+2]-bbox[axis];cross=bbox[3-axis]-bbox[1-axis]
                transverse=curved and _transverse_dimension_label(label,axis)
                if along<.8*cross and not transverse:continue
                if not a[axis]-2<=c[axis]<=b[axis]+2 or abs(c[axis]-mid)>max(3.,min(12.,span*.2)):continue
                distance=max(bbox[1-axis]-perp,perp-bbox[3-axis],0.)
                if not .15<=distance<=min(9.,max(3.5,1.4*cross)):continue
                labels.append(label)
            # The source may put a transverse label beyond the short
            # painted interval, over a distinct collinear continuation.
            # Require the exact original shaft endpoint and source tail.
            terminal_evidence=[]
            if not labels and curved and len(geometry_groups)==1:
                links=defaultdict(list)
                for end,side in ((a,-1),(b,1)):
                    for i in range(grid(end[1-axis])-1,grid(end[1-axis])+2):
                        for tail in by_axis.get((axis,i),[]):
                            for j in (0,1):
                                t,u=tail["points"][j],tail["points"][1-j]
                                if math.dist(t,end)>.05 or not 2<=side*(u[axis]-t[axis])<=30:continue
                                for label in candidates:
                                    if not _transverse_dimension_label(label,axis):continue
                                    bbox=label["bbox"];c=[(bbox[0]+bbox[2])/2,(bbox[1]+bbox[3])/2]
                                    if not side*(c[axis]-end[axis])>0:continue
                                    lo,hi=sorted((t[axis],u[axis]))
                                    if min(hi,bbox[axis+2])-max(lo,bbox[axis])<.25:continue
                                    distance=max(bbox[1-axis]-perp,perp-bbox[3-axis],0.)
                                    if distance>min(9.,max(3.5,1.4*(bbox[3-axis]-bbox[1-axis]))):continue
                                    links[tuple(label["source_char_range"])].append({"label":label,"tail":tail})
                if len(links)==1:
                    found=next(iter(links.values()))
                    if len({tuple(map(tuple,v["tail"]["points"])) for v in found})==1:
                        labels=[found[0]["label"]];terminal_evidence=[v["tail"] for v in found]
            # A dimension can use a separate perpendicular leader from a
            # painted dot on the shaft to its text, rather than a parallel
            # label. Require actual midpoint dot, exact leader and terminal
            # text placement, not arbitrary nearest-neighbor association.
            leader_evidence=[]
            if not labels and len(geometry_groups)==1:
                midpoint=[(a[k]+b[k])/2 for k in (0,1)]
                dots=[d for i in range(grid(midpoint[0])-1,grid(midpoint[0])+2)
                      for j in range(grid(midpoint[1])-1,grid(midpoint[1])+2)
                      for d in leader_dots.get((i,j),[]) if math.dist(d["crossing"],midpoint)<=.35]
                links=defaultdict(list)
                for dot in dots:
                    cross=dot["crossing"];la=1-axis
                    for i in range(grid(cross[axis])-1,grid(cross[axis])+2):
                        for line in by_axis.get((la,i),[]):
                            for j in (0,1):
                                p,q=line["points"][j],line["points"][1-j]
                                if math.dist(p,cross)>.25 or not 4<=math.dist(p,q)<=60:continue
                                direction=1 if q[la]>p[la] else -1
                                for label in candidates:
                                    if label.get("kind")!="PRINTED_DIMENSION" or not label.get("source_dimension_qualifier"):continue
                                    bbox=_association_bbox(label,la);width=bbox[la+2]-bbox[la];height=bbox[axis+2]-bbox[axis]
                                    if width<.8*height or not bbox[axis]-.8<=q[axis]<=bbox[axis+2]+.8:continue
                                    near=bbox[la] if direction==1 else bbox[la+2]
                                    if not .15<=direction*(near-q[la])<=max(3.,1.5*height):continue
                                    key=tuple(label["source_char_range"])
                                    links[key].append({"label":label,"leader":line,"dot":dot})
                if len(links)==1:
                    # Exact duplicated source geometry can retain duplicate
                    # occurrence evidence, but competing leaders are held.
                    found=next(iter(links.values()))
                    if len({(tuple(map(tuple,v["leader"]["points"])),tuple(v["dot"]["crossing"])) for v in found})==1:
                        labels=[found[0]["label"]];leader_evidence=[{"leader":v["leader"],"dot":v["dot"]} for v in found]
            ends=[extensions(axis,a,allow_oblique=notched or curved),extensions(axis,b,allow_oblique=notched or curved)]
            status="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" if len(geometry_groups)==1 and len(labels)==1 and all(ends) else "CONTEXT_HELD"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_VARIABLE_DIMENSION_EXPRESSION":
                status="CONTEXT_HELD_CONDITIONAL_DIMENSION"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_DIMENSION_CHAIN" and not labels[0].get("printed_arithmetic_consistent"):
                status="CONTEXT_HELD_CHAIN_CONTRADICTION"
            relationships.append({"shaft":shaft,"arrow_pairs":[list(p) for p in pairs],"other_opposed_pairs":[list(p) for p in other],"distinct_arrow_geometry_pairs":len(geometry_groups),"extension_candidates":ends,
                                  **({"geometry_class":"PAINTED_NOTCHED_ARROW_SHAFT"} if notched else {"geometry_class":"PAINTED_CURVED_ARROW_SHAFT"} if curved else {}),
                                  "label_candidates":labels,**({"source_label_leader":leader_evidence} if leader_evidence else {}),
                                  **({"source_label_terminal_tails":terminal_evidence} if terminal_evidence else {}),"status":status,"can_govern_quantity":False})
        # Some tight chained CAD dimensions use opposed half-arrow
        # strokes rather than a complete arrowhead. Only qualify a
        # pair on one actual continuous shaft with both extension lines,
        # opposite lateral sides, and one explicit terminal label.
        full_curve_ids={loc for group in arrows.values() for marker in group
                        if marker.get("marker_type")=="OBSERVED_CURVED_STROKE_ARROW" for loc in marker["source_occurrences"]}
        half_lines=defaultdict(list)
        for i in range(len(paths)-1):
            h=_curved_half_arrow(paths[i:i+2],point)
            if h and not set(h["source_occurrences"])&full_curve_ids:
                half_lines[(h["axis"],grid(h["tip"][1-h["axis"]]))].append(h)
        half_groups=defaultdict(list);half_checks=0
        for shaft in strokes:
            axis=shaft["axis"];a,b=shaft["points"];p=(a[1-axis]+b[1-axis])/2
            hs=[h for i in range(grid(p)-1,grid(p)+2) for h in half_lines.get((axis,i),[])
                if abs(h["tip"][1-axis]-p)<=.08 and a[axis]-.05<=h["tip"][axis]<=b[axis]+.05]
            if len(hs)>32:continue
            for l in hs:
                for r in hs:
                    half_checks+=1
                    if half_checks>100000:return {**base,"status":"HOLD","reason":"HALF_ARROW_PAIR_BUDGET"}
                    x,y=l["tip"],r["tip"];span=y[axis]-x[axis]
                    if l["direction"]!=-1 or r["direction"]!=1 or l["side"]==r["side"] or not 2<=span<=24:continue
                    if abs(l["length"]-r["length"])>.10 or abs(l["half_width"]-r["half_width"])>.10 or not math.isclose(l["effective_stroke_width"],r["effective_stroke_width"],rel_tol=.01):continue
                    ends=[extensions(axis,x),extensions(axis,y)]
                    if not all(ends):continue
                    labels=[]
                    for label in candidates:
                        if label.get("kind")!="PRINTED_DIMENSION":continue
                        bbox=_association_bbox(label,axis);w=bbox[axis+2]-bbox[axis];h=bbox[3-axis]-bbox[1-axis]
                        if w<.8*h or not bbox[1-axis]-.12<=p<=bbox[3-axis]+.12:continue
                        tol=max(1.,min(4.,h))
                        if (a[axis]<x[axis]-.05 and 0<=a[axis]-bbox[axis+2]<=tol) or (b[axis]>y[axis]+.05 and 0<=bbox[axis]-b[axis]<=tol):
                            labels.append(label)
                    if labels:
                        key=(tuple(x),tuple(y))
                        half_groups[key].append({"shaft":shaft,"markers":[l,r],"extension_candidates":ends,"labels":labels})
        for (x,y),variants in half_groups.items():
            first=variants[0];labels={tuple(q["source_char_range"]):q for v in variants for q in v["labels"]}
            groups={tuple(tuple(m["source_occurrences"]) for m in v["markers"]) for v in variants}
            status="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" if len(labels)==len(groups)==1 else "CONTEXT_HELD"
            if len(relationships)>=MAX_RELATIONSHIPS:return {**base,"status":"HOLD","reason":"RELATIONSHIP_BUDGET"}
            relationships.append({"geometry_class":"STROKED_HALF_ARROW_INTERVAL","shaft":None,"arrow_tip_interval":[list(x),list(y)],
                "interval_is_painted_shaft":True,"source_painted_shaft":first["shaft"],"source_variants":variants,
                "arrow_pairs":[v["markers"] for v in variants],"distinct_arrow_geometry_pairs":len(groups),
                "extension_candidates":first["extension_candidates"],"label_candidates":list(labels.values()),"status":status,"can_govern_quantity":False})

        # Diagonal shafts use actual two-dimensional source geometry.
        # Extensions are supported where the source has nonparallel axis
        # strokes crossing each tip; arbitrary diagonal extensions remain held.
        def diagonal_hits(t,u):
            return [v for i in range(grid(t[0])-1,grid(t[0])+2) for j in range(grid(t[1])-1,grid(t[1])+2)
                    for v in diagonal_arrows.get((i,j),[]) if math.dist(v["tip"],t)<=TOL and abs(_dot(v["direction_vector"],u))>=ALIGN]
        def diagonal_extensions(t,u):
            found=[]
            for axis in (0,1):
                if abs(u[1-axis])<.3:continue
                for i in range(grid(t[1-axis])-1,grid(t[1-axis])+2):
                    for q in by_axis.get((axis,i),[]):
                        a,b=q["points"]
                        if abs((a[1-axis]+b[1-axis])/2-t[1-axis])<=TOL and a[axis]-TOL<=t[axis]<=b[axis]+TOL:
                            found.append(q)
                            if len(found)>32:raise ValueError("AMBIGUOUS_EXTENSION_BUDGET")
            return found
        for shaft in diagonal_strokes:
            a,b=shaft["points"];u=shaft["direction_vector"];n=[-u[1],u[0]];span=math.dist(a,b)
            left,right=diagonal_hits(a,u),diagonal_hits(b,u)
            opposed=[(l,r) for l in left for r in right if _dot(l["direction_vector"],r["direction_vector"])<=-ALIGN and l["source_occurrence"]!=r["source_occurrence"]]
            if not opposed:continue
            pairs=[(l,r) for l,r in opposed if _dot(l["direction_vector"],u)<=-ALIGN and _dot(r["direction_vector"],u)>=ALIGN
                   and 0<_dot(_sub(l["base_midpoint"],a),u)<=span and 0<=_dot(_sub(r["base_midpoint"],a),u)<span]
            groups=defaultdict(list)
            for l,r in pairs:groups[(tuple(tuple(t) for t in l["vertices"]),tuple(tuple(t) for t in r["vertices"]))].append([l,r])
            labels=[]
            for label in candidates:
                glyphs=label.get("source_glyph_boxes",[])
                if len(glyphs)<2:continue
                centers=[[(g["bbox"][0]+g["bbox"][2])/2,(g["bbox"][1]+g["bbox"][3])/2] for g in glyphs]
                d=_unit(_sub(centers[-1],centers[0]))
                if d is None or abs(_dot(d,u))<.97:continue
                along=[_dot(_sub(c,a),u) for c in centers]
                cross=[_dot(_sub(c,a),n) for c in centers]
                if max(cross)-min(cross)>2.:continue
                mid=(min(along)+max(along))/2
                if not -2<=mid<=span+2 or abs(mid-span/2)>max(3.,min(12.,span*.2)):continue
                # Glyph-box extents are source evidence; do not use the
                # union rectangle (which is inflated by diagonal text).
                halfwidths=[((g["bbox"][2]-g["bbox"][0])*abs(n[0])+(g["bbox"][3]-g["bbox"][1])*abs(n[1]))/2 for g in glyphs]
                lower=min(c-h for c,h in zip(cross,halfwidths));upper=max(c+h for c,h in zip(cross,halfwidths))
                distance=max(lower,-upper,0.)
                if not .0<=distance<=min(9.,max(3.5,2.8*max(halfwidths))):continue
                if abs(sum(cross)/len(cross))<1.:continue
                labels.append(label)
            ends=[diagonal_extensions(a,u),diagonal_extensions(b,u)]
            status="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" if len(groups)==1 and len(labels)==1 and all(ends) else "CONTEXT_HELD"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_VARIABLE_DIMENSION_EXPRESSION":status="CONTEXT_HELD_CONDITIONAL_DIMENSION"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_DIMENSION_CHAIN" and not labels[0].get("printed_arithmetic_consistent"):status="CONTEXT_HELD_CHAIN_CONTRADICTION"
            if len(relationships)>=MAX_RELATIONSHIPS:return {**base,"status":"HOLD","reason":"RELATIONSHIP_BUDGET"}
            relationships.append({"shaft":shaft,"arrow_pairs":[list(p) for p in pairs],"other_opposed_pairs":[list(p) for p in opposed if p not in pairs],
                "distinct_arrow_geometry_pairs":len(groups),"extension_candidates":ends,"label_candidates":labels,"status":status,"can_govern_quantity":False})
        # Short dimensions may use inward-facing tips and separate outward
        # tail strokes. The unpainted tip interval is explicitly NOT a shaft.
        # Do not join nearly coincident arrows from adjacent dimensions.
        painted_label_spans={tuple(row["label_candidates"][0]["source_char_range"]) for row in relationships
                             if row["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"}
        tail_index=defaultdict(list);arrow_lines=defaultdict(list)
        for shaft in strokes:
            for k,t in enumerate(shaft["points"]):tail_index[(shaft["axis"],grid(t[0]),grid(t[1]))].append((shaft,k))
        for arr in arrows.values():
            for q in arr:arrow_lines[(q["axis"],grid(q["tip"][1-q["axis"]]))].append(q)
        def tails(q,side):
            t=q["tip"];axis=q["axis"];found=[]
            for i in range(grid(t[0])-1,grid(t[0])+2):
                for j in range(grid(t[1])-1,grid(t[1])+2):
                    for shaft,k in tail_index.get((axis,i,j),[]):
                        a,b=shaft["points"][k],shaft["points"][1-k]
                        if math.dist(a,t)<=.05 and side*(b[axis]-t[axis])>=abs(q["base_midpoint"][axis]-t[axis])-.05:found.append(shaft)
            return found
        external_groups=defaultdict(list);curved_leader_checks=0
        for arr in arrow_lines.values():
            for l in arr:
                if l["direction"]!=1:continue
                axis=l["axis"];a=l["tip"]
                for j in range(grid(a[1-axis])-1,grid(a[1-axis])+2):
                    for r in arrow_lines.get((axis,j),[]):
                        b=r["tip"];span=b[axis]-a[axis]
                        if r["direction"]!=-1 or abs(a[1-axis]-b[1-axis])>.05 or not 2<=span<=30:continue
                        left,right=tails(l,-1),tails(r,1)
                        if not left or not right:continue
                        ends=[extensions(axis,a),extensions(axis,b)]
                        if not all(ends):continue
                        # A nearby label must be visibly on one of the tails;
                        # never invent an interval using the printed number.
                        labels=[];adjacent=[]
                        for label in candidates:
                            bbox=_association_bbox(label,axis);c=[(bbox[0]+bbox[2])/2,(bbox[1]+bbox[3])/2]
                            along=bbox[axis+2]-bbox[axis];cross=bbox[3-axis]-bbox[1-axis]
                            transverse=(l.get("marker_type")==r.get("marker_type")=="OBSERVED_CURVED_STROKE_ARROW"
                                        and _transverse_dimension_label(label,axis))
                            if along<.8*cross and not transverse:continue
                            perp=(a[1-axis]+b[1-axis])/2
                            distance=max(bbox[1-axis]-perp,perp-bbox[3-axis],0.)
                            above_tail=(.15<=distance<=min(9.,max(3.5,1.4*cross)) and
                                any(x["points"][0][axis]-.05<=c[axis]<=x["points"][1][axis]+.05 for x in left+right))
                            if transverse:
                                above_tail=(.15<=distance<=min(9.,max(3.5,1.4*cross)) and
                                    any(min(x["points"][1][axis],bbox[axis+2])-max(x["points"][0][axis],bbox[axis])>=.25 for x in left+right))
                            # Some CAD exporters stop the external tail at
                            # the edge of an inline number rather than paint
                            # underneath it. Match only the actual far end.
                            tol=max(1.,min(4.,cross))
                            end_label=(label.get("kind") in ("PRINTED_DIMENSION","PRINTED_VARIABLE_DIMENSION_EXPRESSION") and bbox[1-axis]-.12<=perp<=bbox[3-axis]+.12 and (
                                any(abs(bbox[axis+2]-x["points"][0][axis])<=tol and c[axis]<x["points"][0][axis] for x in left) or
                                any(abs(bbox[axis]-x["points"][1][axis])<=tol and c[axis]>x["points"][1][axis] for x in right)))
                            # A short dimension may put its native number
                            # in the completely unpainted interval between
                            # two independently observed inward arrow tips.
                            # Require an explicit dimension wholly within the
                            # interval, centered on the tips, and no collinear
                            # source ink across that interval.
                            center_label=(label.get("kind")=="PRINTED_DIMENSION"
                                and a[axis]+.05<=bbox[axis]<=bbox[axis+2]<=b[axis]-.05
                                and abs(c[axis]-(a[axis]+b[axis])/2)<=max(2.,span*.2)
                                and (bbox[1-axis]-.12<=perp<=bbox[3-axis]+.12
                                     or .15<=distance<=min(9.,max(3.5,1.4*cross))))
                            if center_label:
                                center_label=not any(
                                    abs(q["points"][0][1-axis]-perp)<=.12
                                    and min(q["points"][1][axis],b[axis])-max(q["points"][0][axis],a[axis])>.25
                                    for i in range(grid(perp)-1,grid(perp)+2) for q in by_axis.get((axis,i),[]))
                            if transverse:
                                if a[axis]<=c[axis]<=b[axis] or not above_tail:continue
                            elif a[axis]<=c[axis]<=b[axis]:
                                if not center_label:continue
                            elif not (above_tail or end_label):continue
                            reach=min(abs(c[axis]-a[axis]),abs(c[axis]-b[axis]))
                            if end_label and label.get("source_dimension_qualifier"):
                                reach=min(reach,abs(bbox[axis+2]-a[axis]),abs(bbox[axis]-b[axis]))
                            if reach>25:continue
                            if tuple(label["source_char_range"]) in painted_label_spans:
                                adjacent.append(label)
                            else:labels.append(label)
                        # A narrow unpainted interval may be named by a
                        # separate diagonal arrow leader with a terminal elbow.
                        # Both inward arrows, both actual outward tails and
                        # both extension lines are already proved above.
                        leader_links=[]
                        if not labels and not adjacent and l.get("marker_type")==r.get("marker_type")=="OBSERVED_CURVED_STROKE_ARROW" and span<=12:
                            mid=[(a[k]+b[k])/2 for k in (0,1)]
                            markers=[m for i in range(grid(mid[0])-1,grid(mid[0])+2)
                                     for j in range(grid(mid[1])-1,grid(mid[1])+2)
                                     for m in curved_leader_markers.get((i,j),[]) if math.dist(m["tip"],mid)<=.6]
                            linked=defaultdict(list)
                            for m in markers:
                                tip=m["tip"];v=m["direction_vector"]
                                for lead in diagonal_strokes:
                                    curved_leader_checks+=1
                                    if curved_leader_checks>500000:return {**base,"status":"HOLD","reason":"CURVED_LEADER_SCAN_BUDGET"}
                                    for j in (0,1):
                                        t,e=lead["points"][j],lead["points"][1-j]
                                        if math.dist(t,tip)>.05 or not 3<=math.dist(t,e)<=40:continue
                                        u=_unit(_sub(e,t))
                                        if u is None or _dot(u,v)>-.97:continue
                                        for la in (0,1):
                                            for i in range(grid(e[1-la])-1,grid(e[1-la])+2):
                                                for tail in by_axis.get((la,i),[]):
                                                    for k in (0,1):
                                                        q,z=tail["points"][k],tail["points"][1-k]
                                                        if math.dist(e,q)>.05 or not 2<=math.dist(q,z)<=30:continue
                                                        direction=1 if z[la]>q[la] else -1
                                                        for label in candidates:
                                                            if label.get("kind")!="PRINTED_DIMENSION":continue
                                                            bbox=_association_bbox(label,la);width=bbox[la+2]-bbox[la];height=bbox[3-la]-bbox[1-la]
                                                            if width<.8*height or not bbox[1-la]-.12<=z[1-la]<=bbox[3-la]+.12:continue
                                                            near=bbox[la] if direction==1 else bbox[la+2]
                                                            if not .1<=direction*(near-z[la])<=max(5.,min(8.,1.5*height)):continue
                                                            if tuple(label["source_char_range"]) in painted_label_spans:continue
                                                            linked[tuple(label["source_char_range"])].append({"label":label,"marker":m,"diagonal_leader":lead,"terminal_tail":tail})
                            if len(linked)==1:
                                values=next(iter(linked.values()))
                                shapes={(tuple(v["marker"]["source_occurrences"]),tuple(map(tuple,v["diagonal_leader"]["points"])),tuple(map(tuple,v["terminal_tail"]["points"]))) for v in values}
                                if len(shapes)==1:
                                    labels=[values[0]["label"]];leader_links=[{k:v for k,v in q.items() if k!="label"} for q in values]
                        if not labels and not adjacent:continue
                        key=(tuple(a),tuple(b),tuple(tuple(x) for x in l["vertices"]),tuple(tuple(x) for x in r["vertices"]))
                        external_groups[key].append({"arrows":[l,r],"tails":[left,right],"ends":ends,"labels":labels,"adjacent_painted_labels":adjacent,"source_interval_leader":leader_links})
        for key,variants in external_groups.items():
            first=variants[0];a,b=key[:2];labels=first["labels"]
            if len(relationships)>=MAX_RELATIONSHIPS:return {**base,"status":"HOLD","reason":"RELATIONSHIP_BUDGET"}
            status="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" if len(labels)==1 else "CONTEXT_HELD"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_VARIABLE_DIMENSION_EXPRESSION":status="CONTEXT_HELD_CONDITIONAL_DIMENSION"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_DIMENSION_CHAIN" and not labels[0].get("printed_arithmetic_consistent"):status="CONTEXT_HELD_CHAIN_CONTRADICTION"
            relationships.append({"geometry_class":"EXTERNAL_ARROW_TAILS","shaft":None,
                "arrow_tip_interval":[list(a),list(b)],"interval_is_painted_shaft":False,
                "arrow_pairs":[v["arrows"] for v in variants],"other_opposed_pairs":[],"distinct_arrow_geometry_pairs":1,
                "tail_stroke_candidates":first["tails"],"extension_candidates":first["ends"],
                "label_candidates":labels,"adjacent_painted_label_candidates":first["adjacent_painted_labels"],
                **({"source_interval_leader":first["source_interval_leader"]} if first["source_interval_leader"] else {}),"status":status,"can_govern_quantity":False})
        # Architectural sheets may use oblique ticks instead of filled
        # arrows, and narrow filled polygons in place of actual line strokes.
        # Require two observed crossing ticks AND perpendicular extension
        # marks. Never infer the missing end from a numerical dimension.
        tick_halves=defaultdict(list)
        for s in diagonal_strokes:
            a,b=s["points"];span=math.dist(a,b);u=s["direction_vector"]
            if not 2<=span<=10 or not .4<=abs(u[0])<=.92 or not .4<=abs(u[1])<=.92:continue
            for k,t in enumerate((a,b)):
                other=(b,a)[k];tick_halves[(grid(t[0]),grid(t[1]))].append((s,t,_unit(_sub(other,t))))
        ticks=defaultdict(list);seen_ticks=set()
        for group in tick_halves.values():
            for s,t,u in group:
                for i in range(grid(t[0])-1,grid(t[0])+2):
                    for j in range(grid(t[1])-1,grid(t[1])+2):
                        for q,v,z in tick_halves.get((i,j),[]):
                            if s["source_occurrence"]==q["source_occurrence"] and s["source_segment"]==q["source_segment"]:continue
                            if math.dist(t,v)>.12 or _dot(u,z)>-.97:continue
                            key=tuple(sorted(((s["source_occurrence"],tuple(s["source_segment"])),(q["source_occurrence"],tuple(q["source_segment"])))))
                            if key in seen_ticks:continue
                            seen_ticks.add(key);center=[(t[k]+v[k])/2 for k in (0,1)]
                            record={"crossing":center,"marker_type":"OBSERVED_OBLIQUE_TICK","source_tick_strokes":[s,q]}
                            for axis in (0,1):ticks[(axis,grid(center[1-axis]))].append(record)
        for circle in circle_ends:
            for axis in (0,1):ticks[(axis,grid(circle["crossing"][1-axis]))].append(circle)
        def tick_extensions(axis,t):
            found=extensions(axis,t);other=1-axis
            for i in range(grid(t[axis])-1,grid(t[axis])+2):
                for row in bar_axes.get((other,i),[]):
                    a,b=row["points"]
                    if abs((a[axis]+b[axis])/2-t[axis])<=TOL and a[other]-TOL<=t[other]<=b[other]+TOL:found.append(row)
                    if len(found)>32:raise ValueError("AMBIGUOUS_EXTENSION_BUDGET")
            return found
        linked_spans={tuple(r["label_candidates"][0]["source_char_range"]) for r in relationships if r["status"]=="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY"}
        for bar in bars:
            axis=bar["axis"];a,b=bar["points"];perp=(a[1-axis]+b[1-axis])/2
            crossings=[]
            for i in range(grid(perp)-1,grid(perp)+2):
                for t in ticks.get((axis,i),[]):
                    pt=t["crossing"]
                    if abs(pt[1-axis]-perp)<=.25 and a[axis]-.25<=pt[axis]<=b[axis]+.25:crossings.append(t)
            groups=defaultdict(list)
            for t in crossings:groups[tuple(t["crossing"])].append(t)
            if len(groups)!=2:continue
            left,right=sorted(groups.values(),key=lambda rows:rows[0]["crossing"][axis])
            l,r=left[0]["crossing"],right[0]["crossing"];span=r[axis]-l[axis]
            if not any(t.get("marker_type")=="OBSERVED_OBLIQUE_TICK" for t in left+right):continue
            if len({t.get("marker_type") for t in left})!=1 or len({t.get("marker_type") for t in right})!=1:continue
            # Only bars painted between or just beyond both ticks qualify.
            if span<3 or l[axis]-a[axis]>10 or b[axis]-r[axis]>10:continue
            ends=[tick_extensions(axis,l),tick_extensions(axis,r)]
            labels=[];adjacent=[]
            for label in candidates:
                bbox=_association_bbox(label,axis);c=[(bbox[0]+bbox[2])/2,(bbox[1]+bbox[3])/2]
                along=bbox[axis+2]-bbox[axis];cross=bbox[3-axis]-bbox[1-axis]
                if along<.8*cross:continue
                if not l[axis]-2<=c[axis]<=r[axis]+2 or abs(c[axis]-(l[axis]+r[axis])/2)>max(3.,min(12.,span*.2)):continue
                if not .15<=max(bbox[1-axis]-perp,perp-bbox[3-axis],0.)<=min(14.,max(4.,1.8*cross)):continue
                if tuple(label["source_char_range"]) in linked_spans:adjacent.append(label)
                else:labels.append(label)
            if not labels and not adjacent:continue
            status="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" if len(labels)==1 and all(ends) else "CONTEXT_HELD"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_VARIABLE_DIMENSION_EXPRESSION":status="CONTEXT_HELD_CONDITIONAL_DIMENSION"
            if len(labels)==1 and labels[0].get("kind")=="PRINTED_DIMENSION_CHAIN" and not labels[0].get("printed_arithmetic_consistent"):status="CONTEXT_HELD_CHAIN_CONTRADICTION"
            if len(relationships)>=MAX_RELATIONSHIPS:return {**base,"status":"HOLD","reason":"RELATIONSHIP_BUDGET"}
            relationships.append({"geometry_class":"FILLED_BAR_TICK_MARKS","shaft":None,
                "arrow_tip_interval":[l,r],"interval_is_painted_shaft":False,"source_painted_bar":bar,
                "tick_crossings":[left,right],"endpoint_marker_types":[left[0]["marker_type"],right[0]["marker_type"]],"arrow_pairs":[],"other_opposed_pairs":[],"extension_candidates":ends,
                "label_candidates":labels,"adjacent_painted_label_candidates":adjacent,"status":status,"can_govern_quantity":False})
        # Native architectural CAD can paint a solid thin shaft that extends
        # beyond its split, thick oblique ticks. The measured interval is the
        # two observed crossings, not the full painted line.
        style={}
        for p in paths:
            m=p.get("object_matrix_in_pdf_space",[])
            width=p.get("local_stroke_width")
            if len(m)!=6 or type(width) not in (float,int) or width<=0 or p.get("local_dash"):continue
            u=math.hypot(m[0],m[1]);v=math.hypot(m[2],m[3])
            if u<=0 or not math.isclose(u,v,rel_tol=1e-5) or abs(m[0]*m[2]+m[1]*m[3])>1e-5*u*v:continue
            style[p["source_occurrence"]]=width*u
        def width_of(row):return style.get(row["source_occurrence"])
        def equal_width(row,width):
            value=width_of(row)
            return value is not None and math.isclose(value,width,rel_tol=.05,abs_tol=.002)
        def thick_tick(t,width):
            if t.get("marker_type")!="OBSERVED_OBLIQUE_TICK":return False
            s,q=t["source_tick_strokes"]
            a,b=width_of(s),width_of(q)
            return (a is not None and b is not None and math.isclose(a,b,rel_tol=.05)
                    and 2.5*width<=a<=10*width)
        def thin_extensions(axis,pt,width):
            return [r for r in extensions(axis,pt) if equal_width(r,width) and
                    abs((r["points"][0][axis]+r["points"][1][axis])/2-pt[axis])<=.25]
        split_groups=defaultdict(list)
        for shaft in strokes:
            axis=shaft["axis"];a,b=shaft["points"];cross=(a[1-axis]+b[1-axis])/2;width=width_of(shaft)
            if width is None or not .04<=width<=.8:continue
            marks=defaultdict(list)
            for i in range(grid(cross)-1,grid(cross)+2):
                for t in ticks.get((axis,i),[]):
                    pt=t["crossing"]
                    if (abs(pt[1-axis]-cross)<=.25 and a[axis]-.25<=pt[axis]<=b[axis]+.25
                            and thick_tick(t,width)):
                        marks[tuple(pt)].append(t)
            ordered=sorted(marks,key=lambda v:v[axis])
            if len(ordered)<2:continue
            for l,r in zip(ordered,ordered[1:]):
                span=r[axis]-l[axis]
                if span<3 or (len(ordered)==2 and (l[axis]-a[axis]>10 or b[axis]-r[axis]>10)):continue
                ends=[thin_extensions(axis,l,width),thin_extensions(axis,r,width)]
                if not all(ends):continue
                labels=[]
                for label in candidates:
                    if label.get("kind")!="PRINTED_DIMENSION":continue
                    bbox=_association_bbox(label,axis);c=[(bbox[0]+bbox[2])/2,(bbox[1]+bbox[3])/2]
                    along=bbox[axis+2]-bbox[axis];across=bbox[3-axis]-bbox[1-axis]
                    if along<.8*across or not l[axis]<=c[axis]<=r[axis] or abs(c[axis]-(l[axis]+r[axis])/2)>max(3.,min(12.,span*.2)):continue
                    if not .15<=max(bbox[1-axis]-cross,cross-bbox[3-axis],0.)<=min(12.,max(4.,1.5*across)):continue
                    labels.append(label)
                if not labels:continue
                split_groups[(l,r)].append({"shaft":shaft,"tick_crossings":[marks[l],marks[r]],"extension_candidates":ends,"label_candidates":labels,"effective_shaft_width":width})
        for (l,r),variants in split_groups.items():
            first=variants[0];labels={tuple(q["source_char_range"]):q for v in variants for q in v["label_candidates"]}
            status="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" if len(labels)==1 else "CONTEXT_HELD"
            if len(relationships)>=MAX_RELATIONSHIPS:return {**base,"status":"HOLD","reason":"RELATIONSHIP_BUDGET"}
            relationships.append({"geometry_class":"STROKED_SHAFT_SPLIT_THICK_TICKS","shaft":None,"arrow_tip_interval":[list(l),list(r)],
                "interval_is_painted_shaft":False,"source_painted_shaft":first["shaft"],"source_variants":variants,
                "tick_crossings":first["tick_crossings"],"extension_candidates":first["extension_candidates"],
                "arrow_pairs":[],"other_opposed_pairs":[],"label_candidates":list(labels.values()),"status":status,"can_govern_quantity":False})
        # Some native exporters intentionally interrupt the painted shaft
        # at the written value, and paint each tick as two closed triangles.
        # The gap is explicitly NOT painted geometry. Both actual strokes,
        # exact filled source primitives and crossed extension evidence survive.
        def triangle_tick_hits(pt):
            return [t for i in range(grid(pt[0])-1,grid(pt[0])+2) for j in range(grid(pt[1])-1,grid(pt[1])+2)
                    for t in triangle_ticks.get((i,j),[]) if math.dist(t["crossing"],pt)<=.25]
        solid_occurrences={p["source_occurrence"] for p in paths if not p.get("local_dash")}
        gapped_pair_checks=0
        for label in candidates:
            if label.get("kind")!="PRINTED_DIMENSION":continue
            bbox=label["bbox"];cx=(bbox[0]+bbox[2])/2;cy=(bbox[1]+bbox[3])/2
            for axis in (0,1):
                along=(cx,cy)[axis];perp=(cx,cy)[1-axis]
                left=[];right=[]
                for i in range(grid(bbox[1-axis])-1,grid(bbox[3-axis])+2):
                    for row in by_axis.get((axis,i),[]):
                        if row["source_occurrence"] not in solid_occurrences:continue
                        a,b=row["points"];cross=(a[1-axis]+b[1-axis])/2
                        if not bbox[1-axis]-.12<=cross<=bbox[3-axis]+.12:continue
                        if bbox[axis]-4<=b[axis]<=bbox[axis]+.25 and triangle_tick_hits(a):
                            left.append((row,triangle_tick_hits(a)))
                        if bbox[axis+2]-.25<=a[axis]<=bbox[axis+2]+4 and triangle_tick_hits(b):
                            right.append((row,triangle_tick_hits(b)))
                paired={}
                for l,lt in left:
                    a,b=l["points"]
                    for r,rt in right:
                        gapped_pair_checks+=1
                        if gapped_pair_checks>100000:return {**base,"status":"HOLD","reason":"GAPPED_PAIR_BUDGET"}
                        c,d=r["points"]
                        if l==r or not b[axis]<c[axis] or abs((a[1-axis]+b[1-axis]-c[1-axis]-d[1-axis])/2)>.12:continue
                        if abs((b[axis]+c[axis])/2-along)>1.8:continue
                        if not (a[axis]<along<d[axis]):continue
                        ends=[extensions(axis,a),extensions(axis,d)]
                        if not all(ends):continue
                        key=tuple(tuple(p) for p in (a,b,c,d))
                        paired.setdefault(key,[]).append((l,r,lt,rt,ends))
                if not paired:continue
                for coords,variants in paired.items():
                    l,r,lt,rt,ends=variants[0];a,b,c,d=coords
                    status="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" if len(paired)==1 else "CONTEXT_HELD"
                    if len(relationships)>=MAX_RELATIONSHIPS:return {**base,"status":"HOLD","reason":"RELATIONSHIP_BUDGET"}
                    relationships.append({"geometry_class":"GAPPED_NATIVE_SHAFT_TWO_TRIANGLE_TICKS","shaft":None,
                        "arrow_tip_interval":[list(a),list(d)],"interval_is_painted_shaft":False,"source_painted_shaft_parts":[l,r],
                        "unpainted_gap":[list(b),list(c)],"tick_crossings":[lt,rt],"extension_candidates":ends,
                        "source_variants":[{"parts":[x,y],"ticks":[u,v],"extension_candidates":e} for x,y,u,v,e in variants],
                        "arrow_pairs":[],"other_opposed_pairs":[],"label_candidates":[label],"status":status,"can_govern_quantity":False})
        # CAD print drivers also interrupt an ordinary filled-arrow shaft
        # under its label. Pair exact outward-tip strokes, not a generated
        # line, and require one spatially contained written label and the
        # independent extensions. Adjacent chain arrows are not interchangeable.
        filled_gap_scan_checks=0
        for label in candidates:
            if label.get("kind") not in ("PRINTED_DIMENSION","PRINTED_VARIABLE_DIMENSION_EXPRESSION"):continue
            for axis in (0,1):
                bbox=_association_bbox(label,axis)
                v=1-axis;along=(bbox[axis]+bbox[axis+2])/2
                width=bbox[axis+2]-bbox[axis];height=bbox[v+2]-bbox[v]
                transverse=_transverse_dimension_label(label,axis)
                if (width<.8*height and not transverse) or not (width>0 and height>0):continue
                margin=max(2.,min(8.,1.5*height))
                left=[];right=[];local=[]
                for i in range(grid(bbox[v]-.25),grid(bbox[v+2]+.25)+1):
                    for row in by_axis.get((axis,i),[]):
                        filled_gap_scan_checks+=1
                        if filled_gap_scan_checks>2_000_000:return {**base,"status":"HOLD","reason":"FILLED_GAP_SCAN_BUDGET"}
                        if row["source_occurrence"] not in solid_occurrences:continue
                        a,b=row["points"];cross=(a[v]+b[v])/2
                        if not bbox[v]-.25<=cross<=bbox[v+2]+.25:continue
                        local.append(row)
                        if bbox[axis]-margin<=b[axis]<=bbox[axis]+margin and a[axis]<along:
                            hits=[q for q in arrow_hits(axis,a) if q["direction"]==-1 and a[axis]<q["base_midpoint"][axis]<=b[axis]]
                            if hits:left.append((row,hits))
                        if bbox[axis+2]-margin<=a[axis]<=bbox[axis+2]+margin and b[axis]>along:
                            hits=[q for q in arrow_hits(axis,b) if q["direction"]==1 and a[axis]<=q["base_midpoint"][axis]<b[axis]]
                            if hits:right.append((row,hits))
                paired=defaultdict(list)
                for l,lh in left:
                    a,b=l["points"]
                    for r,rh in right:
                        gapped_pair_checks+=1
                        if gapped_pair_checks>100000:return {**base,"status":"HOLD","reason":"GAPPED_PAIR_BUDGET"}
                        c,d=r["points"]
                        if l==r or not b[axis]<along<c[axis] or abs(a[v]-b[v])>.12 or abs(c[v]-d[v])>.12 or abs(a[v]-c[v])>.12:continue
                        gap=c[axis]-b[axis]
                        if gap<.5*width or gap>width+2*margin or abs((b[axis]+c[axis])/2-along)>margin:continue
                        # Never infer a gap across actually observed ink or
                        # another dimension junction inside the label interval.
                        if any(abs(q["points"][0][v]-a[v])<=.12 and min(q["points"][1][axis],c[axis])-max(q["points"][0][axis],b[axis])>.25 for q in local):continue
                        ends=[extensions(axis,a),extensions(axis,d)]
                        if not all(ends):continue
                        combos=[(x,y) for x in lh for y in rh if x["source_occurrence"]!=y["source_occurrence"] and
                                (not transverse or x.get("marker_type")==y.get("marker_type")=="OBSERVED_CURVED_STROKE_ARROW")]
                        if not combos:continue
                        key=tuple(tuple(p) for p in (a,b,c,d))
                        paired[key].append((l,r,combos,ends))
                for coords,variants in paired.items():
                    l,r,_,ends=variants[0];a,b,c,d=coords
                    combos=[q for _,_,ps,_ in variants for q in ps]
                    groups={(tuple(tuple(pt) for pt in x["vertices"]),tuple(tuple(pt) for pt in y["vertices"])) for x,y in combos}
                    status="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" if len(paired)==1 and len(groups)==1 else "CONTEXT_HELD"
                    if label.get("kind")=="PRINTED_VARIABLE_DIMENSION_EXPRESSION":status="CONTEXT_HELD_CONDITIONAL_DIMENSION"
                    if len(relationships)>=MAX_RELATIONSHIPS:return {**base,"status":"HOLD","reason":"RELATIONSHIP_BUDGET"}
                    curved=all(x.get("marker_type")==y.get("marker_type")=="OBSERVED_CURVED_STROKE_ARROW" for x,y in combos)
                    relationships.append({"geometry_class":"GAPPED_NATIVE_SHAFT_CURVED_ARROWS" if curved else "GAPPED_NATIVE_SHAFT_FILLED_ARROWS","shaft":None,
                        "arrow_tip_interval":[list(a),list(d)],"interval_is_painted_shaft":False,
                        "source_painted_shaft_parts":[l,r],"unpainted_gap":[list(b),list(c)],
                        "arrow_pairs":[list(q) for q in combos],"distinct_arrow_geometry_pairs":len(groups),
                        "other_opposed_pairs":[],"extension_candidates":ends,"label_candidates":[label],
                        "source_variants":[{"parts":[x,y],"arrow_pairs":[list(q) for q in ps],"extension_candidates":e} for x,y,ps,e in variants],
                        "status":status,"can_govern_quantity":False})
        gap_labels=defaultdict(set)
        for r in relationships:
            if r.get("geometry_class") in ("GAPPED_NATIVE_SHAFT_TWO_TRIANGLE_TICKS","GAPPED_NATIVE_SHAFT_FILLED_ARROWS","GAPPED_NATIVE_SHAFT_CURVED_ARROWS"):
                key=tuple(tuple(p) for p in r["arrow_tip_interval"]+r["unpainted_gap"])
                gap_labels[key].add(tuple(r["label_candidates"][0]["source_char_range"]))
        for r in relationships:
            if r.get("geometry_class") in ("GAPPED_NATIVE_SHAFT_TWO_TRIANGLE_TICKS","GAPPED_NATIVE_SHAFT_FILLED_ARROWS","GAPPED_NATIVE_SHAFT_CURVED_ARROWS"):
                key=tuple(tuple(p) for p in r["arrow_tip_interval"]+r["unpainted_gap"])
                if len(gap_labels[key])>1:r["status"]="CONTEXT_HELD_AMBIGUOUS_LABEL"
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
