"""Source-pixel line localization for sparse engineering drawings.

The configured languages are always preserved. Local contrast and source
connected components find candidate regions; native-resolution pixels are
used where orientation permits. Tesseract receives one line crop per page
in a bounded batch. Selected review words are a separate, deterministic
lane; originals, normal OCR, and competing observations are never replaced.
"""
import hashlib
import math
import re
import tempfile
import time
import unicodedata
from pathlib import Path
import numpy as np
from PIL import Image,ImageOps
from src.engine.extractors import local_ocr

MAX_DETECTION_PIXELS=7_000_000
MAX_ROTATION_PIXELS=16_000_000
MAX_CROPS=400
MAX_BATCH_PIXELS=12_000_000
MAX_SOURCE_PIXELS=24_000_000

def _digest(image):
    return hashlib.sha256(image.tobytes()).hexdigest()

def _normalize(text):
    # Directional formatting characters are not visible glyphs. Exact OCR
    # text is still retained; this normalization only compares duplicates.
    return " ".join("".join(c for c in unicodedata.normalize("NFKC",text) if c not in "\u200e\u200f\u061c").split())

def _batch(crops,lang,timeout,psm=7):
    """Variable-sized crops, single hidden local Tesseract invocation."""
    if not crops or sum((c.width+24)*(c.height+24) for c in crops)>MAX_BATCH_PIXELS:
        raise ValueError("Localized OCR batch pixel budget exceeded")
    out=[[] for _ in crops]
    with tempfile.TemporaryDirectory(prefix="serapeum-localized-ocr-") as tmp:
        d=Path(tmp);paths=[]
        for i,c in enumerate(crops):
            p=d/f"{i:03d}.png"
            ImageOps.expand(c,border=12,fill="white").save(p)
            paths.append(str(p))
        listing=d/"sources.txt";listing.write_text("\n".join(paths)+"\n",encoding="utf-8")
        res=d/"recognized"
        local_ocr._ocr_run([str(listing),str(res),"-l",lang,"--psm",str(psm),"-c","tessedit_create_tsv=1"],d,timeout=timeout,single_thread=True)
        tsv=local_ocr._read_ocr_output(res.with_suffix(".tsv"),64*1024*1024)
        try:
            words=local_ocr._parse_regions(tsv,max(c.width for c in crops)+24,max(c.height for c in crops)+24,include_page=True)
        except ValueError as exc:
            if str(exc)!="No OCR word regions":raise
            words=[]
        for word in words:
            i=word.pop("page_num")-1
            if not 0<=i<len(crops):raise ValueError("Localized OCR crop page index invalid")
            x,y,X,Y=word["bbox_px"];ref=crops[i]
            if 10<=x<X<=ref.width+14 and 10<=y<Y<=ref.height+14:
                box=[max(0,x-12),max(0,y-12),min(ref.width,X-12),min(ref.height,Y-12)]
                if box[0]<box[2] and box[1]<box[3]:
                    out[i].append({**word,"crop_bbox_px":box})
        return out,hashlib.sha256(tsv.encode("utf-8")).hexdigest()

def _detect(rgb,angle):
    w,h=rgb.size
    factor=min(2.0 if max(w,h)<1300 else 1.,math.sqrt(MAX_DETECTION_PIXELS/(w*h)))
    sw,sh=max(1,round(w*factor)),max(1,round(h*factor))
    image=rgb.resize((sw,sh),Image.Resampling.LANCZOS) if (sw,sh)!=(w,h) else rgb
    rotated=image.rotate(angle,expand=True,fillcolor="white",resample=Image.Resampling.BICUBIC) if angle else image
    if rotated.width*rotated.height>MAX_ROTATION_PIXELS:raise ValueError("Localized rotated image budget")
    gray=np.asarray(rotated.convert("L"));H,W=gray.shape
    # Local block maxima allow dark lettering on colored technical charts;
    # the mask only localizes the source, not substituting glyph pixels.
    block=24;pad=np.pad(gray,((0,(-H)%block),(0,(-W)%block)),mode="edge")
    maxima=pad.reshape(pad.shape[0]//block,block,pad.shape[1]//block,block).max(axis=(1,3))
    bg=np.asarray(Image.fromarray(maxima).resize((pad.shape[1],pad.shape[0]),Image.Resampling.BILINEAR))[:H,:W]
    mask=(gray.astype("int16")+np.maximum(18,bg*.13)<bg)
    regions=[];holds=[];tile_size=1000;overlap=90
    for y0 in range(0,H,tile_size):
        for x0 in range(0,W,tile_size):
            l,t=max(0,x0-overlap),max(0,y0-overlap);r,b=min(W,x0+tile_size+overlap),min(H,y0+tile_size+overlap)
            tile=mask[t:b,l:r];group=np.zeros(tile.shape,dtype=bool);members=[]
            try:
                for runs in local_ocr._component_runs(tile):
                    x,y,X,Y=local_ocr._run_bounds(runs);cw,ch=X-x,Y-y
                    if not 3<=ch<=90 or not 1<=cw<=max(14,12*ch) or cw*ch>15000 or (ch<=3 and cw>12):continue
                    if ch>14*cw or (max(cw,ch)>70 and min(cw,ch)<4):continue
                    members.append((x,y,X,Y))
                    gx=max(2,round(ch*.80));gy=max(1,round(ch*.06))
                    group[max(0,y-gy):min(tile.shape[0],Y+gy),max(0,x-gx):min(tile.shape[1],X+gx)]=True
                for runs in local_ocr._component_runs(group):
                    x,y,X,Y=local_ocr._run_bounds(runs)
                    if not 4<=Y-y<=120 or not 5<=X-x<=1300 or X-x<.7*(Y-y):continue
                    cx=l+(x+X)/2;cy=t+(y+Y)/2
                    if not (x0<=cx<min(W,x0+tile_size) and y0<=cy<min(H,y0+tile_size)):continue
                    inside=[q for q in members if x<=(q[0]+q[2])/2<=X and y<=(q[1]+q[3])/2<=Y]
                    if not inside:continue
                    box=[min(q[0] for q in inside)+l,min(q[1] for q in inside)+t,max(q[2] for q in inside)+l,max(q[3] for q in inside)+t]
                    margin=max(3,round((box[3]-box[1])*.3))
                    box=[max(0,box[0]-margin),max(0,box[1]-margin),min(W,box[2]+margin),min(H,box[3]+margin)]
                    regions.append({"box":box,"component_count":len(inside),"tile":[l,t,r,b]})
            except ValueError as exc:holds.append({"tile":[l,t,r,b],"reason":str(exc)[:120]})
    return rotated,(sw,sh),regions,holds

def _overlap(a,b):
    inter=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
    denom=min((a[2]-a[0])*(a[3]-a[1]),(b[2]-b[0])*(b[3]-b[1]))
    return inter/denom if denom>0 else 0

def _rotated_full_word_over_fragment(word,line,overlapping):
    """A narrow horizontal OCR fragment is not independent text if the same
    source pixels contain a substantially longer orthogonal word observation.
    This is a review-only ordering rule, never an engineering interpretation.
    Require high confidence and source pixel containment, not expected values.
    """
    if line["angle"] not in (-90,90) or line["line_confidence"]<90 or word["confidence_raw"]<90:
        return False
    text=word["text"].strip()
    if sum(c.isalnum() for c in text)<2:return False
    a=word["bbox_px"];w,h=a[2]-a[0],a[3]-a[1]
    if w<=0 or h<1.4*w:return False
    for q in overlapping:
        if q["angle"]!=0 or sum(c.isalnum() for c in q["text"])!=1:return False
        b=q["bbox_px"];bw,bh=b[2]-b[0],b[3]-b[1]
        if bw<=0 or bh<=0:return False
        inter=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
        small_fragment=bh<=bw*1.6 and w*h>=1.6*bw*bh and h>=1.5*bh and inter>=.85*bw*bh
        # The opposite segmentation error is an entire tall vertical label
        # misread as one horizontal glyph. The full orthogonal word must
        # lie within that observed elongated envelope, with stronger OCR.
        wrong_orientation=bh>=1.8*bw and inter>=.85*w*h and word["confidence_raw"]>=q["confidence_raw"]+8
        if not (small_fragment or wrong_orientation):return False
    return bool(overlapping)


def _select(lines):
    """One review decision per localized word, preserving competing passes.

    Horizontal source line observations take precedence over incompatible
    rotated fragments in the same region. A rotated line is considered only
    when its precision/coverage is not claimed and it does not displace an
    already selected horizontal word. Same-orientation contradictory overlaps
    are held; no string is selected using an expected answer or vocabulary.
    """
    chosen=[];holds=[];blocked=[]
    for line in sorted(lines,key=lambda a:(a["angle"]!=0,-a["line_confidence"],a["region_id"])):
        angle=line["angle"];confidence=line["line_confidence"]
        # These are candidate routing thresholds, NOT calibrated probabilities.
        if confidence<(70 if angle==0 else 80):
            holds.append({"region_id":line["region_id"],"reason":"LOW_LINE_OCR_CONFIDENCE"});continue
        if angle!=0 and sum(c.isalnum() for c in line["text"])<2 and not re.fullmatch(r"\d+['\"′″]",line["text"].strip()):
            holds.append({"region_id":line["region_id"],"reason":"ISOLATED_ROTATED_FRAGMENT"});continue
        for word in line["words"]:
            text=word["text"]
            if not text.strip():continue
            if not any(c.isalnum() for c in text) and not (text in ("'",'"',"′","″","-","±","°","/") and any(c.isalnum() for c in line["text"])):continue
            # A high OCR confidence on faint photographic texture is not
            # evidence of printed text. Require measurable source contrast
            # and a nondegenerate source pixel region.
            if word.get("source_contrast_p95_p05",0)<40 or word.get("source_pixel_area",0)<9:
                holds.append({"region_id":line["region_id"],"reason":"SOURCE_INK_CONTRAST_OR_PIXEL_HOLD","bbox_px":word["bbox_px"],"text":text});continue
            if any(_overlap(word["bbox_px"],q)>=.60 for q in blocked):
                holds.append({"region_id":line["region_id"],"reason":"CONFLICT_REGION_HELD","bbox_px":word["bbox_px"]});continue
            overlapping=[q for q in chosen if _overlap(word["bbox_px"],q["bbox_px"])>=.60]
            if overlapping:
                # A true duplicate can add an exact source receipt without
                # emitting a second word. Conflicting same-angle strings are held.
                equal=[q for q in overlapping if _normalize(text)==_normalize(q["text"])]
                if len(equal)==len(overlapping):
                    for q in equal:q["additional_region_ids"].append(line["region_id"])
                elif _rotated_full_word_over_fragment(word,line,overlapping):
                    for q in overlapping:chosen.remove(q)
                    holds.append({"region_id":line["region_id"],"reason":"SOURCE_ORIENTATION_FRAGMENT_SUPERSEDED_REVIEW_ONLY",
                        "bbox_px":word["bbox_px"],"text":text,"competing_texts":[q["text"] for q in overlapping],
                        "competing_region_ids":[q["region_id"] for q in overlapping]})
                    chosen.append({**word,"region_id":line["region_id"],"angle":angle,"additional_region_ids":[],"authority":"OCR_REVIEW_ONLY"})
                elif angle!=0 and any(q["angle"]==0 for q in overlapping):
                    holds.append({"region_id":line["region_id"],"reason":"OVERLAPPING_ROTATED_ALTERNATIVE","bbox_px":word["bbox_px"],"text":text})
                else:
                    blocked.append(word["bbox_px"])
                    for q in overlapping:
                        blocked.append(q["bbox_px"]);chosen.remove(q)
                    holds.append({"region_id":line["region_id"],"reason":"CONFLICTING_LOCALIZED_OBSERVATIONS","bbox_px":word["bbox_px"],"text":text,"competing_texts":[q["text"] for q in overlapping]})
                continue
            chosen.append({**word,"region_id":line["region_id"],"angle":angle,"additional_region_ids":[],"authority":"OCR_REVIEW_ONLY"})
    return chosen,holds

def needs_review(rgb,regions):
    if rgb.width*rgb.height<80000:return False
    words=(regions or {}).get("words") or []
    if not words:return True
    confidence=[w.get("confidence_raw") for w in words if isinstance(w.get("confidence_raw"),(int,float))]
    return len(words)/(rgb.width*rgb.height/1_000_000)<120 or not confidence or sum(confidence)/len(confidence)<88

def review(rgb,lang,budget_seconds=35):
    base={"schema":"localized-line-ocr/v1","strategy":"SOURCE_LOCALIZED_LINES","authority":"OCR_REVIEW_ONLY",
          "coordinate_space":"original_image_pixels_top_left","baseline_unchanged":True,"width":rgb.width,"height":rgb.height,
          "rgb_pixel_sha256":None,"languages":lang,"passes":[],"words":[],"lines":[],"holds":[]}
    if rgb.mode!="RGB" or rgb.width*rgb.height>MAX_SOURCE_PIXELS:return {**base,"status":"HOLD","reason":"LOCALIZED_SOURCE_PIXEL_BUDGET"}
    base["rgb_pixel_sha256"]=_digest(rgb)
    try:local_ocr.require_languages(lang)
    except Exception as exc:return {**base,"status":"HOLD","reason":str(exc)[:160]}
    start=time.monotonic();w,h=rgb.size
    for angle in (0,-90,90,20,-20):
        pr={"angle":angle,"status":"NOT_RUN","detected_regions":0,"processed_regions":0,"batch_sha256":[]};base["passes"].append(pr)
        if time.monotonic()-start>=budget_seconds-1:pr["reason"]="DOCUMENT_OCR_TIME_BUDGET";continue
        try:
            image,scaled,regions,tile_holds=_detect(rgb,angle);pr["detected_regions"]=len(regions);pr["tile_holds"]=tile_holds
            if len(regions)>MAX_CROPS:
                pr["region_budget_held"]=len(regions)-MAX_CROPS
                regions=sorted(regions,key=lambda r:r["component_count"],reverse=True)[:MAX_CROPS]
            crops=[];meta=[]
            for region in regions:
                a=region["box"];sw,sh=scaled
                if angle==0:
                    b=[max(0,math.floor(a[0]*w/sw)),max(0,math.floor(a[1]*h/sh)),min(w,math.ceil(a[2]*w/sw)),min(h,math.ceil(a[3]*h/sh))]
                    raw=rgb.crop(b)
                else:raw=image.crop(a);b=None
                if not raw.width or not raw.height:continue
                factor=min(4,max(1,45/raw.height))
                c=raw.resize((round(raw.width*factor),round(raw.height*factor)),Image.Resampling.BICUBIC) if factor>1.01 else raw
                if c.width>1600:continue
                crops.append(c);meta.append((a,b,region,_digest(raw),_digest(c)))
            for i in range(0,len(crops),32):
                remaining=budget_seconds-(time.monotonic()-start)
                if remaining<1:pr["reason"]="DOCUMENT_OCR_TIME_BUDGET";break
                batch=crops[i:i+32];outs,receipt=_batch(batch,lang,min(20,remaining));pr["batch_sha256"].append(receipt);pr["processed_regions"]+=len(batch)
                # Raw-line PSM13 can recover cursive/diacritics missed by
                # PSM7 segmentation. Rerun only empty/weak original crops;
                # choose one complete pass per crop, never a token union.
                originals=[list(v) for v in outs]
                selected_crops=list(batch);pass_info=[{"psm":7,"tsv_sha256":receipt} for _ in batch]
                eligible=[j for j,v in enumerate(outs) if not v or sum(x["confidence_raw"] for x in v)/len(v)<70]
                remaining=budget_seconds-(time.monotonic()-start)
                if eligible and remaining>=1.5:
                    variants=[]
                    for j in eligible:
                        v=ImageOps.autocontrast(batch[j].convert("L")).convert("RGB")
                        factor=min(3.,max(1.,64/v.height))
                        if factor>1.01:v=v.resize((round(v.width*factor),round(v.height*factor)),Image.Resampling.BICUBIC)
                        variants.append(v)
                    try:
                        extra,extra_receipt=_batch(variants,lang,min(15,remaining),psm=13);pr["batch_sha256"].append(extra_receipt)
                        for j,v,alternative in zip(eligible,variants,extra):
                            primary_conf=sum(x["confidence_raw"] for x in outs[j])/len(outs[j]) if outs[j] else 0.
                            alt_conf=sum(x["confidence_raw"] for x in alternative)/len(alternative) if alternative else 0.
                            pass_info[j]["raw_line_alternative"]={"psm":13,"words":alternative,"tsv_sha256":extra_receipt,
                                                                       "crop_rgb_sha256":_digest(v),"crop_size":list(v.size)}
                            if alternative and alt_conf>=max(70.,primary_conf+12):
                                selected_crops[j]=v;outs[j]=alternative
                                pass_info[j].update(psm=13,tsv_sha256=extra_receipt,unchanged_psm7_words=originals[j])
                    except (ValueError,RuntimeError,OSError) as exc:
                        pr.setdefault("fallback_holds",[]).append(str(exc)[:120])
                for (a,b,region,rawhash,crophash),c,words,info in zip(meta[i:i+32],selected_crops,outs,pass_info):
                    mapped=[]
                    for word in words:
                        q=word["crop_bbox_px"]
                        if b:
                            box=[b[j%2]+v*((b[2]-b[0])/c.width if j%2==0 else (b[3]-b[1])/c.height) for j,v in enumerate(q)]
                            polygon=[[box[0],box[1]],[box[2],box[1]],[box[2],box[3]],[box[0],box[3]]]
                        else:
                            q=[a[j%2]+v*((a[2]-a[0])/c.width if j%2==0 else (a[3]-a[1])/c.height) for j,v in enumerate(q)]
                            result=local_ocr._map_candidate_box(q,(w,h),scaled,image.size,angle)
                            if result is None:continue
                            box,polygon=result
                        bb=[max(0,math.floor(box[0])),max(0,math.floor(box[1])),min(w,math.ceil(box[2])),min(h,math.ceil(box[3]))]
                        samples=np.asarray(rgb.crop(bb).convert("L"))
                        contrast=float(np.percentile(samples,95)-np.percentile(samples,5)) if samples.size else 0.
                        mapped.append({"text":word["text"],"confidence_raw":word["confidence_raw"],"bbox_px":[round(v,3) for v in box],
                                       "source_polygon_px":[[round(v,3) for v in p] for p in polygon],
                                       "source_contrast_p95_p05":round(contrast,3),"source_pixel_area":int(samples.size)})
                    if not mapped:continue
                    loc=f"{angle}:{len(base['lines'])}"
                    base["lines"].append({"region_id":loc,"angle":angle,"text":" ".join(x["text"] for x in mapped),"words":mapped,
                        "line_confidence":sum(q["confidence_raw"] for q in mapped)/len(mapped),
                        "source_crop_px":b,"detection_crop_px":a,"detection_canvas":list(image.size),"scaled_source":list(scaled),
                        "component_count":region["component_count"],"crop_rgb_sha256":rawhash,"ocr_crop_rgb_sha256":_digest(c),
                        "ocr_crop_size":list(c.size),"batch_tsv_sha256":info["tsv_sha256"],"recognition_pass":info})
            pr["status"]="UNVERIFIED" if pr["processed_regions"] else "NO_REGIONS"
        except Exception as exc:pr.update(status="HOLD",reason=str(exc)[:160])
    base["words"],base["holds"]=_select(base["lines"])
    base["status"]="OCR_CANDIDATES_UNVERIFIED" if base["words"] else "NO_SELECTED_REVIEW_WORDS"
    return base
