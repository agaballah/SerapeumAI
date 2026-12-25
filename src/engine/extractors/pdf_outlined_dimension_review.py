"""Geometry-led OCR of outlined drawing labels, separate from native text.

Recognize only source pixels within filled path envelopes next to a qualified
notched-arrow shaft. The original vector occurrences remain authoritative;
recognized text and association are review candidates, never native char offsets
or quantity authority. Bounded page, crop count, pixels and time.
"""
import hashlib
import math
import json
import re
import tempfile
from pathlib import Path
from PIL import Image
from src.engine.extractors import local_ocr

MAX_CROPS=160
MAX_RENDER_PIXELS=24_000_000
MAX_BATCH_PIXELS=18_000_000

def _display_point(p,frame):
    x,y=p;w,h=frame["box"][2]-frame["box"][0],frame["box"][3]-frame["box"][1]
    rot=frame["rotation"]
    if rot==0:return [x,y]
    if rot==90:return [h-y,x]
    if rot==180:return [w-x,h-y]
    if rot==270:return [y,w-x]
    raise ValueError("Unsupported page rotation")

# A strict imperial printed dimension, without interpreting it as a quantity.
_IMPERIAL=re.compile(r"^\d+(?:\s+\d+/\d+|/\d+)?\s*\"$|^\d+'\s*-\s*\d+(?:\s+\d+/\d+)?\s*\"$")

def _rectangular_glyph(points,kinds):
    if len(points)==5 and math.dist(points[0],points[-1])<=.03:points=points[:-1];kinds=kinds[:-1]
    if len(points)!=4 or kinds!=[2,0,0,0]:return False
    # Only four known corners; no curve, line inference, or filled arbitrary shape.
    x,y=min(v[0] for v in points),min(v[1] for v in points)
    X,Y=max(v[0] for v in points),max(v[1] for v in points)
    if min(X-x,Y-y)<=.05:return False
    corners=[(x,y),(x,Y),(X,y),(X,Y)]
    return all(sum(math.dist(v,c)<=.03 for v in points)==1 for c in corners)

def _glyph_box(box,bounds,scale,angle):
    a=[box[0]*scale-bounds[0],box[1]*scale-bounds[1],box[2]*scale-bounds[0],box[3]*scale-bounds[1]]
    if angle==-90:
        h=bounds[3]-bounds[1];a=[h-a[3],a[0],h-a[1],a[2]]
    return [round(2*v,3) for v in a]

def _source_mark_candidate(meta):
    """Keep OCR unchanged; allow a source-rectangle-backed dash review only.

    A centered short painted rectangle between explicit foot and inch tokens
    is evidence of a printed mark; OCR underscore/dot alone is insufficient.
    """
    words=meta["words"]
    text=meta["raw_text"]
    normalized=text.replace("”",'"').replace("“",'"')
    if normalized!=text and _IMPERIAL.fullmatch(normalized):return {"literal":normalized,"basis":"OCR_QUOTE_TYPOGRAPHY_REVIEW","authority":"OCR_REVIEW_ONLY","original_ocr":text}
    if _IMPERIAL.fullmatch(text):return {"literal":text,"basis":"UNCHANGED_OCR_EXPLICIT_DIMENSION","authority":"OCR_REVIEW_ONLY"}
    if len(words)!=3:return None
    first,mark,last=words
    if not re.fullmatch(r"\d+'",first["text"]) or mark["text"] not in ("_",".") or not re.fullmatch(r'\d+(?:/\d+)?"',last["text"]):return None
    a,b,c=[v["crop_bbox_px"] for v in words]
    if not a[2]<b[0]<b[2]<c[0]:return None
    top=min(a[1],c[1]);bottom=max(a[3],c[3]);height=bottom-top
    if not height>0:return None
    proofs=[]
    for g in meta["glyph_paths"]:
        if not g["filled_rectangle"]:continue
        x,y,X,Y=g["oriented_crop_bbox_px"];width,hh=X-x,Y-y
        if width<2.0*hh or width>.7*height or hh>.25*height:continue
        if not a[2]<x<X<c[0] or not .35*height<=(y+Y)/2-top<=.80*height:continue
        overlap=max(0,min(X,b[2])-max(x,b[0]))*max(0,min(Y,b[3])-max(y,b[1]))
        if overlap<.5*width*hh:continue
        proofs.append(g)
    # Repeated exact path envelopes from the same PDF paint operation may
    # be duplicated; retain occurrence IDs without inventing multiple marks.
    keys={tuple(q["oriented_crop_bbox_px"]) for q in proofs}
    if len(keys)!=1:return None
    return {"literal":first["text"]+" - "+last["text"],"basis":"SOURCE_FILLED_RECTANGLE_DASH_REVIEW",
        "authority":"OCR_REVIEW_ONLY","original_ocr":text,"source_mark_occurrences":[q["source_occurrence"] for q in proofs]}


def _batch(crops,lang,timeout=35,psm=7,digits_only=False):
    """One local Tesseract invocation, one padded input page per crop."""
    local_ocr.require_languages(lang)
    w=max(c.width for c in crops)+40;h=max(c.height for c in crops)+40
    if w*h*len(crops)>MAX_BATCH_PIXELS:raise ValueError("Outlined glyph batch pixel budget")
    with tempfile.TemporaryDirectory(prefix="serapeum-outline-ocr-") as tmp:
        d=Path(tmp);files=[]
        for i,c in enumerate(crops):
            tile=Image.new("RGB",(w,h),"white");tile.paste(c,(20,20))
            name=d/f"{i:03d}.png";tile.save(name);files.append(str(name))
        listing=d/"sources.txt";listing.write_text("\n".join(files)+"\n",encoding="utf-8")
        output=d/"recognized"
        local_ocr._ocr_run([str(listing),str(output),"-l",lang,"--psm",str(psm),"-c","tessedit_create_tsv=1"]+(["-c","tessedit_char_whitelist=0123456789"] if digits_only else []),d,timeout=timeout,single_thread=True)
        tsv=local_ocr._read_ocr_output(output.with_suffix(".tsv"),64*1024*1024)
        out=[[] for _ in crops]
        for word in local_ocr._parse_regions(tsv,w,h,include_page=True):
            i=word.pop("page_num")-1
            if not 0<=i<len(crops):raise ValueError("Outlined OCR page index invalid")
            x,y,X,Y=word["bbox_px"];c=crops[i]
            # Reject any word not located within the actual source crop.
            if 19<=x<=X<=21+c.width and 19<=y<=Y<=21+c.height:
                out[i].append({**word,"crop_bbox_px":[x-20,y-20,X-20,Y-20]})
        return out,hashlib.sha256(tsv.encode("utf-8")).hexdigest()

def review(page,projected,lang,allow_notched=True,render_allowed=True):
    from src.application.services.pdfium_dimension_relationships import discover_dimension_relationships
    f=projected.get("page_frame") or {};b=f.get("box")
    base={"schema":"outlined-dimension-review/v1","authority":"OCR_REVIEW_ONLY","can_govern_quantity":False,
          "source_sha256":projected.get("source_sha256"),"physical_page_no":projected.get("page_no"),
          "source_manifest_sha256":projected.get("chunk_set_sha256"),"observations":[]}
    try:
        if projected.get("status")!="PROJECTED_SOURCE_PATHS" or not b:return {**base,"status":"HOLD","reason":"RAW_GEOMETRY_UNAVAILABLE"}
        w,h=b[2]-b[0],b[3]-b[1]
        wr={"source_sha":projected["source_sha256"],"page_no":projected["page_no"],
            "page_frame":{"page_box":[0,0,w,h],"rotation_degrees":f["rotation"]},
            "coordinate_frame":"pdf_crop_top_left_unrotated","candidates":[]}
        from src.engine.extractors.pdf_base_stopped_dimensions import discover,compound_marker_pairs
        base_stopped=discover(projected)
        compound=compound_marker_pairs(projected)
        if compound:base["compound_marker_holds"]=compound
        valid=[]
        if allow_notched:
            g=discover_dimension_relationships(projected,wr)
            if g.get("status")!="SOURCE_RELATIONSHIPS_CAPTURED":return {**base,"status":"HOLD","reason":g.get("reason","GEOMETRY_HELD")}
            valid=[r for r in g["relationships"] if r.get("geometry_class")=="PAINTED_NOTCHED_ARROW_SHAFT"
                   and r.get("distinct_arrow_geometry_pairs")==1 and all(r["extension_candidates"])]
        if not valid and not base_stopped:return {**base,"status":"HOLD","reason":"COMPOUND_MARKER_SHAFT_AND_TEXT_REVIEW_REQUIRED"} if compound else {**base,"status":"NO_QUALIFIED_OUTLINED_SHAFT"}
        if not render_allowed:return {**base,"status":"HOLD","reason":"DOCUMENT_OUTLINED_REVIEW_BUDGET","geometry_shafts":len(valid)+len(base_stopped)}
        notched_count=len(valid)
        valid+=base_stopped
        # No source scale is inferred. Pixel mapping uses exact render DPI.
        dpi=min(300,int(72*math.sqrt(MAX_RENDER_PIXELS/(w*h))))
        if dpi<225:return {**base,"status":"HOLD","reason":"OUTLINED_RENDER_BUDGET"}
        from src.engine.extractors.pdf_resource_limits import guarded_pixmap
        pix=guarded_pixmap(page,dpi=dpi)
        import io
        im=Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB");scale=dpi/72
        paths=[]
        for q in projected["paths"]:
            if not q.get("fill_mode") or q.get("stroke") or q.get("visibility")=="EXPLICIT_CLIP_REVIEW_REQUIRED" or not q["points"]:continue
            pts=[_display_point([v[2]-b[0],b[3]-v[3]],f) for v in q["points"]]
            box=[min(v[0] for v in pts),min(v[1] for v in pts),max(v[0] for v in pts),max(v[1] for v in pts)]
            if .15<=box[2]-box[0]<=12 and .15<=box[3]-box[1]<=12:paths.append((q["source_occurrence"],box,_rectangular_glyph(pts,[v[1] for v in q["points"]])))
        crops=[];metadata=[]
        for i,r in enumerate(valid):
            if i>=notched_count:
                shaft={k:v for k,v in r.items() if k!="glyph_paths"}
                selected=[]
                for g in r["glyph_paths"]:
                    x,y,X,Y=g["bbox"]
                    corners=[_display_point(q,f) for q in ((x,y),(X,y),(X,Y),(x,Y))]
                    bb=[min(q[0] for q in corners),min(q[1] for q in corners),max(q[0] for q in corners),max(q[1] for q in corners)]
                    selected.append((g["source_occurrence"],bb,False))
                bounds=[min(x[0] for _,x,_ in selected),min(x[1] for _,x,_ in selected),max(x[2] for _,x,_ in selected),max(x[3] for _,x,_ in selected)]
                bounds=[max(0,math.floor(bounds[0]*scale)-2),max(0,math.floor(bounds[1]*scale)-2),min(im.width,math.ceil(bounds[2]*scale)+2),min(im.height,math.ceil(bounds[3]*scale)+2)]
                if bounds[0]>=bounds[2] or bounds[1]>=bounds[3]:continue
                crop=Image.new("RGB",(bounds[2]-bounds[0],bounds[3]-bounds[1]),"white")
                for _,bb,_ in selected:
                    patch=[max(bounds[0],math.floor(bb[0]*scale)-1),max(bounds[1],math.floor(bb[1]*scale)-1),min(bounds[2],math.ceil(bb[2]*scale)+1),min(bounds[3],math.ceil(bb[3]*scale)+1)]
                    if patch[0]<patch[2] and patch[1]<patch[3]:crop.paste(im.crop(patch),(patch[0]-bounds[0],patch[1]-bounds[1]))
                for angle in ((0,-90) if crop.height>crop.width else (0,)):
                    c=crop.rotate(angle,expand=True) if angle else crop
                    c=c.resize((2*c.width,2*c.height),Image.Resampling.BICUBIC)
                    crops.append(c);metadata.append({"shaft_index":i,"side":None,"rotation_degrees":angle,"shaft":shaft,
                        "source_bbox_px":bounds,"source_path_occurrences":[v for v,_,_ in selected],
                        "glyph_paths":[{"source_occurrence":v,"filled_rectangle":False,"oriented_crop_bbox_px":_glyph_box(bb,bounds,scale,angle)} for v,bb,_ in selected],
                        "crop_rgb_sha256":hashlib.sha256(c.tobytes()).hexdigest(),"crop_size":list(c.size),"presentation_scale":scale})
                if len(crops)>MAX_CROPS:return {**base,"status":"HOLD","reason":"OUTLINED_CROP_BUDGET"}
                continue
            a,z=[_display_point(x,f) for x in r["shaft"]["points"]];axis=0 if abs(a[1]-z[1])<.7 else 1
            lo,hi=sorted([a[axis],z[axis]]);span=hi-lo;mid=(lo+hi)/2;perp=(a[1-axis]+z[1-axis])/2
            arrows={str(x["source_occurrence"]) for pair in r["arrow_pairs"] for x in pair}
            shaft={**r["shaft"],"arrow_source_occurrences":sorted(arrows),
                   "extension_source_segments":[[{"source_occurrence":e["source_occurrence"],"source_segment":e["source_segment"]} for e in end] for end in r["extension_candidates"]]}
            for side in (-1,1):
                selected=[]
                for id,box,is_rect in paths:
                    if str(id) in arrows:continue
                    center=[(box[j]+box[j+2])/2 for j in (0,1)]
                    if abs(center[axis]-mid)<=min(.44*span,36) and .2<=side*(center[1-axis]-perp)<=11:selected.append((id,box,is_rect))
                if not selected:continue
                bounds=[min(x[0] for _,x,_ in selected),min(x[1] for _,x,_ in selected),max(x[2] for _,x,_ in selected),max(x[3] for _,x,_ in selected)]
                bounds=[max(0,math.floor(bounds[0]*scale)-2),max(0,math.floor(bounds[1]*scale)-2),min(im.width,math.ceil(bounds[2]*scale)+2),min(im.height,math.ceil(bounds[3]*scale)+2)]
                if bounds[0]>=bounds[2] or bounds[1]>=bounds[3]:continue
                crop=Image.new("RGB",(bounds[2]-bounds[0],bounds[3]-bounds[1]),"white")
                for _,box,_ in selected:
                    patch=[max(bounds[0],math.floor(box[0]*scale)-1),max(bounds[1],math.floor(box[1]*scale)-1),min(bounds[2],math.ceil(box[2]*scale)+1),min(bounds[3],math.ceil(box[3]*scale)+1)]
                    if patch[0]<patch[2] and patch[1]<patch[3]:crop.paste(im.crop(patch),(patch[0]-bounds[0],patch[1]-bounds[1]))
                # A shaft-aligned primary pass is separate from alternate
                # orientation. No selection based on a benchmark label.
                for angle in ((-90,0) if axis==1 else (0,)):
                    c=crop.rotate(angle,expand=True) if angle else crop
                    c=c.resize((2*c.width,2*c.height),Image.Resampling.BICUBIC)
                    crops.append(c);metadata.append({"shaft_index":i,"side":side,"rotation_degrees":angle,"shaft":shaft,
                       "source_bbox_px":bounds,"source_path_occurrences":[s for s,_,_ in selected],
                       "glyph_paths":[{"source_occurrence":id,"filled_rectangle":is_rect,"oriented_crop_bbox_px":_glyph_box(box,bounds,scale,angle)} for id,box,is_rect in selected],
                       "crop_rgb_sha256":hashlib.sha256(c.tobytes()).hexdigest(),"crop_size":list(c.size),"presentation_scale":scale})
                if len(crops)>MAX_CROPS:return {**base,"status":"HOLD","reason":"OUTLINED_CROP_BUDGET"}
        if not crops:return {**base,"status":"NO_VISIBLE_GLYPH_REGIONS","geometry_shafts":len(valid)}
        # Engine language stays user's selection; English-only technical
        # recognition is an explicitly separate alternative when selected.
        review_lang="eng" if "eng" in lang.split("+") else lang
        outputs,receipt=_batch(crops,review_lang)
        for meta,words in zip(metadata,outputs):
            meta.update(raw_text=" ".join(word["text"] for word in words),words=words)
            c=_source_mark_candidate(meta)
            if c:meta["structured_review_candidate"]=c
        if base_stopped:
            from src.engine.extractors.pdf_stroke_fraction_review import supplement
            supplement(metadata,projected,im,scale,_batch,review_lang)
        # One explicit, consistent candidate across independent orientation/side
        # passes, or HOLD. Never union conflicting OCR values.
        decisions=[]
        for i,r in enumerate(valid):
            candidates=[m for m in metadata if m["shaft_index"]==i and m.get("structured_review_candidate")]
            values={m["structured_review_candidate"]["literal"] for m in candidates}
            decisions.append({"shaft_index":i,"status":"UNIQUE_REVIEW_CANDIDATE" if len(values)==1 else "AMBIGUOUS_OR_NO_EXPLICIT_LABEL",
                "literal":next(iter(values)) if len(values)==1 else None,"observed_literal_candidates":sorted(values),
                "authority":"OCR_REVIEW_ONLY","can_govern_quantity":False})
        return {**base,"status":"OCR_CANDIDATES_UNVERIFIED","geometry_shafts":len(valid),"structured_review_decisions":decisions,"language":review_lang,"psm":7,
                "render_dpi":dpi,"render_size":list(im.size),"render_rgb_sha256":hashlib.sha256(im.tobytes()).hexdigest(),
                "tsv_sha256":receipt,"observations":metadata}
    except Exception as exc:return {**base,"status":"HOLD","reason":str(exc)[:180]}

def from_capture(page,manifest,records,lang,allow_notched=True,render_allowed=True):
    from src.engine.extractors.pdfium_vector_evidence import digest
    from src.application.services.pdfium_path_coordinates import project_verified_page
    if manifest.get("status")!="RAW_VECTOR_CAPTURED":return None
    try:
        chunks=[];hashes=[]
        for r in records:
            d=r["data"];raw=d["raw"]
            raw=json.loads(raw) if isinstance(raw,str) else raw
            actual=digest(raw)
            if actual!=d["derivative_sha256"]:return {"status":"HOLD","reason":"OUTLINED_RAW_CHUNK_DIGEST","authority":"OCR_REVIEW_ONLY"}
            chunks.append(raw);hashes.append(actual)
        if digest(hashes)!=manifest["chunk_set_sha256"]:return {"status":"HOLD","reason":"OUTLINED_RAW_MANIFEST_DIGEST","authority":"OCR_REVIEW_ONLY"}
        if not allow_notched and not any(r.get("kind")=="path" and r.get("fill_mode") and ((r.get("stroke") and r.get("segment_count") in (3,4)) or (not r.get("stroke") and r.get("segment_count")==8)) for ch in chunks for r in ch["records"]):
            return {"status":"NO_QUALIFIED_OUTLINED_SHAFT","authority":"OCR_REVIEW_ONLY","can_govern_quantity":False}
        return review(page,project_verified_page({"status":"RAW_VECTOR_CAPTURED","manifest":manifest,"chunks":chunks}),lang,allow_notched,render_allowed)
    except (ValueError,KeyError,TypeError,AttributeError,RuntimeError) as exc:
        return {"status":"HOLD","reason":str(exc)[:180],"authority":"OCR_REVIEW_ONLY","can_govern_quantity":False}
