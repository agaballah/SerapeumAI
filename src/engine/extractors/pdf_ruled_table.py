"""Fixed protected original-PDF selected table reading, no engineering interpretation."""
from __future__ import annotations
import math
import time
import hashlib
import subprocess
from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count,check_render

MAX_OCR_CELLS=256
MAX_OCR_SECONDS=43
# Full native grayscale scan is decoded once under the existing PDF render
# process budget; the selected source crop/grid remains capped at 12M.
MAX_NATIVE_SCAN_PIXELS=40_000_000
MAX_NATIVE_SCAN_EDGE=10_000


def _native_scan_crop(pg,region,frame,manifest):
    """Use original decoded samples of a single full-page bilevel image.

    A rendered page can interpolate a 144dpi scan and create new glyph-like
    grid remnants. Do not take the bitmap shortcut for mixed, rotated,
    masked/colored or nested content. Source sample units are explicit,
    separate from the PDF display-point frame.
    """
    import numpy as np
    import pypdfium2
    if manifest.get("status")!="NATIVE_TEXT_CAPTURED" or manifest.get("characters")!=0 or pg.get_rotation()!=0:
        return None,None
    objects=list(pg.get_objects(max_depth=1))
    if len(objects)!=1 or objects[0].type!=pypdfium2.raw.FPDF_PAGEOBJ_IMAGE:
        return None,None
    image=objects[0];m=image.get_matrix();w,h=image.get_px_size()
    if (not 0<w*h<=MAX_NATIVE_SCAN_PIXELS or max(w,h)>MAX_NATIVE_SCAN_EDGE or m.a<=0 or m.d<=0
            or abs(m.b)>1e-7 or abs(m.c)>1e-7):
        return None,None
    bounds=[m.e,m.f,m.e+m.a,m.f+m.d]
    if any(abs(x-y)>1.01 for x,y in zip(bounds,frame)):
        return None,None
    L=max(0,math.floor((region[0]-m.e)*w/m.a));R=min(w,math.ceil((region[2]-m.e)*w/m.a))
    T=max(0,math.floor((m.f+m.d-region[3])*h/m.d));B=min(h,math.ceil((m.f+m.d-region[1])*h/m.d))
    if not 0<=L<R<=w or not 0<=T<B<=h or (R-L)*(B-T)>12_000_000 or max(R-L,B-T)>6000:return None,None
    bm=image.get_bitmap(render=False)
    try:
        if bm.mode not in ("L","BGR","RGB") or (bm.width,bm.height)!=(w,h):
            return None,None
        pil=bm.to_pil()
        try:
            full=np.asarray(pil,dtype=np.uint8)
            if full.shape not in ((h,w),(h,w,3)):return None,None
            gray=full if full.ndim==2 else full[:,:,0]
            # Some exact monochrome CCITT sources are decoded by PDFium
            # into three equal RGB channels. Qualify that case only on
            # equality of every original sample, never color conversion.
            hasher=hashlib.sha256()
            for y in range(0,h,128):
                block=gray[y:y+128]
                if (full.ndim==3 and (not np.array_equal(block,full[y:y+128,:,1])
                        or not np.array_equal(block,full[y:y+128,:,2]))):return None,None
                if np.any((block!=0)&(block!=255)):return None,None
                hasher.update(block.tobytes())
            original_hash=hasher.hexdigest()
            crop=gray[T:B,L:R].copy()
        finally:pil.close()
    finally:bm.close()
    return crop,{"schema":"pdf-single-native-bilevel-image/v1","image_width":w,"image_height":h,
                 "image_bounds_user_points":bounds,"original_image_pixels_sha256":original_hash,
                 "source_crop_pixels":[L,T,R,B],"source_crop_pixels_sha256":hashlib.sha256(crop.tobytes()).hexdigest(),
                 "source_pixel_origin":"TOP_LEFT","native_image_only":True}


def _rotated_source_box(box,w,h,rotation):
    l,t,r,b=box
    if rotation==0:return [l,t,r,b]
    if rotation==90:return [h-b,l,h-t,r]
    if rotation==180:return [w-r,h-b,w-l,h-t]
    if rotation==270:return [t,w-r,b,w-l]
    raise ValueError("Unsupported original page rotation.")


def _native_rgb_scan_crop(pg,region,frame,manifest):
    """Bounded native RGB source review, preserving decoded pixels and exact rotation."""
    import numpy as np
    import pypdfium2
    from PIL import Image
    rotation=pg.get_rotation()
    if manifest.get("status")!="NATIVE_TEXT_CAPTURED" or manifest.get("characters")!=0 or rotation not in (0,90,180,270):
        return None,None,None
    objects=list(pg.get_objects(max_depth=1))
    if len(objects)!=1 or objects[0].type!=pypdfium2.raw.FPDF_PAGEOBJ_IMAGE:
        return None,None,None
    image=objects[0];m=image.get_matrix();w,h=image.get_px_size()
    if (not 0<w*h<=MAX_NATIVE_SCAN_PIXELS or max(w,h)>MAX_NATIVE_SCAN_EDGE or m.a<=0 or m.d<=0
            or abs(m.b)>1e-7 or abs(m.c)>1e-7):
        return None,None,None
    bounds=[m.e,m.f,m.e+m.a,m.f+m.d]
    if any(abs(x-y)>1.01 for x,y in zip(bounds,frame)):
        return None,None,None
    l=max(0,math.floor((region[0]-m.e)*w/m.a));r=min(w,math.ceil((region[2]-m.e)*w/m.a))
    t=max(0,math.floor((m.f+m.d-region[3])*h/m.d));b=min(h,math.ceil((m.f+m.d-region[1])*h/m.d))
    if not 0<=l<r<=w or not 0<=t<b<=h or (r-l)*(b-t)>12_000_000 or max(r-l,b-t)>6000:
        return None,None,None
    bm=image.get_bitmap(render=False)
    try:
        if bm.mode not in ("L","RGB","BGR") or (bm.width,bm.height)!=(w,h):return None,None,None
        pil=bm.to_pil()
        try:
            decoded=pil.convert("RGB")
            try:
                raw=np.asarray(decoded)
                digest=hashlib.sha256()
                for i in range(0,h,128):digest.update(raw[i:i+128].tobytes())
                # Crop before rotation; neither operation interpolates source samples.
                selected=raw[t:b,l:r]
                rgb=np.rot90(selected,k={0:0,90:3,180:2,270:1}[rotation]).copy()
            finally:decoded.close()
        finally:pil.close()
    finally:bm.close()
    gray=np.asarray(Image.fromarray(rgb).convert("L"),dtype=np.uint8).copy()
    receipt={"schema":"pdf-single-native-rgb-image/v1","native_image_only":True,
        "image_width":w,"image_height":h,"image_bounds_user_points":bounds,
        "source_pixel_origin":"TOP_LEFT","source_crop_pixels":[l,t,r,b],
        "original_image_rgb_sha256":digest.hexdigest(),
        "display_rotation":rotation,"rotated_source_crop_pixels":_rotated_source_box([l,t,r,b],w,h,rotation),
        "source_crop_rgb_sha256":hashlib.sha256(rgb.tobytes()).hexdigest(),
        "source_crop_pixels_sha256":hashlib.sha256(gray.tobytes()).hexdigest(),
        "gray_projection":"PIL_RGB_TO_L","no_resampling":True}
    return gray,rgb,receipt


def read_table(path,sha,op):
    import numpy as np
    from PIL import Image,ImageOps
    import pypdfium2
    from pypdfium2._helpers.bitmap import PdfPosConv
    from src.infra.adapters.pdfium_page_reader import PdfiumPage
    from src.engine.extractors.pdfium_text_evidence import capture_page_text
    from src.engine.extractors import local_ocr
    from src.application.services.ruled_table_source_review import discover_selected_grid,native_cells,review_cell_readings,discover_scan_grid
    check_source_size(path)
    with pypdfium2.PdfDocument(str(path)) as doc:
        count=check_page_count(len(doc)); n=op["page"]
        if not 1<=n<=count:raise ValueError("Exact table source page unavailable.")
        pg=doc[n-1]
        try:
            w,h=pg.get_size();frame=list(pg.get_bbox());region=op['region']
            if not (frame[0]<=region[0]<region[2]<=frame[2] and frame[1]<=region[1]<region[3]<=frame[3]):
                raise ValueError("Select a table inside the exact original PDF page.")
            conv=PdfPosConv(pg,(0,0,math.ceil(w),math.ceil(h),0))
            pts=[conv.to_bitmap(x,y) for x in (region[0],region[2]) for y in (region[1],region[3])]
            l,t,R,B=max(0,min(x for x,y in pts)),max(0,min(y for x,y in pts)),min(w,max(x for x,y in pts)),min(h,max(y for x,y in pts))
            if not 0<R-l<=1200 or not 0<B-t<=1200:raise ValueError("Select a smaller complete table region.")
            # High-quality vector render limited to a selected table; avoid
            # unbounded whole-sheet 288 DPI bitmaps.
            scale=4.0
            check_render(R-l,B-t,scale,max_pixels=12_000_000)
            manifest,chunks,_=capture_page_text(PdfiumPage(pg,pypdfium2.raw),sha,n,"table-source",0,16*1024*1024)
            gray,image_frame=_native_scan_crop(pg,region,frame,manifest)
            rgb=None
            from src.engine.extractors.independent_ocr import source_candidate_enabled
            if gray is None and source_candidate_enabled():
                gray,rgb,image_frame=_native_rgb_scan_crop(pg,region,frame,manifest)
            if gray is None:
                bm=pg.render(scale=scale,crop=(l,h-B,w-R,t),may_draw_forms=False)
                try:im=bm.to_pil().convert("L").copy()
                finally:bm.close()
                gray=np.asarray(im,dtype=np.uint8).copy();im.close()
            original_sha=hashlib.sha256(gray.tobytes()).hexdigest();deskew=None
            chars=[c for r in chunks for c in r["data"]["raw"]["records"]]
            try:grid=discover_selected_grid(gray,scan_rules=image_frame is not None,faint_scan_rgb=rgb)
            except ValueError:
                if rgb is not None:
                    # Do not discard original color marks or apply an unbound grayscale transform.
                    raise ValueError("Native RGB table geometry needs explicit source review.")
                # Keep a mapped drawing's text coordinate frame exact; only
                # an original scan with no native characters may use shear.
                if manifest.get("status")!="NATIVE_TEXT_CAPTURED" or manifest.get("characters")!=0:raise
                gray,grid,deskew=discover_scan_grid(gray)
        finally:pg.close()
    grid_receipt={"schema":"pdf-selected-ruled-table/v1","source_sha256":sha,"physical_page":n,
                  "region_user_points":region,"display_crop_points":[l,t,R,B],
                  "pixels_per_display_point":scale,"source_page_bbox":frame,
                  "source_pixels_sha256":original_sha,
                  "analysis_pixels_sha256":hashlib.sha256(gray.tobytes()).hexdigest(),
                  "deskew":deskew,
                  "native_text_manifest":{k:v for k,v in manifest.items() if k not in ("run_id","first_ordinal")},
                  "language":op["language"],"can_govern_truth":False}
    if image_frame is not None:grid_receipt["native_scan_image_frame"]=image_frame
    native=None
    if manifest["status"]=="NATIVE_TEXT_CAPTURED" and deskew is None and image_frame is None:
        native=native_cells(grid,{"status":"NATIVE_TEXT_CAPTURED","manifest":manifest,"characters":chars},
                            crop_origin_display_points=[l,t],pixels_per_point=scale)
        # Unmapped or absent native text can never be a trusted empty cell
        # where the original interior displays meaningful dark ink.
        for row in native["rows"]:
            for c in row["cells"]:
                x,y,X,Y=c["bbox"];crop=gray[y:Y,x:X]
                c["source_crop_sha256"]=hashlib.sha256(crop.tobytes()).hexdigest()
                ink=crop<grid["threshold"]
                # Four one-pixel intersection artifacts can remain just inside
                # a ruled cell. Retain their exact locations; any other dark
                # pixel in a text-empty cell remains visual content to review.
                corners={(0,0),(0,crop.shape[1]-1),(crop.shape[0]-1,0),(crop.shape[0]-1,crop.shape[1]-1)}
                c["rule_corner_pixels"]=[list(q) for q in sorted(corners) if ink[q]]
                interior_ink=ink.copy()
                for q in corners: interior_ink[q]=False
                if not c["native_literal"] and np.any(interior_ink):
                    c["native_reading_status"]="HOLD_VISUAL_OR_UNMAPPED_CONTENT"
    need_ocr=(native is None or any(c["native_reading_status"]!="NATIVE_SOURCE_REVIEW_ONLY"
                                    for r in native["rows"] for c in r["cells"]))
    if native and not need_ocr:
        return {**grid_receipt,"status":"NATIVE_TABLE_REVIEW_ONLY","native":native,"ocr":None}
    # Preserve the native source observations and holds even if OCR is absent,
    # unavailable or disagrees. This never treats an OCR reading as native text.
    if sum(len(r["cells"]) for r in grid["rows"])>MAX_OCR_CELLS:
        return {**grid_receipt,"status":"TABLE_OCR_HELD","native":native,"ocr":None,"grid":grid,
                "ocr_hold":"Selected table exceeds bounded local OCR cell budget."}
    token=local_ocr._worker_languages.set(op["language"]);start=time.monotonic()
    try:
        local_ocr.require_languages(op["language"])
        def read_image(crop):
            # Normalize only the recognition view, not the stored original
            # pixels. Remove four known rule-corner artefacts, then trim
            # empty margins to the bounded original ink rectangle.
            view=crop.copy()
            for y,x in {(0,0),(0,view.shape[1]-1),(view.shape[0]-1,0),(view.shape[0]-1,view.shape[1]-1)}:view[y,x]=255
            yy,xx=np.where(view<grid["threshold"])
            if not len(yy):return ["",""]
            pad=2
            content=view[max(0,int(yy.min())-pad):min(view.shape[0],int(yy.max())+pad+1),
                         max(0,int(xx.min())-pad):min(view.shape[1],int(xx.max())+pad+1)]
            if image_frame is not None:
                # Existing scan cell benchmark uses an inset recognition view
                # on preserved full original cell samples. Do not remove
                # content touching a row boundary from the stored evidence.
                if min(view.shape)>5:
                    inner=view[1:-1,1:-1]
                    yy,xx=np.where(inner<grid["threshold"])
                    if not len(yy):return ["",""]
                    content=inner[max(0,int(yy.min())-1):min(inner.shape[0],int(yy.max())+2),
                                  max(0,int(xx.min())-1):min(inner.shape[1],int(xx.max())+2)]
                src=Image.fromarray(content)
                try:scaled=src.resize((src.width*4,src.height*4),Image.Resampling.BICUBIC)
                finally:src.close()
                try:im=ImageOps.expand(scaled,border=16,fill=255)
                finally:scaled.close()
            else:im=ImageOps.expand(Image.fromarray(content),border=12,fill=255)
            try:
                out=[]
                # Segmentation strategy follows visible crop geometry, not
                # a preassigned numeric/engineering field. Narrow one-glyph
                # crops get character and line reads; wrapped cells get two
                # bounded block layouts rather than a sparse whole-drawing pass.
                ink_rows=np.flatnonzero(np.any(content<grid["threshold"],axis=1))
                substantial=[]
                for y in ink_rows:
                    if substantial and y<=substantial[-1][1]+2:substantial[-1][1]=int(y)
                    else:substantial.append([int(y),int(y)])
                blocks=[b for b in substantial if b[1]-b[0]+1>=max(3,content.shape[0]*.12)]
                if len(blocks)>=2:modes=(6,4)
                elif content.shape[1]<=1.2*content.shape[0] and content.shape[0]<100:modes=(7,10)
                else:modes=(6,7)
                for psm in modes:
                    remain=MAX_OCR_SECONDS-(time.monotonic()-start)
                    if remain<.3:raise ValueError("Local table OCR time budget exhausted.")
                    text,_=local_ocr._recognize_text_and_regions(im,op["language"],timeout=min(8,remain),psm=psm)
                    out.append(" ".join(text.split()))
                return out
            finally:im.close()
        ocr=review_cell_readings(gray,grid,read_image)
        receipt={**grid_receipt,"status":"TABLE_OCR_REVIEW_ONLY","native":native,"ocr":ocr}
        # Source-development qualification only, using the existing pinned
        # independent model. A model reading cannot replace OCR or become
        # a fact. No frozen/installed application feature is enabled.
        from src.engine.extractors.independent_ocr import source_candidate_enabled,independent_image_candidate
        if image_frame is not None and op["language"]=="eng" and source_candidate_enabled():
            cells=[{"row":row["row"],"column":c["column"],"bbox":c["bbox"],"source_crop_sha256":c["source_crop_sha256"]}
                   for row in ocr["rows"] for c in row["cells"] if "source_crop_sha256" in c]
            im=Image.fromarray(rgb if rgb is not None else gray).convert("RGB")
            try:candidate=independent_image_candidate(im,ruled_cells=cells,
                        timeout=min(12.,max(1.,55-(time.monotonic()-start))))
            finally:im.close()
            if candidate and candidate.get("ruled_cell_review"):
                receipt["independent_cell_review"]={**candidate["ruled_cell_review"],
                    "model_sha256":candidate["model_sha256"],"engine_versions":candidate["engine_versions"],
                    "status":"UNVERIFIED_SOURCE_REVIEW"}
            else:
                receipt["independent_cell_review"]={"status":"UNAVAILABLE","authority":"OCR_REVIEW_ONLY",
                    "can_govern_truth":False,"reason":(candidate or {}).get("reason","Independent reviewer unavailable")}
        return receipt
    except (ValueError,OSError,RuntimeError,TypeError,subprocess.SubprocessError) as exc:
        return {**grid_receipt,"status":"TABLE_OCR_HELD","native":native,"ocr":None,"grid":grid,"ocr_hold":str(exc)[:180]}
    finally:local_ocr._worker_languages.reset(token)


def validate_table_receipt(payload,op,expected_sha):
    """Parent-side bounded IPC receipt validation, never trust child authority."""
    import re
    def digest(v):return isinstance(v,str) and bool(re.fullmatch(r"[0-9a-f]{64}",v))
    def box(v,w,h):return isinstance(v,list) and len(v)==4 and all(type(x) is int for x in v) and 0<=v[0]<v[2]<=w and 0<=v[1]<v[3]<=h
    if (not isinstance(payload,dict) or payload.get("schema")!="pdf-selected-ruled-table/v1"
            or payload.get("source_sha256")!=expected_sha or payload.get("physical_page")!=op["page"]
            or payload.get("region_user_points")!=op["region"] or payload.get("language")!=op["language"]
            or payload.get("can_govern_truth") is not False or payload.get("pixels_per_display_point")!=4.0
            or not digest(payload.get("source_pixels_sha256"))
            or payload.get("status") not in ("NATIVE_TABLE_REVIEW_ONLY","TABLE_OCR_REVIEW_ONLY","TABLE_OCR_HELD")):
        raise ValueError("Original PDF table review receipt invalid.")
    frame=payload.get("display_crop_points")
    if (not isinstance(frame,list) or len(frame)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in frame)
            or not 0<frame[2]-frame[0]<=1200 or not 0<frame[3]-frame[1]<=1200):
        raise ValueError("Invalid exact PDF display crop.")
    manifest=payload.get("native_text_manifest")
    if not isinstance(manifest,dict) or manifest.get("source_sha256")!=expected_sha or manifest.get("page_no")!=op["page"]:
        raise ValueError("Missing exact native source manifest.")
    native,ocr,grid=payload.get("native"),payload.get("ocr"),payload.get("grid")
    if payload["status"]=="NATIVE_TABLE_REVIEW_ONLY" and (native is None or ocr is not None):
        raise ValueError("Native-only table receipt mismatch.")
    if payload["status"]=="TABLE_OCR_REVIEW_ONLY" and ocr is None:
        raise ValueError("Missing OCR review lane.")
    if payload["status"]=="TABLE_OCR_HELD" and (ocr is not None or not isinstance(payload.get("ocr_hold"),str)):
        raise ValueError("Invalid explicit OCR hold.")
    if native is None and ocr is None and grid is None:
        raise ValueError("No table source evidence.")
    analysis_sha=payload.get("analysis_pixels_sha256");deskew=payload.get("deskew")
    if not digest(analysis_sha):raise ValueError("Missing exact analysis crop identity.")
    w0,h0=(frame[2]-frame[0])*4,(frame[3]-frame[1])*4
    img=payload.get("native_scan_image_frame")
    if img is not None:
        if (not isinstance(img,dict) or img.get("schema") not in ("pdf-single-native-bilevel-image/v1","pdf-single-native-rgb-image/v1")
                or img.get("native_image_only") is not True or img.get("source_pixel_origin")!="TOP_LEFT"
                or img.get("source_crop_pixels_sha256")!=payload["source_pixels_sha256"]
                or manifest.get("characters")!=0 or native is not None
                or (img.get("schema")=="pdf-single-native-bilevel-image/v1" and not digest(img.get("original_image_pixels_sha256")))):
            raise ValueError("Invalid original embedded scan receipt.")
        iw,ih=img.get("image_width"),img.get("image_height")
        ib,cb=img.get("image_bounds_user_points"),img.get("source_crop_pixels")
        if (type(iw) is not int or type(ih) is not int or not 0<iw*ih<=MAX_NATIVE_SCAN_PIXELS or max(iw,ih)>MAX_NATIVE_SCAN_EDGE
                or not isinstance(ib,list) or len(ib)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in ib)
                or not 0<ib[2]-ib[0] or not 0<ib[3]-ib[1] or not box(cb,iw,ih)
                or (cb[2]-cb[0])*(cb[3]-cb[1])>12_000_000 or max(cb[2]-cb[0],cb[3]-cb[1])>6000):
            raise ValueError("Invalid embedded scan geometry.")
        page_box=payload.get("source_page_bbox")
        if not isinstance(page_box,list) or len(page_box)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in page_box):
            raise ValueError("Missing native scan page bounds.")
        reg=op["region"];sx=iw/(ib[2]-ib[0]);sy=ih/(ib[3]-ib[1])
        expected=[max(0,math.floor((reg[0]-ib[0])*sx)),max(0,math.floor((ib[3]-reg[3])*sy)),
                  min(iw,math.ceil((reg[2]-ib[0])*sx)),min(ih,math.ceil((ib[3]-reg[1])*sy))]
        if cb!=expected or any(abs(a-b)>1.01 for a,b in zip(ib,page_box)):
            raise ValueError("Native scan crop does not bind to selected original page.")
        w0,h0=cb[2]-cb[0],cb[3]-cb[1]
        if img["schema"]=="pdf-single-native-rgb-image/v1":
            rotation=img.get("display_rotation")
            if (rotation not in (0,90,180,270) or type(rotation) is not int
                    or rotation!=manifest.get("rotation") or not digest(img.get("original_image_rgb_sha256"))
                    or not digest(img.get("source_crop_rgb_sha256")) or img.get("no_resampling") is not True
                    or img.get("gray_projection")!="PIL_RGB_TO_L" or deskew is not None
                    or img.get("rotated_source_crop_pixels")!=_rotated_source_box(cb,iw,ih,rotation)):
                raise ValueError("Invalid native RGB source rotation or crop receipt.")
            if rotation in (90,270):w0,h0=h0,w0
    padding=0
    def valid_shear(v,w,h):
        return (isinstance(v,dict) and v.get("schema")=="scan-ruled-table-row-shear/v1"
                and v.get("width")==w and v.get("height")==h
                and digest(v.get("original_pixels_sha256")) and digest(v.get("analysis_pixels_sha256"))
                and v.get("lost_source_ink")==0 and v.get("original_y_equals_analysis_y_plus_column_shift") is True
                and isinstance(v.get("column_y_shifts"),list) and len(v["column_y_shifts"])==w<=6000
                and all(type(k) is int and abs(k)<=100 for k in v["column_y_shifts"]))
    if deskew is None:
        if analysis_sha!=payload["source_pixels_sha256"]:raise ValueError("Unexplained source raster change.")
    else:
        if (not isinstance(deskew,dict) or deskew.get("original_pixels_sha256")!=payload["source_pixels_sha256"]
                or deskew.get("analysis_pixels_sha256")!=analysis_sha or deskew.get("lost_source_ink")!=0
                or manifest.get("characters")!=0 or native is not None):
            raise ValueError("Invalid original scan coordinate correction.")
        if deskew.get("schema")=="scan-ruled-table-row-shear/v1":
            w,h=deskew.get("width"),deskew.get("height")
            if (type(w) is not int or type(h) is not int or abs(w-w0)>2 or abs(h-h0)>2 or not valid_shear(deskew,w,h)):
                raise ValueError("Invalid original scan coordinate correction.")
        elif deskew.get("schema")=="scan-ruled-table-two-shear/v1":
            padding=deskew.get("padding");ow,oh=deskew.get("original_width"),deskew.get("original_height")
            w,h=deskew.get("width"),deskew.get("height")
            row,col=deskew.get("row_shear"),deskew.get("column_shear_transposed")
            if (type(padding) is not int or not 1<=padding<=63 or type(ow) is not int or type(oh) is not int
                    or abs(ow-w0)>2 or abs(oh-h0)>2 or w!=ow+2*padding or h!=oh+2*padding
                    or type(w) is not int or type(h) is not int or not 0<w*h<=12_000_000
                    or deskew.get("row_then_column_integer_inverse") is not True
                    or deskew.get("all_original_pixels_round_trip") is not True
                    or not valid_shear(row,w,h) or not valid_shear(col,h,w)):
                raise ValueError("Invalid bounded two-axis scan correction.")
        else:raise ValueError("Unknown original scan coordinate correction.")
    geometry_signature=None
    for mode,lane in (("native",native),("ocr",ocr),("geometry",grid)):
        if lane is None:continue
        if not isinstance(lane,dict) or lane.get("can_govern_truth") is not False or lane.get("source_pixels_sha256")!=analysis_sha:
            raise ValueError("Table lanes differ from original crop.")
        w,h=lane.get("width"),lane.get("height")
        if (type(w) is not int or type(h) is not int or not 0<w*h<=12_000_000
                or abs(w-w0-2*padding)>2 or abs(h-h0-2*padding)>2):
            raise ValueError("Table grid bounds mismatch.")
        if img is not None and img["schema"]=="pdf-single-native-rgb-image/v1":
            f=lane.get("faint_rule_evidence")
            if (not isinstance(f,dict) or f.get("source_rgb_sha256")!=img["source_crop_rgb_sha256"]
                    or f.get("analysis_gray_sha256")!=analysis_sha or f.get("authority")!="SOURCE_GEOMETRY_REVIEW_ONLY"
                    or type(f.get("chromatic_pixels_excluded_from_grid")) is not int
                    or not 0<=f["chromatic_pixels_excluded_from_grid"]<=w*h):
                raise ValueError("Native RGB rule evidence does not bind to exact source.")
        rows=lane.get("rows");xb=lane.get("vertical_bands");yb=lane.get("horizontal_bands")
        if not isinstance(rows,list) or not 1<=len(rows)<=128 or not isinstance(xb,list) or not 2<=len(xb)<=128 or not isinstance(yb,list) or len(yb)!=len(rows)+1:
            raise ValueError("Invalid bounded table rows or rules.")
        for bands,bound in ((xb,w),(yb,h)):
            if any(not isinstance(b,list) or len(b)!=2 or any(type(v) is not int for v in b) or not 0<=b[0]<=b[1]<bound for b in bands):
                raise ValueError("Table rule outside original crop.")
            if any(a[1]>=b[0] for a,b in zip(bands,bands[1:])):raise ValueError("Overlapping original table rules.")
        signature=[];seen=set();total=0
        for i,row in enumerate(rows):
            if not isinstance(row,dict) or row.get("row")!=i or not isinstance(row.get("cells"),list):
                raise ValueError("Invalid table row identity.")
            sr=[];end=0
            for c in row["cells"]:
                total+=1
                if (total>1000 or not isinstance(c,dict) or type(c.get("column")) is not int
                        or type(c.get("column_span")) is not int or c["column"]!=end
                        or not 1<=c["column_span"] or end+c["column_span"]>=len(xb) or not box(c.get("bbox"),w,h)):
                    raise ValueError("Invalid bounded table cell span.")
                right=end+c["column_span"]; expected_box=[xb[end][1]+1,yb[i][1]+1,xb[right][0],yb[i+1][0]]
                if c["bbox"]!=expected_box:raise ValueError("Table cell outside its original rules.")
                sr.append((end,right,c["bbox"]));end=right
                if mode=="native":
                    if (not digest(c.get("source_crop_sha256")) or c.get("can_govern_truth") is not False
                            or not isinstance(c.get("native_literal"),str) or len(c["native_literal"])>8192
                            or not isinstance(c.get("native_glyphs"),list) or not isinstance(c.get("native_holds"),list)):
                        raise ValueError("Invalid native table cell source evidence.")
                    for glyph in c["native_glyphs"]:
                        ident=glyph.get("source_char_index")
                        if type(ident) is not int or not 0<=ident<150000 or ident in seen or not isinstance(glyph.get("text"),str) or len(glyph["text"])>4:
                            raise ValueError("Duplicate or invalid original table glyph.")
                        seen.add(ident)
                if mode=="ocr":
                    readings=c.get("reading_candidates")
                    if (not isinstance(readings,list) or len(readings) not in (0,2)
                            or any(not isinstance(v,str) or len(v)>8192 for v in readings)
                            or (readings and not digest(c.get("source_crop_sha256")))):
                        raise ValueError("Invalid source-table OCR candidates.")
            if row["cells"] and end!=len(xb)-1:raise ValueError("Incomplete table cell row span.")
            signature.append(sr)
        if geometry_signature is None:geometry_signature=(xb,yb,signature)
        elif geometry_signature!=(xb,yb,signature):raise ValueError("Native and OCR table coordinates differ.")

    independent=payload.get("independent_cell_review")
    if independent is not None:
        from src.engine.extractors.rapid_ocr_worker import PINS,VERSIONS
        if (not isinstance(independent,dict) or independent.get("authority")!="OCR_REVIEW_ONLY"
                or independent.get("can_govern_truth") is not False or img is None or native is not None or ocr is None):
            raise ValueError("Independent source table authority mismatch.")
        if independent.get("status")=="UNAVAILABLE":
            if not isinstance(independent.get("reason"),str):raise ValueError("Independent reviewer hold absent.")
        else:
            if (independent.get("schema")!="independent-ruled-cell-ocr/v1"
                    or independent.get("status")!="UNVERIFIED_SOURCE_REVIEW" or independent.get("model_sha256")!=PINS
                    or independent.get("engine_versions")!=VERSIONS
                    or independent.get("source_analysis_pixels_sha256")!=analysis_sha
                    or independent.get("width")!=ocr["width"] or independent.get("height")!=ocr["height"]):
                raise ValueError("Independent source table provenance mismatch.")
            expected=[(row["row"],c["column"],c["bbox"],c["source_crop_sha256"])
                      for row in ocr["rows"] for c in row["cells"] if "source_crop_sha256" in c]
            rows=independent.get("rows")
            if not isinstance(rows,list) or len(rows)!=len(expected) or len(rows)>256:
                raise ValueError("Independent source table cell extent differs.")
            def candidate(obj):
                if not isinstance(obj,dict) or not isinstance(obj.get("literal"),str) or len(obj["literal"])>8192:return False
                z=obj.get("confidence_raw")
                return z is None or (type(z) in (float,int) and math.isfinite(z) and 0<=z<=1)
            for row,e in zip(rows,expected):
                if (not isinstance(row,dict) or (row.get("row"),row.get("column"),row.get("bbox"),row.get("source_crop_sha256"))!=e
                        or row.get("authority")!="OCR_REVIEW_ONLY" or row.get("can_govern_truth") is not False
                        or not candidate(row.get("whole_cell")) or not digest(row.get("recognition_view_sha256"))):
                    raise ValueError("Independent source cell identity mismatch.")
                local=row.get("recognition_view_bbox")
                if not box(local,w,h) or not e[2][0]<=local[0]<local[2]<=e[2][2] or not e[2][1]<=local[1]<local[3]<=e[2][3]:
                    raise ValueError("Independent recognition view outside source cell.")
                lines=row.get("lines")
                if not isinstance(lines,list) or not 1<=len(lines)<=8:
                    raise ValueError("Independent source review line budget.")
                last=local[1]
                for line in lines:
                    b=line.get("bbox")
                    if (not box(b,w,h) or not local[0]<=b[0]<b[2]<=local[2] or not last<=b[1]<b[3]<=local[3]
                            or not candidate(line) or not digest(line.get("analysis_pixels_sha256"))):
                        raise ValueError("Independent candidate line outside exact source cell.")
                    last=b[3]
                if row.get("joined_literal")!=" ".join(x["literal"] for x in lines).strip():
                    raise ValueError("Independent joined source candidate mismatch.")
