"""Local pixel candidates for vertically stacked mixed-number fractions.

This is not a drawing-scale calculation, unit interpretation, full dimension
or engineering fact. A small mark near the fraction is an observed shape;
its meaning is never inferred. Both literal recognizer results remain separate.
"""
from __future__ import annotations
import hashlib
import math
import re
from collections import defaultdict

MAX_PIXELS = 24_000_000
MAX_PER_ANGLE = 32
MAX_COMPONENTS = 24_000


def discover(image):
    """Find contextual fraction-like strokes on original oriented pixels."""
    import cv2
    import numpy as np
    gray=np.asarray(image.convert("L"))
    ink=(gray<160).astype("uint8")*255
    _,labels,stats,_=cv2.connectedComponentsWithStats(ink)
    del labels
    if len(stats)>MAX_COMPONENTS:return [],"COMPONENT_BUDGET_REACHED"
    comps=[tuple(map(int,r)) for r in stats[1:] if r[4]>=5 and 2<=r[2]<=180 and 2<=r[3]<=240]
    grid=defaultdict(list)
    for i,(x,y,w,h,area) in enumerate(comps):grid[x//80,y//80].append(i)
    def nearby(x,y,rad):
        for i in range((x-rad)//80,(x+rad)//80+1):
            for j in range((y-rad)//80,(y+rad)//80+1):
                yield from grid.get((i,j),())
    def context(x,y,w,h):
        left=[];right=[];mid=y+h/2
        for i in nearby(x,y,round(2*h)):
            X,Y,W,H,area=comps[i]
            if 0<=x-X-W<=.55*h and .33*h<=H<=.75*h and abs(Y+H/2-mid)<=.25*h and .15*H<=W<=1.3*H:
                left.append((abs(X+W-x)+abs(Y+H/2-mid),i))
            if 0<=X-x-w<=.45*h and .08*h<=H<=.45*h and .08*h<=W<=.45*h and abs(Y+H/2-mid)<=.35*h:
                right.append((abs(X-x-w)+abs(Y+H/2-mid),i))
        return sorted(left),sorted(right)
    rows=[]
    def add(x,y,w,h,kind,top,bottom,separator=None):
        ls,rs=context(x,y,w,h)
        if not ls or not rs:return
        def bounds(i):
            X,Y,W,H,_=comps[i];return [X,Y,X+W,Y+H]
        rows.append({"stack_box":[x,y,x+w,y+h],"geometry":kind,"top":top,"bottom":bottom,
                     "adjacent_left":bounds(ls[0][1]),"adjacent_right_mark":bounds(rs[0][1]),**({"separator":separator} if separator is not None else {})})
    for x,y,w,h,area in comps:
        if 14<=h<=180 and 1.85<=h/w<=4.2 and .20<=area/(h*w)<=.85:
            profile=(ink[y:y+h,x:x+w]>0).sum(1)
            mids=range(max(1,round(h*.42)),min(h-1,round(h*.58)+1))
            split=min(mids,key=lambda k:(profile[k-1]+profile[k]+profile[k+1],abs(h/2-k)))
            add(x,y,w,h,"CONNECTED_STACK",[x,y,x+w,y+split],[x,y+split,x+w,y+h])
        # A broad stacked fraction may have a multi-digit denominator.
        # Only a directly observed full-width central stroke admits this
        # wider aspect range; no guessed separator or denominator character.
        if 20<=h<=180 and 1.15<=h/w<1.85 and .20<=area/(h*w)<=.85:
            crop=ink[y:y+h,x:x+w]>0
            # Require a unique contiguous band of near-continuous ink across
            # at least 85% of width, not a row-density maximum alone.
            eligible=[]
            for k in range(round(h*.35),round(h*.65)+1):
                xs=np.flatnonzero(crop[k])
                if len(xs)>=.85*w and (xs[-1]-xs[0]+1)>=.9*w:eligible.append(k)
            bands=[]
            for k in eligible:
                if not bands or k!=bands[-1][-1]+1:bands.append([k])
                else:bands[-1].append(k)
            if len(bands)==1:
                lo,hi=bands[0][0],bands[0][-1]+1
                if 1<=hi-lo<=max(2,.12*h) and lo>=.3*h and h-hi>=.3*h and crop[:lo].any() and crop[hi:].any():
                    add(x,y,w,h,"CONNECTED_STACK_EXPLICIT_BAR",[x,y,x+w,y+lo],[x,y+hi,x+w,y+h],[x,y+lo,x+w,y+hi])
        if h>=8 and .25<=w/h<=1.3:
            for j in nearby(x,y,round(h*3)):
                X,Y,W,H,_=comps[j]
                if 0<=Y-y-h<=.25*h and abs(x+w/2-X-W/2)<=max(2,min(w,W)*.25) and .65<=w/W<=1.5 and .65<=h/H<=1.5:
                    x2=min(x,X);w2=max(x+w,X+W)-x2;h2=Y+H-y
                    add(x2,y,w2,h2,"SEPARATE_STACK",[x,y,x+w,y+h],[X,Y,X+W,Y+H])
    # No selecting best by recognizer result. Deduplicate only identical source
    # geometry, preserve alternatives with different constituent boxes.
    unique={tuple(tuple(r[k]) for k in ("top","bottom","adjacent_left","adjacent_right_mark")):r for r in rows}
    rows=sorted(unique.values(),key=lambda r:(r["stack_box"][1],r["stack_box"][0],r["geometry"]))
    return rows[:MAX_PER_ANGLE],"ROW_BUDGET_REACHED" if len(rows)>MAX_PER_ANGLE else None


def _map(box,width,height,angle):
    x,y,X,Y=box;points=[]
    for u,v in ((x,y),(X,y),(X,Y),(x,Y)):
        points.append([width-v,u] if angle==90 else [v,height-u] if angle==-90 else [u,v])
    xs,ys=zip(*points);return [min(xs),min(ys),max(xs),max(ys)],points


def _status(parts):
    top,bottom,left=(parts[k]["literal"] for k in ("top","bottom","adjacent_left"))
    if re.fullmatch("[0-9]{1,2}",top) and re.fullmatch("[0-9]{1,2}",bottom) and re.fullmatch("[0-9]",left) and 0<int(top)<int(bottom):
        return "MIXED_FRACTION_GLYPHS_REVIEW_ONLY"
    return "GLYPH_READING_HELD"


def extract_stacked_fractions(image,recognize_crop):
    from PIL import Image,ImageOps
    result={"schema":"stacked-fraction-review/v1","authority":"OCR_REVIEW_ONLY","coordinate_space":"original_image_pixels_top_left",
            "width":image.width,"height":image.height,"rows":[],"holds":[],"status":"UNVERIFIED"}
    if not 0<image.width*image.height<=MAX_PIXELS:
        return {**result,"status":"UNAVAILABLE","holds":["SOURCE_PIXEL_BUDGET_REACHED"]}
    for angle,transpose in ((0,None),(90,Image.Transpose.ROTATE_90),(-90,Image.Transpose.ROTATE_270)):
        oriented=image.transpose(transpose) if transpose is not None else image
        candidates,hold=discover(oriented)
        if hold:result["holds"].append(f"ANGLE_{angle}:{hold}")
        for c in candidates:
            parts={}
            for key in ("top","bottom","adjacent_left","adjacent_right_mark"):
                box=c[key];crop=oriented.crop(box).convert("RGB")
                raw_hash=hashlib.sha256(crop.tobytes()).hexdigest()
                b,poly=_map(box,image.width,image.height,angle)
                text="";score=0.
                if key!="adjacent_right_mark":
                    padded=ImageOps.expand(crop.resize((crop.width*3,crop.height*3),Image.Resampling.LANCZOS),border=12,fill="white")
                    try:text,score=recognize_crop(padded);text=str(text).strip()[:128];score=float(score)
                    except Exception as exc:result["holds"].append(f"ANGLE_{angle}:RECOGNITION_{type(exc).__name__}")
                    if not math.isfinite(score) or not 0<=score<=1:score=0.
                parts[key]={"literal":text,"confidence_raw":score,"bbox_px":b,"source_polygon_px":poly,"oriented_box_px":box,"source_rgb_sha256":raw_hash}
            b,poly=_map(c["stack_box"],image.width,image.height,angle)
            separator={}
            if "separator" in c:
                q=c["separator"];box,polygon=_map(q,image.width,image.height,angle)
                separator={"source_separator":{"bbox_px":box,"source_polygon_px":polygon,"oriented_box_px":q,"source_rgb_sha256":hashlib.sha256(oriented.crop(q).convert("RGB").tobytes()).hexdigest()}}
            result["rows"].append({"angle_degrees":angle,"geometry":c["geometry"],"stack_box_px":b,"stack_polygon_px":poly,"oriented_stack_box_px":c["stack_box"],
                                   "parts":parts,**separator,"status":_status(parts),"can_govern_truth":False,"units":"UNINTERPRETED_SOURCE_MARK"})
    if not result["rows"]:result["status"]="NO_CANDIDATES"
    return result


def validate_stacked_fractions(r,width,height):
    if (r.get("schema")!="stacked-fraction-review/v1" or r.get("authority")!="OCR_REVIEW_ONLY" or r.get("coordinate_space")!="original_image_pixels_top_left"
            or r.get("width")!=width or r.get("height")!=height or r.get("status") not in ("UNVERIFIED","NO_CANDIDATES","UNAVAILABLE") or not isinstance(r.get("holds"),list)):
        raise ValueError("Stacked fraction provenance invalid")
    rows=r.get("rows")
    if not isinstance(rows,list) or len(rows)>3*MAX_PER_ANGLE or (r["status"]!="UNVERIFIED" and rows):
        raise ValueError("Stacked fraction row budget invalid")
    seen=set();angle_count=defaultdict(int)
    for row in rows:
        a=row["angle_degrees"]
        if a not in (0,90,-90) or row["geometry"] not in ("CONNECTED_STACK","CONNECTED_STACK_EXPLICIT_BAR","SEPARATE_STACK") or row["can_govern_truth"] is not False or row["units"]!="UNINTERPRETED_SOURCE_MARK":
            raise ValueError("Stacked fraction authority invalid")
        angle_count[a]+=1
        if angle_count[a]>MAX_PER_ANGLE:raise ValueError("Stacked fraction angle budget invalid")
        parts=row["parts"]
        if set(parts)!={"top","bottom","adjacent_left","adjacent_right_mark"} or row["status"]!=_status(parts):raise ValueError("Stacked fraction status invalid")
        W,H=(width,height) if a==0 else (height,width)
        def verify(box,b,poly):
            if len(box)!=4 or not all(type(v) is int for v in box) or not 0<=box[0]<box[2]<=W or not 0<=box[1]<box[3]<=H or _map(box,width,height,a)!=(b,poly):raise ValueError("Stacked fraction source mapping invalid")
        verify(row["oriented_stack_box_px"],row["stack_box_px"],row["stack_polygon_px"])
        key=(a,tuple(tuple(parts[k]["oriented_box_px"]) for k in ("top","bottom","adjacent_left","adjacent_right_mark")))
        if key in seen:raise ValueError("Stacked fraction duplicate source candidate")
        seen.add(key)
        top,bottom,left,right=(parts[k]["oriented_box_px"] for k in ("top","bottom","adjacent_left","adjacent_right_mark"))
        combined=[min(top[0],bottom[0]),min(top[1],bottom[1]),max(top[2],bottom[2]),max(top[3],bottom[3])]
        if combined!=row["oriented_stack_box_px"] or top[3]>bottom[1] or left[2]>combined[0] or right[0]<combined[2]:raise ValueError("Stacked fraction contextual geometry invalid")
        if row["geometry"]=="CONNECTED_STACK_EXPLICIT_BAR":
            sep=row.get("source_separator") or {};box=sep.get("oriented_box_px",[])
            verify(box,sep.get("bbox_px"),sep.get("source_polygon_px"))
            if box!=[combined[0],top[3],combined[2],bottom[1]] or not re.fullmatch("[0-9a-f]{64}",sep.get("source_rgb_sha256","")):
                raise ValueError("Stacked fraction separator evidence invalid")
        elif "source_separator" in row:
            raise ValueError("Unexpected stacked fraction separator")
        for k,p in parts.items():
            verify(p["oriented_box_px"],p["bbox_px"],p["source_polygon_px"])
            if (not isinstance(p["literal"],str) or len(p["literal"])>128 or not 0<=p["confidence_raw"]<=1 or not re.fullmatch("[0-9a-f]{64}",p["source_rgb_sha256"]) or (k=="adjacent_right_mark" and (p["literal"] or p["confidence_raw"]!=0))):
                raise ValueError("Stacked fraction component invalid")
