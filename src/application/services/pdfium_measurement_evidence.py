"""Adapt verified PDFium raw strokes to the existing written-anchor calculator.

The derived review frame is never an original or a fact. Only straight,
unfilled top-level paths in a proved simple page drawing context qualify.
Forms, explicit clipping and nonstandard page frames remain on HOLD here.
"""
import math
import json

from pypdf import PdfReader
from src.application.services.pdfium_raw_vector_review import read_page
from src.application.services.pdfium_path_coordinates import project_verified_page
from src.engine.extractors.pdf_written_anchor import (
    DIMENSION, MAX_LABELS, MAX_WORDS, NTS, NO_SCALING, NO_SCALE, Hold, _box, _contains)
from src.engine.extractors.pdf_viewport_evidence import read_viewport_declarations
from src.infra.persistence.original_archive import resolve_archive, sha256_file

FRAME = "pdfium_unrotated_crop_relative_points"


def build_review_metadata(db, file_version_id, page_no):
    """Read exact version/manifest; produce source-linked selected-line input."""
    from src.application.services.file_inspector_presentation import resolve_inspector_version

    version = resolve_inspector_version(db,file_version_id=file_version_id)
    archive = resolve_archive(db.root_dir,version["sha256"],version["archive_relpath"])
    from src.application.services.pdf_scale_policy import require_scale_policy
    require_scale_policy(db,version,archive,page_no,backend="pdfium")
    review = read_page(db,file_version_id,page_no)
    if review["status"] != "RAW_VECTOR_CAPTURED":
        raise Hold(review["reason"])
    pg=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                  (file_version_id,page_no)).fetchone()
    source_meta=json.loads(pg[0]) if pg else {}
    if source_meta.get("composition")!="vector" or source_meta.get("evidence_quality")!="NATIVE":
        raise Hold("NATIVE_VECTOR_PAGE_REQUIRED")
    from src.infra.services.document_reader_process import execute_document_review
    try:source,_,_=execute_document_review(archive,version["sha256"],{"kind":"pdf_measurement_frame","page":page_no})
    except (OSError,ValueError,RuntimeError,KeyError) as exc:raise Hold(str(exc)) from exc
    recaptured=source["vector_manifest"]
    if any(recaptured.get(k)!=review["manifest"].get(k) for k in ("schema","source_sha256","page_no","backend","status","counts","chunks","chunk_set_sha256","bytes")):
        raise Hold("NATIVE_VECTOR_ORIGINAL_RECAPTURE_DIFFERS")
    # Known source prohibition, clipping and OCR-origin holds take precedence.
    # Incidental partial status never waives unknown rendered labels or policy.
    all_pages=[json.loads(r[0]) for r in db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=?",(file_version_id,))]
    if any(meta.get("ocr_candidates") or meta.get("native_annotation_hold") or meta.get("pdf_outlined_dimension_review",{}).get("status") not in (None,"NO_QUALIFIED_OUTLINED_SHAFT")
        or meta.get("pdfium_raw_text_manifest",{}).get("unresolved_native_characters") or meta.get("pdfium_raw_text_manifest",{}).get("status")=="HOLD" for meta in all_pages):
        raise Hold("SOURCE_SCALE_POLICY_UNVERIFIED")
    frame=source["frame"];crop=frame["crop_pdf_space"];rotation=frame["rotation_degrees"]
    w,h=frame["page_box"][2:]
    projected=project_verified_page(review)
    if projected["status"]!="PROJECTED_SOURCE_PATHS":
        raise Hold(projected["reason"])
    frame_record=projected["page_frame"]
    expected=(h,w) if rotation in (90,270) else (w,h)
    if frame_record["rotation"]!=rotation or any(
            not math.isclose(a,b,abs_tol=.01) for a,b in zip(frame_record["size"],expected)
    ) or any(not math.isclose(a,b,abs_tol=.01) for a,b in zip(frame_record["box"],crop)):
        raise Hold("PAGE_FRAME_MISMATCH")
    out=[]
    for path in projected["paths"]:
        loc=path["source_occurrence"]
        if "/" in loc or not path["stroke"] or path["fill_mode"]!=0 or path["exposed_clip_paths"]>0:
            continue
        seg=path["points"]
        # Preserve the existing measurement gates: only one unfilled,
        # top-level straight stroke, no clip or form measurement promotion.
        if (len(seg)!=2 or [s[0] for s in seg]!=[0,1]
                or [s[1] for s in seg]!=[2,0] or any(s[4] for s in seg)):
            continue
        points=[(x-crop[0],crop[3]-y) for _,_,x,y,_ in seg]
        if not all(_contains((0,0,w,h),p) for p in points):
            continue
        if not all(math.isfinite(z) for p in points for z in p):
            raise Hold("NONFINITE_VECTOR_COORDINATE")
        out.append({"path_order":len(out)+1,"kind":"s","level":0,
                    "items":[["l",*points]],"source_occurrence":loc})
    if sha256_file(archive) != version["sha256"]:
        raise Hold("ARCHIVED_BYTES_CHANGED")
    if not out or not frame["labels"]:
        raise Hold("NO_SIMPLE_SOURCE_STROKES_OR_EXPLICIT_METRIC_DIMENSION")
    result={"pdf_written_anchor_evidence":frame,
            "native_vector_evidence":{"status":"CAPTURED","coordinate_frame":FRAME,
                         "paths":out,"use":"SOURCE_REVIEW_ONLY",
                         "source_manifest_sha256":review["manifest"]["chunk_set_sha256"]}}
    viewports=source["viewports"]
    if viewports is not None:
        result["pdf_viewport_evidence"]=viewports
    return result


def recapture_vector_manifest(archive,source_sha,page_no,*,include_text=False):
    """Source-only complete native vector digest; no scale or geometry claim."""
    import pypdfium2
    from types import SimpleNamespace
    from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count
    from src.engine.extractors.pdfium_vector_evidence import capture_page,MAX_PAGE_BYTES
    check_source_size(archive)
    with pypdfium2.PdfDocument(archive) as doc:
        if not 1<=page_no<=check_page_count(len(doc)):raise Hold("EXACT_PAGE_NOT_AVAILABLE")
        p=doc[page_no-1]
        try:
            manifest,_,_=capture_page(SimpleNamespace(_page=p),source_sha,page_no,"source-recheck",0,MAX_PAGE_BYTES)
            text_manifest=None
            if include_text:
                from src.engine.extractors.pdfium_text_evidence import capture_page_text,MAX_PAGE_BYTES as TEXT_BYTES
                text_manifest,_,_=capture_page_text(SimpleNamespace(_page=p,rotation=p.get_rotation()),source_sha,page_no,"source-recheck",0,TEXT_BYTES)
        finally:p.close()
    if manifest.get("status")!="RAW_VECTOR_CAPTURED" or sha256_file(archive)!=source_sha:raise Hold("NATIVE_VECTOR_ORIGINAL_RECAPTURE_FAILED")
    return {"source_sha":source_sha,"page_no":page_no,"vector_manifest":manifest,**({"text_manifest":text_manifest} if include_text else {})}


def native_measurement_frame(archive,source_sha,page_no):
    """Fixed source-only frame/labels/viewports for stored vector projection."""
    import pypdfium2
    from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count
    check_source_size(archive)
    reader = PdfReader(archive)
    if not 1<=page_no<=check_page_count(len(reader.pages)):raise Hold("EXACT_PAGE_NOT_AVAILABLE")
    page = reader.pages[page_no-1]
    from src.engine.extractors.pdf_drawing_markers import source_text_origin
    if source_text_origin(page)=="PDF_PRODUCER_REPORTS_OCR":
        raise Hold("SOURCE_TEXT_ORIGIN_OCR_UNVERIFIED")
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
    frame={"schema":"pdf-written-anchor/v1","coordinate_frame":FRAME,
           "status":"CAPTURED","page_box":[0,0,w,h],
           "pdf_to_unrotated":[1,0,0,-1,-crop[0],crop[3]],
           "crop_pdf_space":list(crop),"rotation_degrees":rotation,
           "labels":[],"nts_regions":[],"scaling_restriction":None}
    with pypdfium2.PdfDocument(archive) as doc:
        p=doc[page_no-1]
        try:
            # Same bounded decoder, independently reopened from the protected
            # archived original. The chunk digest excludes run-specific IDs.
            from types import SimpleNamespace
            from src.engine.extractors.pdfium_vector_evidence import capture_page,MAX_PAGE_BYTES
            manifest,_,_=capture_page(SimpleNamespace(_page=p),source_sha,page_no,"source-recheck",0,MAX_PAGE_BYTES)
            if manifest.get("status")!="RAW_VECTOR_CAPTURED":raise Hold(manifest.get("reason","NATIVE_VECTOR_ORIGINAL_RECAPTURE_FAILED"))
            text=p.get_textpage()
            try:
                all_text=text.get_text_range()
                independent=page.extract_text() or ""
                # Global scale prohibitions may never be silently bypassed.
                match=NO_SCALING.search(all_text) or NO_SCALING.search(independent) or NO_SCALE.search(all_text) or NO_SCALE.search(independent)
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
    if sha256_file(archive)!=source_sha:raise Hold("ARCHIVED_BYTES_CHANGED")
    return {"source_sha":source_sha,"page_no":page_no,"frame":frame,"viewports":read_viewport_declarations(page),"vector_manifest":manifest}


def render_review_image(archive,page_no):
    """Exact detached measurement preview via the shared bounded worker."""
    from src.infra.services.document_reader_process import execute_document_review
    from PIL import Image
    _,pixels,raw=execute_document_review(archive,sha256_file(archive),{"kind":"pdf_render","page":page_no,
        "backend":"pdfium","zoom":1,"with_frame":False,"review":True})
    return Image.frombytes("RGB",(pixels["width"],pixels["height"]),raw)
