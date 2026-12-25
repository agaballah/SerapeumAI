"""Extract review-only native strokes from a bounded region of an exact PDF."""
from io import BytesIO
import hashlib

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from src.engine.extractors.pdf_written_anchor import (
    FRAMES, Hold, _box, _contains, capture_written_anchors, measure_from_page,
)
from src.engine.extractors.pdf_vector_evidence import _coords, _encode_item
from src.engine.extractors.pdf_viewport_evidence import read_viewport_declarations

MAX_SOURCE_BYTES = 48 * 1024 * 1024
MAX_PAGE_PATHS = 60_000
MAX_REGION_ITEMS = 2_000
BUDGET_REASONS = {"VECTOR_BUDGET", "DOCUMENT_VECTOR_BUDGET"}


def can_recover_region(meta):
    if not isinstance(meta,dict):
        return False
    vector=meta.get("native_vector_evidence")
    if not isinstance(vector,dict):
        return False
    raw=vector.get("issues")
    if not isinstance(raw,list) or any(not isinstance(item,str) for item in raw):
        return False
    issues=set(raw)
    return vector.get("status") in ("PARTIAL", "HOLD") and bool(issues) and issues <= BUDGET_REASONS


def _overlap(a, b):
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def _rows_in_region(page, bounds):
    """Keep original path/item offsets and all clip ancestors."""
    # get_drawings materializes native geometry; this is an output/scan limit,
    # not a claim that the backend decodes only the region.
    paths = page.get_drawings(extended=True)
    if len(paths) > MAX_PAGE_PATHS:
        raise Hold("PAGE_REGION_SCAN_BUDGET")
    parents = []
    kept = {}
    used = 0

    def keep(order, native):
        nonlocal used
        if order in kept:
            return
        items = native.get("items") or ()
        used += 1 + len(items)
        if used > MAX_REGION_ITEMS:
            raise Hold("REGION_VECTOR_BUDGET")
        kept[order] = {
            "path_order": order, "kind": native["type"], "level": native["level"],
            "items": [_encode_item(item) for item in items],
        }

    for order, path in enumerate(paths, 1):
        level = path.get("level")
        kind = path.get("type")
        if type(level) is not int or not 0 <= level <= len(parents):
            raise Hold("REGION_CLIP_HIERARCHY_UNKNOWN")
        del parents[level:]
        if kind in ("clip","group"):
            parents.append((order,path))
            continue
        if kind not in ("s","fs","f"):
            raise Hold("REGION_PATH_KIND_UNKNOWN")
        if kind == "f":
            continue  # this feature qualifies strokes only, not graphics/fills
        rect = _coords(path["rect"],4)
        if _overlap(bounds,rect):
            for ancestor in parents:
                keep(*ancestor)
            keep(order,path)
    return [kept[i] for i in sorted(kept)], len(paths)


def read_archived_stroke_region(archive, digest, page_no, rectangle):
    """Verify exact bytes, then extract a selected region without altering the PDF."""
    import fitz
    try:
        if type(page_no) is not int or page_no<1:
            raise Hold("EXACT_PAGE_REQUIRED")
        with open(archive,"rb") as src:
            data = src.read(MAX_SOURCE_BYTES+1)
        if len(data)>MAX_SOURCE_BYTES:
            raise Hold("REGION_SOURCE_SIZE_BUDGET")
        if hashlib.sha256(data).hexdigest()!=digest:
            raise Hold("ARCHIVED_BYTES_CHANGED")
        bounds = _box(rectangle)
        with fitz.open(stream=data,filetype="pdf") as doc:
            if page_no>len(doc):
                raise Hold("EXACT_PAGE_REQUIRED")
            page = doc[page_no-1]
            pdf_page = PdfReader(BytesIO(data)).pages[page_no-1]
            anchor = capture_written_anchors(page,pdf_page)
            if anchor["status"]!="CAPTURED":
                raise Hold(anchor.get("reason","REGION_FRAME_UNAVAILABLE"))
            if anchor.get("scaling_restriction"):
                raise Hold("SOURCE_PROHIBITS_SCALING")
            if not all(_contains(anchor["page_box"],p) for p in (bounds[:2],bounds[2:])):
                raise Hold("REGION_OUTSIDE_PAGE")
            if (bounds[2]-bounds[0])*(bounds[3]-bounds[1]) > anchor["page_box"][2]*anchor["page_box"][3]*0.25:
                raise Hold("SELECT_SMALLER_REGION")
            rows,scan_count = _rows_in_region(page,bounds)
            if not rows:
                raise Hold("REGION_HAS_NO_NATIVE_STROKES")
            anchor["labels"] = [label for label in anchor["labels"]
                                if all(_contains(bounds,p) for p in (label["bbox"][:2],label["bbox"][2:]))]
            result = {"status":"REGION_STROKES_CAPTURED","source_sha":digest,"page_no":page_no,
                      "region":list(bounds),"page_paths_scanned":scan_count,
                      "metadata":{"native_vector_evidence":{"status":"CAPTURED","coordinate_frame":FRAMES[1],
                                                           "paths":rows,"scope":"SELECTED_STROKES_ONLY"},
                                  "pdf_written_anchor_evidence":anchor}}
            declared = read_viewport_declarations(pdf_page)
            if declared is not None:
                result["metadata"]["pdf_viewport_evidence"]=declared
            return result
    except Hold as exc:
        return {"status":"HOLD","reason":str(exc)}
    except (AttributeError, OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, OverflowError, PdfReadError):
        return {"status":"HOLD","reason":"REGION_READ_UNAVAILABLE"}


def measure_region(selection, **choices):
    if selection.get("status")!="REGION_STROKES_CAPTURED":
        return selection
    result = measure_from_page(selection["metadata"],source_sha=selection["source_sha"],
                               page_no=selection["page_no"],**choices)
    if result["status"]=="REVIEW_ONLY":
        bounds = selection["region"]
        points = (*result["anchor_points"],*result["measured_points"])
        if not all(bounds[0]<x<bounds[2] and bounds[1]<y<bounds[3] for x,y in points):
            return {"status":"HOLD","reason":"LINE_CROSSES_SELECTED_REGION"}
        result["selected_pdf_region"]=bounds
        result["evidence_scope"]="REGION_STROKES_ONLY"
    return result



def run_region_worker(connection, archive, digest, page_no, rectangle):
    """Compatibility dispatcher; native PDF parsing uses the bounded worker."""
    try:
        from src.infra.services.document_reader_process import execute_document_review
        try:
            result,_,_=execute_document_review(archive,digest,{"kind":"pdf_region","page":page_no,"rectangle":list(rectangle)},timeout=25)
        except (OSError,ValueError,RuntimeError):
            result={"status":"HOLD","reason":"REGION_READER_STOPPED"}
        connection.send(result)
    finally:
        connection.close()
