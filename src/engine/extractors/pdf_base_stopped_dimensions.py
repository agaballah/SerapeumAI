"""Source-only triangular dimension markers with shafts ending at arrow bases.

No missing shaft is reconstructed. Candidate label paths must be bounded by the
actual source gap or adjacent external tail, and follow the marker paint group.
"""
import math
from src.application.services.pdfium_dimension_relationships import _triangle, _axis


def _consecutive(a,b):
    p,_,i=a.rpartition("/");q,_,j=b.rpartition("/")
    return p==q and i.isdecimal() and j.isdecimal() and int(j)==int(i)+1


def discover(projected):
    if projected.get("status")!="PROJECTED_SOURCE_PATHS":return []
    box=projected["page_frame"]["box"]
    paths=projected["paths"]
    if len(paths)>25000:raise ValueError("BASE_STOPPED_PATH_BUDGET")
    def point(q):return [q[2]-box[0],box[3]-q[3]]
    arrows=[];lines=[];glyphs=[]
    for i,p in enumerate(paths):
        if p.get("visibility")=="EXPLICIT_CLIP_REVIEW_REQUIRED":continue
        seq=p["points"]
        if not seq:continue
        pts=[point(v) for v in seq]
        if p.get("stroke") and p.get("fill_mode") and seq[0][1]==2 and all(v[1]==0 for v in seq[1:]):
            a=_triangle(pts)
            if a and a["axis"] is not None:arrows.append((i,{**a,"source_occurrence":p["source_occurrence"]}))
        if p.get("stroke") and not p.get("fill_mode") and p.get("local_dash")==[]:
            if len(pts)==2 and seq[1][1]==0:
                axis=_axis(*pts)
                if axis is not None:
                    lines.append((i,{"source_occurrence":p["source_occurrence"],"source_segment":[v[0] for v in seq],"axis":axis,"points":sorted(pts,key=lambda v:v[axis])}))
            bbox=[min(v[0] for v in pts),min(v[1] for v in pts),max(v[0] for v in pts),max(v[1] for v in pts)]
            if .1<=max(bbox[2]-bbox[0],bbox[3]-bbox[1])<=12:
                glyphs.append((i,p["source_occurrence"],bbox))
    if len(arrows)>2000 or len(lines)>25000:raise ValueError("BASE_STOPPED_GEOMETRY_BUDGET")
    # Adjacent arrow paint operations must be geometrically opposed, with
    # matching shape, both actual base-tail links and distinct extensions.
    out=[]
    for (li,l),(ri,r) in zip(arrows,arrows[1:]):
        if ri!=li+1 or not _consecutive(l["source_occurrence"],r["source_occurrence"]) or l["axis"]!=r["axis"] or l["direction"]==r["direction"]:continue
        axis=l["axis"];cross=1-axis
        if l["tip"][axis]>r["tip"][axis]:l,r=r,l
        a,b=l["tip"],r["tip"];span=b[axis]-a[axis]
        if span<3 or abs(a[cross]-b[cross])>.12:continue
        la,rb=l["base_midpoint"],r["base_midpoint"]
        if abs(math.dist(a,la)-math.dist(b,rb))>.15:continue
        internal=l["direction"]==-1
        if internal and not a[axis]<la[axis]<rb[axis]<b[axis]:continue
        if not internal and not la[axis]<a[axis]<b[axis]<rb[axis]:continue
        matches=[];ends=[]
        for tip,base,direction in ((a,la,1 if internal else -1),(b,rb,-1 if internal else 1)):
            hit=[];ext=[]
            for j,s in lines:
                if not li-8<=j<ri:continue
                u,v=s["points"]
                if s["axis"]==axis:
                    t,z=(u,v) if direction==1 else (v,u)
                    if math.dist(t,base)<=.13 and abs(z[cross]-tip[cross])<=.12 and direction*(z[axis]-t[axis])>=2:hit.append((s,z))
                elif abs((u[axis]+v[axis])/2-tip[axis])<=.12 and u[cross]-.12<=tip[cross]<=v[cross]+.12:
                    ext.append(s)
            if len(hit)!=1 or not ext:break
            matches.append(hit[0]);ends.append(ext)
        if len(matches)!=2:continue
        left,right=matches;g0,g1=left[1][axis],right[1][axis];perp=(a[cross]+b[cross])/2
        if internal:
            if not 2<=g1-g0<=72:continue
            if any(s["axis"]==axis and abs(s["points"][0][cross]-perp)<=.12 and min(g1,s["points"][1][axis])-max(g0,s["points"][0][axis])>.25 for _,s in lines):continue
        if not internal and any(s["axis"]==axis and abs(s["points"][0][cross]-perp)<=.12 and min(b[axis],s["points"][1][axis])-max(a[axis],s["points"][0][axis])>.25 for _,s in lines):continue
        # Select only the immediately following bounded source stroke glyphs.
        # Their bounds prove location; OCR will see real source pixels.
        selected=[]
        last_tail=max(j for j,s in lines if s in (left[0],right[0]))
        for j,occ,bb in glyphs:
            if internal and not ri<j<=ri+30:continue
            if not internal and not last_tail<j<li:continue
            c=[(bb[k]+bb[k+2])/2 for k in (0,1)]
            if internal:
                ok=g0-.1<=bb[axis]<=bb[axis+2]<=g1+.1 and abs(c[cross]-perp)<=12
            else:
                ok=(min(g0,g1)-3<=c[axis]<=max(g0,g1)+3 and .2<=abs(c[cross]-perp)<=16)
            if not ok:continue
            if selected and j!=selected[-1][0]+1:break
            selected.append((j,occ,bb))
        if not selected:continue
        if not all(_consecutive(x[1],y[1]) for x,y in zip(selected,selected[1:])):continue
        # A source path following a separate annotation must not be added
        # across a blank sequence: exact consecutive paint occurrences only.
        if internal and (selected[0][0]!=ri+1 or not _consecutive(paths[ri]["source_occurrence"],selected[0][1])):continue
        if not internal and (selected[0][0]!=last_tail+1 or selected[-1][0]!=li-1 or not _consecutive(selected[-1][1],paths[li]["source_occurrence"])):continue
        out.append({"geometry_class":"BASE_STOPPED_TRIANGLE_GAPPED" if internal else "BASE_STOPPED_TRIANGLE_EXTERNAL",
                    "arrow_tip_interval":[a,b],"interval_is_painted_shaft":False,"source_shaft_parts":[left[0],right[0]],
                    "arrow_pairs":[[l,r]],"distinct_arrow_geometry_pairs":1,"extension_candidates":ends,
                    "glyph_paths":[{"source_occurrence":occ,"bbox":bb} for _,occ,bb in selected],
                    "axis":axis,"status":"CONTEXT_HELD","can_govern_quantity":False})
    return out
