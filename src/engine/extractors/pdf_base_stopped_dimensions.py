"""Source-only triangular dimension markers with shafts ending at arrow bases.

No missing shaft is reconstructed. Candidate label paths must form a bounded
consecutive source paint group beside an observed interval or external tails.
"""
import math
from src.application.services.pdfium_dimension_relationships import _triangle, _axis


def _consecutive(a,b):
    p,_,i=a.rpartition("/");q,_,j=b.rpartition("/")
    return p==q and i.isdecimal() and j.isdecimal() and int(j)==int(i)+1


def _dot(a,b):return a[0]*b[0]+a[1]*b[1]


def _sub(a,b):return [a[0]-b[0],a[1]-b[1]]


def _dist_segment(p,a,b):
    v=_sub(b,a);length2=_dot(v,v)
    if not length2:return math.dist(p,a)
    t=max(0,min(1,_dot(_sub(p,a),v)/length2))
    return math.dist(p,[a[k]+t*v[k] for k in (0,1)])


def _bbox(rows):
    return [min(q[2][0] for q in rows),min(q[2][1] for q in rows),
            max(q[2][2] for q in rows),max(q[2][3] for q in rows)]


def discover(projected):
    if projected.get("status")!="PROJECTED_SOURCE_PATHS":return []
    box=projected["page_frame"]["box"];paths=projected["paths"]
    if len(paths)>25000:raise ValueError("BASE_STOPPED_PATH_BUDGET")
    def point(q):return [q[2]-box[0],box[3]-q[3]]
    arrows=[];lines=[];glyphs={}
    for i,p in enumerate(paths):
        if p.get("visibility")=="EXPLICIT_CLIP_REVIEW_REQUIRED":continue
        seq=p["points"]
        if not seq:continue
        pts=[point(v) for v in seq]
        if p.get("stroke") and p.get("fill_mode") and seq[0][1]==2 and all(v[1]==0 for v in seq[1:]):
            a=_triangle(pts)
            if a:arrows.append((i,{**a,"source_occurrence":p["source_occurrence"]}))
        if p.get("stroke") and not p.get("fill_mode") and p.get("local_dash")==[]:
            for j in range(1,len(seq)):
                if seq[j][1]!=0 or seq[j-1][1] not in (0,2):continue
                a,b=pts[j-1:j+1]
                if math.dist(a,b)<2:continue
                lines.append((i,{"source_occurrence":p["source_occurrence"],"source_segment":[seq[j-1][0],seq[j][0]],"axis":_axis(a,b),"points":[a,b]}))
            bbox=[min(v[0] for v in pts),min(v[1] for v in pts),max(v[0] for v in pts),max(v[1] for v in pts)]
            if .1<=max(bbox[2]-bbox[0],bbox[3]-bbox[1])<=12:glyphs[i]=(i,p["source_occurrence"],bbox)
    if len(arrows)>2000 or len(lines)>25000:raise ValueError("BASE_STOPPED_GEOMETRY_BUDGET")
    out=[]
    for (li,l),(ri,r) in zip(arrows,arrows[1:]):
        if ri!=li+1 or not _consecutive(l["source_occurrence"],r["source_occurrence"]):continue
        a,b=l["tip"],r["tip"]
        axis=0 if abs(b[0]-a[0])>=abs(b[1]-a[1]) else 1
        if a[axis]>b[axis]:l,r=r,l;a,b=b,a
        span=math.dist(a,b)
        if span<3:continue
        u=[(b[k]-a[k])/span for k in (0,1)];v=[-u[1],u[0]]
        def loc(p):
            d=_sub(p,a);return [_dot(d,u),_dot(d,v)]
        la,rb=l["base_midpoint"],r["base_midpoint"]
        if abs(math.dist(a,la)-math.dist(b,rb))>.15 or abs(loc(la)[1])>.13 or abs(loc(rb)[1])>.13:continue
        ldir,rdir=_dot(l["direction_vector"],u),_dot(r["direction_vector"],u)
        if abs(ldir)<.995 or abs(rdir)<.995 or ldir*rdir>=0:continue
        internal=ldir<0
        if internal and not 0<loc(la)[0]<loc(rb)[0]<span:continue
        if not internal and not loc(la)[0]<0<span<loc(rb)[0]:continue
        matches=[];ends=[]
        for tip,base,direction in ((a,la,1 if internal else -1),(b,rb,-1 if internal else 1)):
            hit=[];ext=[]
            for j,s in lines:
                if not li-24<=j<ri:continue
                x,y=s["points"];q,z=(x,y) if math.dist(x,base)<=math.dist(y,base) else (y,x)
                if math.dist(q,base)<=.13 and abs(loc(z)[1])<=.13 and direction*(loc(z)[0]-loc(q)[0])>=2:
                    hit.append((j,s,z))
                elif abs(loc(x)[0]-loc(y)[0])<=.10*math.dist(x,y) and _dist_segment(tip,x,y)<=.13:
                    ext.append(s)
            if len(hit)!=1:break
            # Some dimension marks attach to previously painted structural
            # edges rather than separately painted extensions. Accept only
            # actual perpendicular non-short segments crossing the tip.
            if not ext:
                for j,s in lines:
                    if j>=li-24:continue
                    x,y=s["points"]
                    if math.dist(x,y)>=5 and abs(loc(x)[0]-loc(y)[0])<=.10*math.dist(x,y) and _dist_segment(tip,x,y)<=.13:ext.append(s)
            if not ext:break
            matches.append(hit[0]);ends.append(ext)
        if len(matches)!=2:continue
        left,right=matches;g0,g1=loc(left[2])[0],loc(right[2])[0]
        # Two separate source endpoints, not a fabricated connecting line.
        lo,hi=(g0,g1) if internal else (0.,span)
        if internal and not 2<=hi-lo<=72:continue
        if any(abs(loc(s["points"][0])[1])<=.12 and abs(loc(s["points"][1])[1])<=.12 and
               min(hi,max(loc(t)[0] for t in s["points"]))-max(lo,min(loc(t)[0] for t in s["points"]))>.25 for _,s in lines):continue
        used={s["source_occurrence"] for end in ends for s in end}|{left[1]["source_occurrence"],right[1]["source_occurrence"]}
        last_tail=max(left[0],right[0])
        def contiguous(start,stop):
            result=[]
            for j in range(start,stop):
                q=glyphs.get(j)
                if q is None or q[1] in used:break
                if result:
                    if not _consecutive(result[-1][1],q[1]):break
                    old=result[-1][2];new=q[2]
                    if max(new[0]-old[2],old[0]-new[2],new[1]-old[3],old[1]-new[3])>12:break
                result.append(q)
            return result
        def valid(rows):
            if not rows:return False
            bb=_bbox(rows)
            if bb[2]-bb[0]>72 or bb[3]-bb[1]>24:return False
            coords=[loc(p) for p in ((bb[0],bb[1]),(bb[0],bb[3]),(bb[2],bb[1]),(bb[2],bb[3]))]
            xs=[p[0] for p in coords];ys=[p[1] for p in coords]
            if internal:
                return g0-.15<=min(xs)<=max(xs)<=g1+.15 and max(0,min(ys),-max(ys))<=12
            # The contiguous label enclosure must approach the actual
            # tip/tail region and be supported by the neighboring paint group.
            return (max(xs)>=min(g0,g1)-6 and min(xs)<=max(g0,g1)+6
                    and max(0,min(ys),-max(ys))<=12 and max(abs(y) for y in ys)<=48)
        candidates=[]
        after=contiguous(ri+1,min(len(paths),ri+31))
        # Stop internal labels at the first glyph that leaves the real gap;
        # likewise external groups cannot absorb the next drawing mark.
        for k in range(len(after),0,-1):
            row=after[:k]
            if valid(row) and _consecutive(paths[ri]["source_occurrence"],row[0][1]):
                candidates.append(row);break
        if not internal:
            before=contiguous(last_tail+1,li)
            if before and before[-1][0]==li-1 and _consecutive(before[-1][1],paths[li]["source_occurrence"]) and valid(before):
                candidates.append(before)
        if len(candidates)!=1:continue
        selected=candidates[0]
        out.append({"geometry_class":"BASE_STOPPED_TRIANGLE_GAPPED" if internal else "BASE_STOPPED_TRIANGLE_EXTERNAL",
                    "arrow_tip_interval":[a,b],"interval_is_painted_shaft":False,"source_shaft_parts":[left[1],right[1]],
                    "arrow_pairs":[[l,r]],"distinct_arrow_geometry_pairs":1,"extension_candidates":ends,
                    "glyph_paths":[{"source_occurrence":occ,"bbox":bb} for _,occ,bb in selected],
                    "axis":axis,"status":"CONTEXT_HELD","can_govern_quantity":False})
    return out


def compound_marker_pairs(projected):
    """Detect exact opposed filled triangles in a single paint occurrence.

    Other geometry is not reconstructed here. Keep indices of both original
    closed subpaths so a later bounded reader can link their actual strokes.
    """
    if projected.get("status")!="PROJECTED_SOURCE_PATHS":return []
    box=projected["page_frame"]["box"];out=[]
    for p in projected["paths"]:
        if p.get("visibility")=="EXPLICIT_CLIP_REVIEW_REQUIRED" or not p.get("fill_mode") or p.get("stroke"):continue
        seq=p["points"]
        if len(seq)!=8 or [q[1] for q in seq]!=[2,0,0,0,2,0,0,0] or not seq[3][4] or not seq[7][4]:continue
        triangles=[]
        for sub in (seq[:4],seq[4:]):
            a=_triangle([[q[2]-box[0],box[3]-q[3]] for q in sub])
            if a is None:break
            triangles.append({**a,"source_occurrence":p["source_occurrence"],"source_segment":[q[0] for q in sub]})
        if len(triangles)!=2:continue
        a,b=triangles;d=_sub(b["tip"],a["tip"]);span=math.hypot(*d)
        if span<3:continue
        u=[x/span for x in d];v=[-u[1],u[0]]
        A,B=_dot(a["direction_vector"],u),_dot(b["direction_vector"],u)
        if A*B>=0 or min(abs(A),abs(B))<.995:continue
        if abs(_dot(_sub(a["base_midpoint"],a["tip"]),v))>.13 or abs(_dot(_sub(b["base_midpoint"],b["tip"]),v))>.13:continue
        if abs(math.dist(a["tip"],a["base_midpoint"])-math.dist(b["tip"],b["base_midpoint"]))>.15:continue
        out.append({"source_occurrence":p["source_occurrence"],"arrow_pair":triangles,
                    "status":"COMPOUND_MARKER_SHAFT_AND_TEXT_REVIEW_REQUIRED","can_govern_quantity":False})
    return out
