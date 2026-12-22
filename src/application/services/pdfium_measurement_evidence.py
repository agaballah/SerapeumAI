"""Adapt verified PDFium raw strokes to the existing written-anchor calculator.

The derived review frame is never an original or a fact. Only straight,
unfilled top-level paths in a proved simple page drawing context qualify.
Forms, explicit clipping and nonstandard page frames remain on HOLD here.
"""
import math
import json

from pypdf import PdfReader
from src.application.services.pdfium_raw_vector_review import read_page
from src.engine.extractors.pdf_written_anchor import (
    DIMENSION, MAX_LABELS, MAX_WORDS, NTS, NO_SCALING, Hold, _box, _contains)
from src.engine.extractors.pdf_viewport_evidence import read_viewport_declarations
from src.infra.persistence.original_archive import resolve_archive, sha256_file

FRAME = "pdfium_unrotated_crop_relative_points"


def build_review_metadata(db, file_version_id, page_no):
    """Read exact version/manifest; produce source-linked selected-line input."""
    import pypdfium2
    from src.application.services.file_inspector_presentation import resolve_inspector_version

    review = read_page(db,file_version_id,page_no)
    if review["status"] != "RAW_VECTOR_CAPTURED":
        raise Hold(review["reason"])
    pg=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                  (file_version_id,page_no)).fetchone()
    source_meta=json.loads(pg[0]) if pg else {}
    if source_meta.get("composition")!="vector" or source_meta.get("evidence_quality")!="NATIVE":
        raise Hold("NATIVE_VECTOR_PAGE_REQUIRED")
    version = resolve_inspector_version(db,file_version_id=file_version_id)
    archive = resolve_archive(db.root_dir,version["sha256"],version["archive_relpath"])
    if sha256_file(archive) != version["sha256"]:
        raise Hold("ARCHIVED_BYTES_CHANGED")
    reader = PdfReader(archive)
    page = reader.pages[page_no-1]
    if float(page.get("/UserUnit",1)) != 1:
        raise Hold("NON_DEFAULT_USER_UNIT")
    crop,media = _box(page.cropbox),_box(page.mediabox)
    if not all(_contains(media,v) for v in (crop[:2],crop[2:])):
        raise Hold("CROP_OUTSIDE_MEDIA")
    w,h = crop[2]-crop[0],crop[3]-crop[1]
    rotation = int(page.rotation)%360
    if rotation not in (0,90,180,270):
        raise Hold("ROTATION_MISMATCH")
    # Independent source operator constraint: do not infer that the PDFium
    # negative clip count means there is no clip. An explicit clipping
    # operation in this simple page context disqualifies the measurement.
    contents = page.get_contents()
    if contents is not None and any(op in (b"W",b"W*") for _,op in contents.operations):
        raise Hold("SOURCE_CLIPPING_REQUIRES_REVIEW")
    paths,segments = {},{}
    frame_record = None
    for ch in review["chunks"]:
        for row in ch["records"]:
            loc=row["occurrence"];kind=row["kind"]
            if kind=="page_frame":
                if frame_record is not None:
                    raise Hold("DUPLICATE_PAGE_FRAME")
                frame_record=row
            elif kind=="path":
                if loc in paths:
                    raise Hold("DUPLICATE_PATH_ID")
                paths[loc]=row
            elif kind=="path_segments":
                segments.setdefault(loc,[]).extend(row["segments"])
    expected=(h,w) if rotation in (90,270) else (w,h)
    if not frame_record or frame_record["rotation"]!=rotation or any(
            not math.isclose(a,b,abs_tol=.01) for a,b in zip(frame_record["size"],expected)
    ) or any(not math.isclose(a,b,abs_tol=.01) for a,b in zip(frame_record["box"],crop)):
        raise Hold("PAGE_FRAME_MISMATCH")
    out=[]
    for loc,path in paths.items():
        if "/" in loc or not path["stroke"] or path["fill_mode"]!=0 or path["clip_paths"]>0:
            continue
        seg=segments.get(loc,[])
        # Only single independent straight strokes; no closed loops, arcs,
        # merged polylines, or derived geometry treated as source.
        if (path["segment_count"]!=2 or len(seg)!=2 or [s[0] for s in seg]!=[0,1]
                or [s[1] for s in seg]!=[2,0] or any(s[4] for s in seg)):
            continue
        a,b,c,d,e,f=path["matrix"]
        points=[(a*x+c*y+e-crop[0], crop[3]-(b*x+d*y+f)) for _,_,x,y,_ in seg]
        if not all(_contains((0,0,w,h),p) for p in points):
            continue
        if not all(math.isfinite(z) for p in points for z in p):
            raise Hold("NONFINITE_VECTOR_COORDINATE")
        out.append({"path_order":len(out)+1,"kind":"s","level":0,
                    "items":[["l",*points]],"source_occurrence":loc})
    frame={"schema":"pdf-written-anchor/v1","coordinate_frame":FRAME,
           "status":"CAPTURED","page_box":[0,0,w,h],
           "pdf_to_unrotated":[1,0,0,-1,-crop[0],crop[3]],
           "crop_pdf_space":list(crop),"rotation_degrees":rotation,
           "labels":[],"nts_regions":[],"scaling_restriction":None}
    with pypdfium2.PdfDocument(archive) as doc:
        # Drawing-set title/general notes can prohibit scaling on a different
        # sheet. Inspect the same archived document, not only the selected page.
        # A source policy that cannot be checked is not permission to scale.
        if len(doc)!=len(reader.pages) or len(doc)>1000:
            raise Hold("SOURCE_SCALE_POLICY_UNVERIFIED")
        checked_chars=0
        for index in range(len(doc)):
            if index==page_no-1:
                continue
            other=doc[index]
            try:
                tp=other.get_textpage()
                try:
                    native=tp.get_text_range()
                finally:
                    tp.close()
                independent=reader.pages[index].extract_text() or ""
                checked_chars+=len(native)+len(independent)
                if checked_chars>2_000_000:
                    raise Hold("SOURCE_SCALE_POLICY_UNVERIFIED")
                if NO_SCALING.search(native) or NO_SCALING.search(independent):
                    raise Hold("SOURCE_PROHIBITS_SCALING")
                # A raster-only/mixed page can carry an unread restriction.
                state=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                                 (file_version_id,index+1)).fetchone()
                other_meta=json.loads(state[0]) if state else {}
                if other_meta.get("composition") not in ("vector","empty") or other_meta.get("evidence_quality") not in ("NATIVE","EMPTY"):
                    raise Hold("SOURCE_SCALE_POLICY_UNVERIFIED")
            finally:
                other.close()
        p=doc[page_no-1]
        try:
            text=p.get_textpage()
            try:
                all_text=text.get_text_range()
                independent=page.extract_text() or ""
                # Global scale prohibitions may never be silently bypassed.
                match=NO_SCALING.search(all_text) or NO_SCALING.search(independent)
                if match:
                    frame["scaling_restriction"]=match.group(0)
                n=text.count_rects()
                if n<0 or n>MAX_WORDS:
                    raise Hold("NATIVE_TEXT_REGION_BUDGET")
                for i in range(n):
                    l,b,r,t=text.get_rect(i)
                    literal=text.get_text_bounded(l,b,r,t).strip()
                    if not (DIMENSION.fullmatch(literal) or NTS.search(literal)):
                        continue
                    bounds=list(_box((l-crop[0],crop[3]-t,r-crop[0],crop[3]-b)))
                    if not all(_contains((0,0,w,h),v) for v in (bounds[:2],bounds[2:])):
                        continue
                    if NTS.search(literal):
                        frame["nts_regions"].append(bounds)
                    elif len(frame["labels"])>=MAX_LABELS:
                        raise Hold("NATIVE_LABEL_BUDGET")
                    else:
                        frame["labels"].append({"label_index":len(frame["labels"])+1,
                                                "literal":literal,"bbox":bounds,
                                                "source_text_region":i})
                if (NTS.search(all_text) or NTS.search(independent)) and not frame["nts_regions"]:
                    raise Hold("NTS_REGION_UNLOCATABLE")
            finally:
                text.close()
        finally:
            p.close()
    if sha256_file(archive) != version["sha256"]:
        raise Hold("ARCHIVED_BYTES_CHANGED")
    if not out or not frame["labels"]:
        raise Hold("NO_SIMPLE_SOURCE_STROKES_OR_EXPLICIT_METRIC_DIMENSION")
    result={"pdf_written_anchor_evidence":frame,
            "native_vector_evidence":{"status":"CAPTURED","coordinate_frame":FRAME,
                         "paths":out,"use":"SOURCE_REVIEW_ONLY",
                         "source_manifest_sha256":review["manifest"]["chunk_set_sha256"]}}
    viewports=read_viewport_declarations(page)
    if viewports is not None:
        result["pdf_viewport_evidence"]=viewports
    return result


def render_review_image(archive,page_no):
    """Detached CPU render of the same PDFium page within a bounded canvas."""
    import pypdfium2
    with pypdfium2.PdfDocument(archive) as doc:
        page=doc[page_no-1]
        try:
            w,h=page.get_size()
            if not w>0 or not h>0:
                raise Hold("INVALID_PREVIEW_FRAME")
            bitmap=page.render(scale=min(1620/w,1380/h,4))
            try:
                return bitmap.to_pil().convert("RGB").copy()
            finally:
                bitmap.close()
        finally:
            page.close()
