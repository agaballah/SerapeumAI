"""Fixed protected original-PDF selected table reading, no engineering interpretation."""
from __future__ import annotations
import math
import time
import hashlib
import subprocess
from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count,check_render

MAX_OCR_CELLS=256
MAX_OCR_SECONDS=43


def read_table(path,sha,op):
    import numpy as np
    from PIL import Image,ImageOps
    import pypdfium2
    from pypdfium2._helpers.bitmap import PdfPosConv
    from src.infra.adapters.pdfium_page_reader import PdfiumPage
    from src.engine.extractors.pdfium_text_evidence import capture_page_text
    from src.engine.extractors import local_ocr
    from src.application.services.ruled_table_source_review import discover_selected_grid,native_cells,review_cell_readings,deskew_ruled_scan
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
            bm=pg.render(scale=scale,crop=(l,h-B,w-R,t),may_draw_forms=False)
            try:im=bm.to_pil().convert("L").copy()
            finally:bm.close()
            gray=np.asarray(im,dtype=np.uint8).copy();im.close()
            original_sha=hashlib.sha256(gray.tobytes()).hexdigest();deskew=None
            manifest,chunks,_=capture_page_text(PdfiumPage(pg,pypdfium2.raw),sha,n,"table-source",0,16*1024*1024)
            chars=[c for r in chunks for c in r["data"]["raw"]["records"]]
            try:grid=discover_selected_grid(gray)
            except ValueError:
                # Keep a mapped drawing's text coordinate frame exact; only
                # an original scan with no native characters may use shear.
                if manifest.get("status")!="NATIVE_TEXT_CAPTURED" or manifest.get("characters")!=0:raise
                gray,deskew=deskew_ruled_scan(gray)
                grid=discover_selected_grid(gray)
        finally:pg.close()
    grid_receipt={"schema":"pdf-selected-ruled-table/v1","source_sha256":sha,"physical_page":n,
                  "region_user_points":region,"display_crop_points":[l,t,R,B],
                  "pixels_per_display_point":scale,"source_page_bbox":frame,
                  "source_pixels_sha256":original_sha,
                  "analysis_pixels_sha256":hashlib.sha256(gray.tobytes()).hexdigest(),
                  "deskew":deskew,
                  "native_text_manifest":{k:v for k,v in manifest.items() if k not in ("run_id","first_ordinal")},
                  "language":op["language"],"can_govern_truth":False}
    native=None
    if manifest["status"]=="NATIVE_TEXT_CAPTURED" and deskew is None:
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
            im=ImageOps.expand(Image.fromarray(content),border=12,fill=255)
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
        return {**grid_receipt,"status":"TABLE_OCR_REVIEW_ONLY","native":native,"ocr":ocr}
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
    if deskew is None:
        if analysis_sha!=payload["source_pixels_sha256"]:raise ValueError("Unexplained source raster change.")
    else:
        shifts=deskew.get("column_y_shifts") if isinstance(deskew,dict) else None
        if (not isinstance(deskew,dict) or deskew.get("schema")!="scan-ruled-table-row-shear/v1"
                or deskew.get("original_pixels_sha256")!=payload["source_pixels_sha256"]
                or deskew.get("analysis_pixels_sha256")!=analysis_sha
                or deskew.get("lost_source_ink")!=0 or deskew.get("original_y_equals_analysis_y_plus_column_shift") is not True
                or not isinstance(shifts,list) or len(shifts)!=deskew.get("width") or len(shifts)>6000
                or any(type(v) is not int or abs(v)>100 for v in shifts)
                or manifest.get("characters")!=0 or native is not None):
            raise ValueError("Invalid original scan coordinate correction.")
    geometry_signature=None
    for mode,lane in (("native",native),("ocr",ocr),("geometry",grid)):
        if lane is None:continue
        if not isinstance(lane,dict) or lane.get("can_govern_truth") is not False or lane.get("source_pixels_sha256")!=analysis_sha:
            raise ValueError("Table lanes differ from original crop.")
        w,h=lane.get("width"),lane.get("height")
        if (type(w) is not int or type(h) is not int or not 0<w*h<=12_000_000
                or abs(w-(frame[2]-frame[0])*4)>2 or abs(h-(frame[3]-frame[1])*4)>2):
            raise ValueError("Table grid bounds mismatch.")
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
