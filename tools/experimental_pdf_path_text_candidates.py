"""Source-geometry-led local OCR candidates for visible outlined drawing text.

Groups small painted/stroked path components by their line envelope, without
requiring dimension arrows. Every reading remains review-only; drawing
geometry is not asserted to be text. The original page render is untouched.
"""
from __future__ import annotations
import math,hashlib,io
from statistics import median
from PIL import Image
from src.engine.extractors.pdf_outlined_dimension_review import _display_point,_batch
from src.engine.extractors.pdf_resource_limits import guarded_pixmap

MAX_PARTS=5000
MAX_REGIONS=120
MAX_PIXELS=24_000_000


def _box(points):
    return [min(p[0] for p in points),min(p[1] for p in points),max(p[0] for p in points),max(p[1] for p in points)]


def _parts(projected):
    f=projected["page_frame"];b=f["box"];parts=[]
    for path in projected["paths"]:
        if path.get("visibility")=="EXPLICIT_CLIP_REVIEW_REQUIRED" or not (path.get("stroke") or path.get("fill_mode")):continue
        sub=[]
        def keep():
            if len(sub)<2:return
            pts=[_display_point([v[2]-b[0],b[3]-v[3]],f) for v in sub];a=_box(pts)
            w,h=a[2]-a[0],a[3]-a[1]
            if 0<=w<=22 and 0<=h<=15 and max(w,h)>=.3:
                parts.append({"box":a,"source_occurrence":path["source_occurrence"],"segment_range":[sub[0][0],sub[-1][0]],"points":len(sub),"filled":bool(path.get("fill_mode"))})
        for pt in path["points"]:
            if pt[1]==2 and sub:keep();sub=[]
            sub.append(pt)
        keep()
        if len(parts)>MAX_PARTS:raise ValueError("Outlined path component budget")
    return parts


def discover_regions(projected):
    if projected.get("status")!="PROJECTED_SOURCE_PATHS":raise ValueError("Native path evidence unavailable")
    parts=_parts(projected)
    # At least three true multi-segment/filled anchors in a common row:
    # single strokes can supplement but cannot create an OCR line alone.
    anchors=[p for p in parts if 2<=p["box"][3]-p["box"][1]<=15 and .25<=p["box"][2]-p["box"][0] and (p["points"]>=3 or p["filled"])]
    anchors.sort(key=lambda p:p["box"][3]);par=list(range(len(anchors)))
    def find(i):
        while i!=par[i]:par[i]=par[par[i]];i=par[i]
        return i
    for i,a in enumerate(anchors):
        A=a["box"];ah=A[3]-A[1]
        for j in range(i+1,len(anchors)):
            B=anchors[j]["box"];bh=B[3]-B[1];height=max(ah,bh)
            if B[3]-A[3]>4.6:break
            if min(ah,bh)<.6*height or abs(B[3]-A[3])>.24*height or abs(B[1]-A[1])>.36*height:continue
            gap=max(0,max(A[0],B[0])-min(A[2],B[2]))
            if gap<=2.6*height:par[find(i)]=find(j)
    grouped={}
    for i,a in enumerate(anchors):grouped.setdefault(find(i),[]).append(a)
    out=[]
    for group in grouped.values():
        if len(group)<3:continue
        h=median(p["box"][3]-p["box"][1] for p in group);a=_box([(p["box"][i],p["box"][i+1]) for p in group for i in (0,2)])
        if a[2]-a[0]<1.15*h or a[3]-a[1]>1.65*h:continue
        # Bring in narrow straight strokes, punctuation, and isolated letters
        # only in the established row envelope. Crop original pixels, not
        # reconstructed or masked path glyphs.
        lead=2.0*h
        support=[p for p in parts if (p["box"][0]>=a[0]-lead and p["box"][2]<=a[2]+lead and
                  p["box"][1]>=a[1]-.35*h and p["box"][3]<=a[3]+.35*h)]
        if not support:continue
        b=_box([(p["box"][i],p["box"][i+1]) for p in support for i in (0,2)])
        if b[2]-b[0]>420:continue
        out.append({"bbox_display_points":[b[0]-.50*h,b[1]-.26*h,b[2]+.50*h,b[3]+.26*h],
                    "source_parts":[{"occurrence":p["source_occurrence"],"segment_range":p["segment_range"]} for p in support],
                    "anchor_count":len(group)})
    if len(out)>MAX_REGIONS:raise ValueError("Outlined text region budget")
    return sorted(out,key=lambda r:(r["bbox_display_points"][1],r["bbox_display_points"][0]))


def review(page,projected,lang):
    base={"schema":"pdf-path-text-candidate/v1","authority":"OCR_REVIEW_ONLY","can_govern_truth":False,"can_govern_quantity":False,
          "source_sha256":projected.get("source_sha256"),"physical_page_no":projected.get("page_no"),
          "source_manifest_sha256":projected.get("chunk_set_sha256"),"observations":[]}
    try:
        regions=discover_regions(projected)
        if not regions:return {**base,"status":"NO_CANDIDATE_REGIONS"}
        w,h=page.rect[2]-page.rect[0],page.rect[3]-page.rect[1]
        dpi=min(300,int(72*math.sqrt(MAX_PIXELS/(w*h))))
        if dpi<225:raise ValueError("Path text render budget")
        pix=guarded_pixmap(page,dpi=dpi,max_pixels=MAX_PIXELS)
        with Image.open(io.BytesIO(pix.tobytes("png"))) as tmp:im=tmp.convert("RGB")
        scale=dpi/72
        crops=[];rows=[]
        for r in regions:
            b=r["bbox_display_points"]
            box=[max(0,math.floor(b[0]*scale)),max(0,math.floor(b[1]*scale)),min(im.width,math.ceil(b[2]*scale)),min(im.height,math.ceil(b[3]*scale))]
            if box[0]>=box[2] or box[1]>=box[3]:continue
            crop=im.crop(box);crops.append(crop);rows.append({**r,"source_bbox_px":box,"crop_rgb_sha256":hashlib.sha256(crop.tobytes()).hexdigest(),"crop_size_px":list(crop.size)})
        # Fixed ordered batches prevent excessive padded atlas memory.
        for start in range(0,len(crops),20):
            data,_=_batch(crops[start:start+20],lang,timeout=15,psm=7)
            for r,words in zip(rows[start:start+20],data):
                l,t,_,_=r["source_bbox_px"]
                r["raw_text"]=" ".join(w["text"] for w in words)
                r["words"]=[{**w,"source_render_bbox_px":[w["crop_bbox_px"][0]+l,w["crop_bbox_px"][1]+t,w["crop_bbox_px"][2]+l,w["crop_bbox_px"][3]+t]} for w in words]
        return {**base,"status":"OCR_CANDIDATES_UNVERIFIED","render_dpi":dpi,"render_size":list(im.size),"render_rgb_sha256":hashlib.sha256(im.tobytes()).hexdigest(),"language":lang,"observations":rows}
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OSError,OverflowError) as exc:return {**base,"status":"HOLD","reason":str(exc)[:180]}
