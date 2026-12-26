"""Bounded source-cell review using the existing independent OCR recognizer.

This developer qualification lane supplies literal candidates with their
original analysis-pixel receipts. It cannot certify a cell, infer units, fix
numbers, or interpret an engineering table.
"""
from __future__ import annotations
import hashlib
import math

MAX_CELLS=256
MAX_PIXELS=12_000_000
SCHEMA="independent-ruled-cell-ocr/v1"


def _box(v,w,h):
    return isinstance(v,list) and len(v)==4 and all(type(q) is int for q in v) and 0<=v[0]<v[2]<=w and 0<=v[1]<v[3]<=h


def validate_request(rows,w,h):
    if not isinstance(rows,list) or not 1<=len(rows)<=MAX_CELLS or not 0<w*h<=MAX_PIXELS:
        raise ValueError("Independent table OCR request budget.")
    seen=set()
    for r in rows:
        if (not isinstance(r,dict) or set(r)!={"row","column","bbox","source_crop_sha256"}
                or type(r["row"]) is not int or type(r["column"]) is not int
                or not 0<=r["row"]<128 or not 0<=r["column"]<128 or not _box(r["bbox"],w,h)
                or not isinstance(r["source_crop_sha256"],str) or len(r["source_crop_sha256"])!=64):
            raise ValueError("Independent table OCR source cell invalid.")
        key=(r["row"],r["column"])
        if key in seen:raise ValueError("Duplicate source table cell.")
        seen.add(key)


def _line_boxes(gray):
    """Existing occupied-row recognition view plus conservative baseline split.

    Only actual dense components can support multiple distinct lines. The
    source crop remains unchanged. Do not split through a substantial glyph.
    """
    import cv2,numpy as np
    h,w=gray.shape
    ink=(gray<170).astype("uint8")
    n,labels,stats,cent=cv2.connectedComponentsWithStats(ink,8)
    if n>10000:raise ValueError("Independent source component budget.")
    items=[(int(x),int(y),int(ww),int(hh),int(area),float(cy))
           for (x,y,ww,hh,area),(_,cy) in zip(stats[1:],cent[1:])
           if area>=6 and hh>=4 and ww<w*.5 and hh<h*.8]
    heights=[hh for _,_,_,hh,_,_ in items if hh>=8]
    if len(heights)>=4:
        typ=float(np.median(heights))
        glyphs=sorted([q for q in items if q[3]>=.65*typ],key=lambda q:q[-1])
        groups=[]
        for q in glyphs:
            if groups and q[-1]-groups[-1][-1][-1]<=.55*typ:groups[-1].append(q)
            else:groups.append([q])
        if 1<len(groups)<=8 and all(len(g)>=2 for g in groups):
            cuts=[]
            for a,b in zip(groups,groups[1:]):
                bottom=max(y+hh for _,y,_,hh,_,_ in a);top=min(y for _,y,_,_,_,_ in b)
                if top<bottom:break
                valley=ink[max(0,bottom-1):min(h,top+1)].sum(axis=1)
                if not len(valley):break
                cut=bottom-1+int(np.argmin(valley))
                if cut<=0 or cut>=h or (cuts and cut<=cuts[-1]) or any(y<cut<y+hh for _,y,_,hh,_,_ in items):break
                cuts.append(cut)
            if len(cuts)==len(groups)-1:
                return [[0,y,w,Y] for y,Y in zip([0]+cuts,cuts+[h])],"SOURCE_COMPONENT_LINE_CANDIDATES"
    occupied=np.flatnonzero(ink.sum(axis=1)>=max(2,round(w*.002)))
    groups=np.split(occupied,np.flatnonzero(np.diff(occupied)>3)+1)
    groups=[g for g in groups if len(g)>=3 and g[-1]-g[0]+1>=max(3,.02*h)]
    if len(groups)==1:
        g=groups[0];return [[0,max(0,int(g[0])-2),w,min(h,int(g[-1])+3)]],"OCCUPIED_ROW_REVIEW"
    # Whole cell is the conservative fallback on uncertain or fragmented
    # line geometry. This cannot remove a potential line from source evidence.
    return [[0,0,w,h]],"WHOLE_CELL_REVIEW"


def review_cells(gray,rows,recognize):
    """One claimant worker, fixed source cell geometry, review-only output."""
    import numpy as np
    if gray.ndim!=2 or gray.dtype!=np.uint8:raise ValueError("Exact grayscale analysis source required.")
    h,w=gray.shape;validate_request(rows,w,h)
    result=[]
    for r in rows:
        x,y,X,Y=r["bbox"];crop=gray[y:Y,x:X]
        if hashlib.sha256(crop.tobytes()).hexdigest()!=r["source_crop_sha256"]:
            raise ValueError("Independent source cell hash differs.")
        # Preserve complete cell pixels; inset recognition view is explicitly
        # recorded rather than misreported as original source geometry.
        if min(crop.shape)>5:
            inset=crop[1:-1,1:-1];offset=[x+1,y+1]
        else:inset=crop;offset=[x,y]
        whole=recognize(inset)
        boxes,method=_line_boxes(inset)
        lines=[]
        for l,t,R,B in boxes:
            v=inset[t:B,l:R]
            text,score=recognize(v)
            lines.append({"bbox":[offset[0]+l,offset[1]+t,offset[0]+R,offset[1]+B],
                          "analysis_pixels_sha256":hashlib.sha256(v.tobytes()).hexdigest(),
                          "literal":text,"confidence_raw":score})
        result.append({**r,"recognition_view_bbox":[offset[0],offset[1],offset[0]+inset.shape[1],offset[1]+inset.shape[0]],
                       "recognition_view_sha256":hashlib.sha256(inset.tobytes()).hexdigest(),
                       "whole_cell":{"literal":whole[0],"confidence_raw":whole[1]},
                       "line_method":method,"lines":lines,"joined_literal":" ".join(q["literal"] for q in lines).strip(),
                       "authority":"OCR_REVIEW_ONLY","can_govern_truth":False})
    return {"schema":SCHEMA,"source_analysis_pixels_sha256":hashlib.sha256(gray.tobytes()).hexdigest(),
            "width":w,"height":h,"rows":result,"authority":"OCR_REVIEW_ONLY","can_govern_truth":False}


def validate_receipt(review,expected,gray):
    """Parent binding: exact source pixels, exact cell and line locations."""
    import numpy as np,re
    h,w=gray.shape;validate_request(expected,w,h)
    dig=lambda v:isinstance(v,str) and bool(re.fullmatch(r"[0-9a-f]{64}",v))
    def text_score(v):
        if not isinstance(v,dict) or not isinstance(v.get("literal"),str) or len(v["literal"])>8192:return False
        z=v.get("confidence_raw")
        return z is None or (type(z) in (int,float) and math.isfinite(z) and 0<=z<=1)
    if (not isinstance(review,dict) or review.get("schema")!=SCHEMA or review.get("authority")!="OCR_REVIEW_ONLY"
            or review.get("can_govern_truth") is not False or review.get("width")!=w or review.get("height")!=h
            or review.get("source_analysis_pixels_sha256")!=hashlib.sha256(gray.tobytes()).hexdigest()
            or not isinstance(review.get("rows"),list) or len(review["rows"])!=len(expected)):
        raise ValueError("Independent ruled cell receipt mismatch.")
    for r,e in zip(review["rows"],expected):
        if not isinstance(r,dict) or any(r.get(k)!=v for k,v in e.items()) or r.get("authority")!="OCR_REVIEW_ONLY" or r.get("can_govern_truth") is not False:
            raise ValueError("Independent cell identity or authority mismatch.")
        x,y,X,Y=e["bbox"];l,t,R,B=r.get("recognition_view_bbox",[None]*4)
        if not _box([l,t,R,B],w,h) or not x<=l<R<=X or not y<=t<B<=Y or r.get("recognition_view_sha256")!=hashlib.sha256(gray[t:B,l:R].tobytes()).hexdigest() or not text_score(r.get("whole_cell")):
            raise ValueError("Independent recognition view mismatch.")
        lines=r.get("lines")
        if (not isinstance(lines,list) or not 1<=len(lines)<=8 or r.get("line_method") not in ("SOURCE_COMPONENT_LINE_CANDIDATES","OCCUPIED_ROW_REVIEW","WHOLE_CELL_REVIEW")):
            raise ValueError("Independent line candidate bounds.")
        last=t
        for q in lines:
            b=q.get("bbox");a,c,A,C=b if isinstance(b,list) and len(b)==4 else [None]*4
            if (not _box(b,w,h) or not l<=a<A<=R or not last<=c<C<=B or not text_score(q)
                    or not dig(q.get("analysis_pixels_sha256")) or q["analysis_pixels_sha256"]!=hashlib.sha256(gray[c:C,a:A].tobytes()).hexdigest()):
                raise ValueError("Independent line source receipt mismatch.")
            last=C
        if r.get("joined_literal")!=" ".join(q["literal"] for q in lines).strip():
            raise ValueError("Independent joined candidate mismatch.")
