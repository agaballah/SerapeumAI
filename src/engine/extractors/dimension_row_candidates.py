"""Bounded geometric discovery of repeated dimension-line labels, source review only.

A candidate is the recognizer's response to an actual local source crop, not
a measured line length, inferred decimal, drawing scale, or accepted fact.
"""
from __future__ import annotations
import math
import hashlib
import re

MAX_ROWS=12
MAX_CELLS=120
MAX_DETECTION_PIXELS=4_000_000
NUMERIC=re.compile(r"^[+-]?[0-9٠-٩۰-۹]+(?:[.,٫،][0-9٠-٩۰-۹]+)?$")


def _skew_degrees(image):
    """Document-wide bounded horizontal-line skew, independent of labels."""
    import cv2
    import numpy as np
    a=np.asarray(image.convert("L"));mask=(a<180).astype("uint8")*255
    margin_x=max(1,image.width//20);margin_y=max(1,image.height//20)
    mask[:margin_y,:]=0;mask[-margin_y:,:]=0;mask[:,:margin_x]=0;mask[:,-margin_x:]=0
    cv2.setRNGSeed(1729)
    lines=cv2.HoughLinesP(mask,1,np.pi/1800,threshold=70,minLineLength=100,maxLineGap=20)
    if lines is None:return 0.
    values=[]
    for x,y,X,Y in lines.reshape(-1,4):
        if X<x:x,y,X,Y=X,Y,x,y
        dx,dy=int(X)-int(x),int(Y)-int(y)
        if dx<100:continue
        angle=math.degrees(math.atan2(dy,dx))
        if abs(angle)<=3:values.append((angle,math.hypot(dx,dy)))
    if len(values)<5:return 0.
    half=sum(v for _,v in values)/2
    c=0
    for angle,weight in sorted(values):
        c+=weight
        if c>=half:return round(angle,3) if abs(angle)>=0.35 else 0.
    return 0.


def _undo_deskew(box,rotated,deskewed,angle):
    # PIL.rotate uses the image centre and expands. Source corners retain
    # their own coordinates even if the crop lies partly in the new canvas.
    x,y,X,Y=box
    rw,rh=rotated;dw,dh=deskewed
    c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle))
    out=[]
    for u,v in ((x,y),(X,y),(X,Y),(x,Y)):
        u-=dw/2;v-=dh/2
        out.append((c*u-s*v+rw/2,s*u+c*v+rh/2))
    return out


def _map_deskewed_crop(box,original,rotated,deskewed,angle,skew):
    w,h=original
    points=[]
    for u,v in _undo_deskew(box,rotated,deskewed,skew):
        if angle==90:p=(w-v,u)
        elif angle==-90:p=(v,h-u)
        else:p=(u,v)
        if not 0<=p[0]<=w or not 0<=p[1]<=h:return None
        points.append(list(p))
    xs,ys=zip(*points)
    return [min(xs),min(ys),max(xs),max(ys)],points


def _detect_rows(image):
    import cv2
    import numpy as np
    a=np.asarray(image.convert("L"))
    mask=(a<180).astype("uint8")*255
    # Bridge only short gaps in a faint scan line. The recognized crop
    # still comes from original (or explicitly deskewed) pixels; the closed
    # mask is a detector, never a substitute for the source.
    closed=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,cv2.getStructuringElement(cv2.MORPH_RECT,(7,1)))
    h=cv2.morphologyEx(closed,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_RECT,(35,1)))
    _,_,stats,_=cv2.connectedComponentsWithStats(h)
    rows=[]
    for x,y,w,hh,area in stats[1:]:
        if w<80 or hh>5 or y<10 or y+24>=image.height:continue
        y=int(y+hh//2);x=int(x);X=x+int(w)
        source_support=float(np.any(mask[max(0,y-2):y+3,x:X]>0,axis=0).mean())
        if source_support<0.70:continue
        lo=max(0,x-4);hi=min(image.width,X+4)
        ink=(a[y-5:y+6,lo:hi]<175).sum(0);ids=np.flatnonzero(ink>=5);groups=[]
        for i in ids:
            if not groups or i>groups[-1][-1]+1:groups.append([i])
            else:groups[-1].append(i)
        centers=[round(float(np.mean(g)+lo),1) for g in groups if len(g)<=8]
        # A slanted tick can cross several columns as separate strokes.
        # Merge only within a short four-pixel span, not transitive chains.
        clusters=[]
        for center in centers:
            if clusters and center-clusters[-1][0]<=4:clusters[-1].append(center)
            else:clusters.append([center])
        ticks=[round(sum(c)/len(c),1) for c in clusters]
        if not 5<=len(ticks)<=40:continue
        gaps=np.diff(ticks)
        if min(gaps)<4 or max(gaps)>100:continue
        rows.append((x,y,X,ticks,source_support))
    return sorted(rows,key=lambda r:(-len(r[3]),r[1],r[0]))


def extract_dimension_rows(image,recognize_crop):
    """Use fixed source-independent 0/±90 geometry, preserve all pass IDs.

    recognize_crop accepts a disposable RGB image and returns literal text
    and confidence. The caller owns local isolated recognizer invocation.
    """
    from PIL import Image,ImageOps
    result={"schema":"dimension-row-review/v2","authority":"OCR_REVIEW_ONLY",
            "status":"UNVERIFIED_DIMENSION_ROWS","width":image.width,"height":image.height,
            "coordinate_space":"original_image_pixels_top_left","rows":[],"cells":[],"holds":[]}
    for angle,transpose in ((0,None),(90,Image.Transpose.ROTATE_90),(-90,Image.Transpose.ROTATE_270)):
        rot=image.transpose(transpose) if transpose is not None else image
        ratio=min(1.,math.sqrt(MAX_DETECTION_PIXELS/(rot.width*rot.height)))
        dw,dh=max(1,round(rot.width*ratio)),max(1,round(rot.height*ratio))
        det=rot.resize((dw,dh),Image.Resampling.LANCZOS) if (dw,dh)!=rot.size else rot
        skew=_skew_degrees(det)
        oriented=rot.rotate(skew,expand=True,fillcolor="white",resample=Image.Resampling.BICUBIC) if skew else rot
        ratio=min(1.,math.sqrt(MAX_DETECTION_PIXELS/(oriented.width*oriented.height)))
        dw,dh=max(1,round(oriented.width*ratio)),max(1,round(oriented.height*ratio))
        det=oriented.resize((dw,dh),Image.Resampling.LANCZOS) if (dw,dh)!=oriented.size else oriented
        angle_rows=angle_cells=0
        for x,y,X,ticks,source_support in _detect_rows(det):
            if angle_rows>=MAX_ROWS//3 or angle_cells+len(ticks)-1>MAX_CELLS//3:
                result["holds"].append(f"ANGLE_{angle}: ROW_OR_CELL_BUDGET_REACHED");break
            angle_rows+=1;angle_cells+=len(ticks)-1
            rid=len(result["rows"])+1
            result["rows"].append({"row_id":rid,"angle_degrees":angle,"detection_size":[dw,dh],
                                   "detected_line":[x,y,X,y],"detected_tick_x":ticks,"deskew_degrees":skew,"deskewed_size":list(oriented.size),"quarter_rotated_size":list(rot.size),"original_line_column_support":source_support,"max_gap_bridge_detection_pixels":6})
            for index,(l,r) in enumerate(zip(ticks,ticks[1:])):
                cx=(l+r)/2;half=min(14,max(10,(r-l)/2-1))
                box=[max(0,int(cx-half)),y+9,min(dw,int(cx+half+1)),min(dh,y+21)]
                if box[2]<=box[0] or box[3]<=box[1]:continue
                # Crop the original oriented pixels, not the detection resize.
                crop_box=(math.floor(box[0]*oriented.width/dw),math.floor(box[1]*oriented.height/dh),
                          math.ceil(box[2]*oriented.width/dw),math.ceil(box[3]*oriented.height/dh))
                crop=oriented.crop(crop_box)
                crop=crop.resize((max(crop.width,5*(box[2]-box[0])),max(crop.height,5*(box[3]-box[1]))),Image.Resampling.LANCZOS)
                crop=ImageOps.expand(crop,border=8,fill="white")
                mapped=_map_deskewed_crop(crop_box,image.size,rot.size,oriented.size,angle,skew)
                if mapped is None:
                    result["holds"].append(f"ROW_{rid}_CELL_{index+1}: OUTSIDE_SOURCE_PIXELS");continue
                b,poly=mapped
                try:text,score=recognize_crop(crop);text=str(text).strip();score=float(score)
                except Exception as exc:
                    text="";score=0.;result["holds"].append(f"ROW_{rid}_CELL_{index+1}: {type(exc).__name__}")
                if not math.isfinite(score) or not 0<=score<=1:score=0.
                status="NUMERIC_SOURCE_CANDIDATE_REVIEW_ONLY" if NUMERIC.fullmatch(text) else "NONNUMERIC_OR_MISSING_REVIEW_ONLY"
                result["cells"].append({"row_id":rid,"cell_index":index+1,"angle_degrees":angle,"text":text[:256],
                                        "confidence_raw":score,"bbox_px":b,"source_polygon_px":poly,"oriented_crop_box_px":list(crop_box),"crop_rgb_sha256":hashlib.sha256(crop.convert("RGB").tobytes()).hexdigest(),
                                        "status":status,"can_govern_truth":False})
    # Keep low-support rows as explicit review holds, not usable labels.
    for row in result["rows"]:
        cells=[c for c in result["cells"] if c["row_id"]==row["row_id"]]
        row["numeric_candidate_count"]=sum(c["status"]=="NUMERIC_SOURCE_CANDIDATE_REVIEW_ONLY" for c in cells)
        row["expected_cell_count_from_ticks"]=len(row["detected_tick_x"])-1
        row["status"]="NUMERIC_ROW_CANDIDATES_REVIEW_ONLY" if row["numeric_candidate_count"]>=0.8*row["expected_cell_count_from_ticks"] else "ROW_CONTENT_UNQUALIFIED"
    if not result["rows"]:result["status"]="NO_DIMENSION_ROWS"
    return result


def validate_dimension_rows(result,width,height):
    if (result.get("schema") not in ("dimension-row-review/v1","dimension-row-review/v2") or result.get("authority")!="OCR_REVIEW_ONLY"
            or result.get("coordinate_space")!="original_image_pixels_top_left" or result.get("width")!=width
            or result.get("height")!=height or result.get("status") not in ("UNVERIFIED_DIMENSION_ROWS","NO_DIMENSION_ROWS")):
        raise ValueError("Dimension row provenance invalid")
    rows,cells=result.get("rows"),result.get("cells")
    if not isinstance(rows,list) or not isinstance(cells,list) or len(rows)>MAX_ROWS or len(cells)>MAX_CELLS:
        raise ValueError("Dimension row budget invalid")
    ids={r["row_id"]:r for r in rows}
    if len(ids)!=len(rows):raise ValueError("Duplicate dimension row identity")
    for row in rows:
        if row["angle_degrees"] not in (0,90,-90) or not -3<=row["deskew_degrees"]<=3 or not 5<=len(row["detected_tick_x"])<=40:
            raise ValueError("Dimension row geometry invalid")
        if result["schema"]=="dimension-row-review/v2" and (not 0.70<=row["original_line_column_support"]<=1.0 or row["max_gap_bridge_detection_pixels"]!=6):
            raise ValueError("Dimension row original source support invalid")
        if row["quarter_rotated_size"]!=([width,height] if row["angle_degrees"]==0 else [height,width]):
            raise ValueError("Dimension row orientation invalid")
        if (any(type(v) not in (int,float) or not math.isfinite(v) for v in row["detected_tick_x"]) or
                any(b<=a for a,b in zip(row["detected_tick_x"],row["detected_tick_x"][1:]))):
            raise ValueError("Dimension row tick identity invalid")
        related=[c for c in cells if c["row_id"]==row["row_id"]]
        n=sum(c["status"]=="NUMERIC_SOURCE_CANDIDATE_REVIEW_ONLY" for c in related)
        expected=len(row["detected_tick_x"])-1
        if row["numeric_candidate_count"]!=n or row["expected_cell_count_from_ticks"]!=expected or row["status"]!=("NUMERIC_ROW_CANDIDATES_REVIEW_ONLY" if n>=0.8*expected else "ROW_CONTENT_UNQUALIFIED"):
            raise ValueError("Dimension row result status mismatch")
    seen=set()
    for c in cells:
        key=(c["row_id"],c["cell_index"]);box=c["bbox_px"];poly=c["source_polygon_px"]
        if key in seen or key[0] not in ids or not 1<=key[1]<len(ids[key[0]]["detected_tick_x"]) or c["angle_degrees"]!=ids[key[0]]["angle_degrees"]:
            raise ValueError("Dimension cell identity invalid")
        seen.add(key)
        if (c.get("can_govern_truth") is not False or len(box)!=4 or len(poly)!=4
                or any(len(p)!=2 for p in poly) or not all(type(v) in (int,float) and math.isfinite(v) for v in box+[v for p in poly for v in p])
                or not 0<=box[0]<box[2]<=width or not 0<=box[1]<box[3]<=height):
            raise ValueError("Dimension row geometry or authority invalid")
        xs,ys=zip(*poly)
        if box!=[min(xs),min(ys),max(xs),max(ys)]:raise ValueError("Dimension row bounding box mismatch")
        row=ids[key[0]]
        crop=c["oriented_crop_box_px"];dw,dh=row["deskewed_size"]
        if len(crop)!=4 or not all(type(v) is int for v in crop) or not 0<=crop[0]<crop[2]<=dw or not 0<=crop[1]<crop[3]<=dh:
            raise ValueError("Dimension row crop source invalid")
        mapped=_map_deskewed_crop(crop,(width,height),row["quarter_rotated_size"],row["deskewed_size"],row["angle_degrees"],row["deskew_degrees"])
        if mapped is None or mapped!=(box,poly) or not re.fullmatch("[0-9a-f]{64}",c["crop_rgb_sha256"]):
            raise ValueError("Dimension row source polygon mismatch")
        if not isinstance(c["text"],str) or len(c["text"])>256 or not 0<=c["confidence_raw"]<=1:
            raise ValueError("Dimension row result invalid")
        if c["status"]!=("NUMERIC_SOURCE_CANDIDATE_REVIEW_ONLY" if NUMERIC.fullmatch(c["text"]) else "NONNUMERIC_OR_MISSING_REVIEW_ONLY"):
            raise ValueError("Invalid dimension cell disposition")
