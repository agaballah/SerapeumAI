"""Read current raster OCR observations without promoting alternate text to facts."""
import json
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from src.application.services.engineering_boq_workflow import _source
from src.infra.persistence.original_archive import sha256_file

COMMAND = re.compile(r'^\s*(?:review|find|show)\s+OCR(?:\s+(?:reading|readings|text))?\s+"([^"\r\n]{1,120})"\s+in\s+"([^"\r\n]+\.(?:png|jpe?g|bmp|tiff?|webp|pdf))"\s*\.?\s*$', re.I)


def _norm(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _words(data, width, height):
    out = []
    rows = data.get("words", [])
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError("OCR region budget exceeded.")
    for w in rows:
        box = w.get("bbox_px")
        if (not isinstance(box, list) or len(box) != 4 or
                not all(type(v) in (int, float) and math.isfinite(v) for v in box) or
                not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height)):
            raise ValueError("Invalid stored source-pixel OCR region.")
        if isinstance(w.get("text"), str) and w["text"].strip():
            out.append(w)
    return out


def _reviewable_image_pass(p,width,height,expected_rgb=None):
    """A localized source reader is already stored but uses its own status."""
    if p.get("status")=="UNVERIFIED":
        return True
    if not (p.get("status")=="OCR_CANDIDATES_UNVERIFIED" and
            p.get("schema")=="localized-line-ocr/v1" and
            p.get("strategy")=="SOURCE_LOCALIZED_LINES"):
        return False
    if (p.get("authority")!="OCR_REVIEW_ONLY" or
        p.get("coordinate_space")!="original_image_pixels_top_left" or
        (p.get("width"),p.get("height"))!=(width,height) or
        not re.fullmatch(r"[0-9a-f]{64}",str(p.get("rgb_pixel_sha256"))) or
        (expected_rgb is not None and p["rgb_pixel_sha256"]!=expected_rgb)):
        raise ValueError("Localized OCR source coordinate identity mismatch.")
    return True


def _box(words):
    return [min(w["bbox_px"][0] for w in words), min(w["bbox_px"][1] for w in words),
            max(w["bbox_px"][2] for w in words), max(w["bbox_px"][3] for w in words)]


def _overlap(a,b):
    return max(0, min(a[2], b[2])-max(a[0],b[0])) * max(0,min(a[3],b[3])-max(a[1],b[1]))


def _observed_at(words, box):
    # Require the actual word center to lie in the selected original region.
    return [w for w in words if box[0] <= (w["bbox_px"][0]+w["bbox_px"][2])/2 <= box[2]
            and box[1] <= (w["bbox_px"][1]+w["bbox_px"][3])/2 <= box[3]]


def _matches(words, phrase):
    lines = defaultdict(list)
    for index,w in enumerate(words):
        # Localized review supplies source regions instead of Tesseract line
        # identifiers. Never concatenate unrelated drawing labels into a phrase.
        if w.get("region_id") is not None:
            key=("region",w["region_id"])
        elif w.get("line") is not None:
            key=("line",w.get("block"),w.get("paragraph"),w["line"])
        else:
            key=("single",index)
        lines[key].append(w)
    for line in lines.values():
        # Keep recognized reading order, do not concatenate different OCR lines.
        for start in range(len(line)):
            for end in range(start+1,min(len(line),start+12)+1):
                selected=line[start:end]
                value=" ".join(w["text"] for w in selected)
                if _norm(value) == phrase:
                    yield selected
                if len(_norm(value)) > len(phrase)+8:
                    break


def review_raster_text(db, project_id, name, phrase):
    if db.project_id != project_id or not _norm(phrase) or len(phrase)>120:
        raise ValueError("Exact active project and search phrase required.")
    row,archive=_source(db,project_id,name,Path(name).suffix.lower().lstrip("."),allow_partial_pdf_review=True)
    pages=db.execute("SELECT page_no,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no LIMIT 101",
                     (row["file_version_id"],)).fetchall()
    if len(pages)>100:raise ValueError("Select a smaller raster document for review.")
    hits=[]
    for page in pages:
        meta=json.loads(page["metadata_json"])
        is_pdf=Path(name).suffix.lower()==".pdf"
        primary=meta.get("ocr_regions") or {}
        candidate=meta.get("ocr_candidates") or {}
        if is_pdf:
            frame=meta.get("pdf_independent_ocr_render")
            if not frame:continue  # no verified presentation canvas for stored PDF review
            width,height=frame.get("width"),frame.get("height")
            pixel_hash=frame.get("rgb_pixel_sha256")
            if (frame.get("source_sha256")!=row["sha256"] or frame.get("physical_page_no")!=page["page_no"]
                or frame.get("coordinate_space")!="rendered_page_pixels_top_left"
                or type(width)!=int or type(height)!=int or not (width>0 and height>0 and width*height<=48_000_000)
                or type(frame.get("render_dpi"))!=int or not 1<=frame["render_dpi"]<=300
                or not isinstance(pixel_hash,str) or not re.fullmatch(r"[0-9a-f]{64}",pixel_hash)):
                raise ValueError("PDF review render identity mismatch.")
            passes=[]
            # Primary and supplemental lanes must share the recorded raster frame.
            if primary.get("words") and primary.get("width")==width and primary.get("height")==height and primary.get("render_dpi")==frame.get("render_dpi") and primary.get("page_rotation")==frame.get("page_rotation_degrees") and primary.get("pdf_page_rect_points")==frame.get("page_rect_points"):
                passes.append(("PRIMARY",_words(primary,width,height)))
            coordinate="rendered_page_pixels_top_left"
        else:
            if meta.get("source_type")!="image":continue
            width,height=meta["width"],meta["height"]
            passes=[("PRIMARY",_words(primary,width,height))]
            source_receipt=meta.get("raster_source_receipt") or {}
            canvas_receipt=meta.get("ocr_canvas_receipt") or {}
            image_rgb_hash=canvas_receipt.get("rgb_pixel_sha256") or (
                source_receipt.get("decoded_pixel_sha256") if source_receipt.get("decoded_mode")=="RGB" else None)
            coordinate="original_image_pixels_top_left"
        if candidate.get("status")=="OCR_CANDIDATES_UNVERIFIED":
            if candidate.get("coordinate_space")!=coordinate or candidate.get("width")!=width or candidate.get("height")!=height:
                raise ValueError("OCR source coordinate identity mismatch.")
            declared=candidate.get("passes",[])
            if len(declared)>20:raise ValueError("OCR pass budget exceeded.")
            for index,p in enumerate(declared):
                if (p.get("status")=="UNVERIFIED" if is_pdf else _reviewable_image_pass(p,width,height,image_rgb_hash)):
                    if is_pdf:
                        if p.get("strategy") not in ("PDF_VECTOR_FULL_PAGE_TESSERACT","INDEPENDENT_RAPIDOCR"):continue
                        if p.get("authority")!="OCR_REVIEW_ONLY" or p.get("width")!=width or p.get("height")!=height or p.get("rgb_pixel_sha256")!=pixel_hash:
                            raise ValueError("PDF OCR pass render identity mismatch.")
                    passes.append((f"{p.get('strategy','WHOLE_IMAGE')} pass {index+1} angle {p.get('angle_degrees')} PSM {p.get('psm')}",_words(p,width,height)))
        for label,words in passes:
            for selected in _matches(words,_norm(phrase)):
                box=_box(selected)
                # Consolidate overlapping observations, never vote away differences.
                if any(h["page_no"]==page["page_no"] and _overlap(h["bbox_px"],box)>=0.5*min(
                    (h["bbox_px"][2]-h["bbox_px"][0])*(h["bbox_px"][3]-h["bbox_px"][1]),
                    (box[2]-box[0])*(box[3]-box[1])) for h in hits):
                    continue
                if len(hits)>=30:raise ValueError("More than 30 regions match; narrow the phrase.")
                readings=[]
                for pass_label,pass_words in passes:
                    observed=_observed_at(pass_words,box)
                    readings.append({"pass":pass_label,"text":" ".join(w["text"] for w in observed),
                                     "words":[{"text":w["text"],"bbox_px":w["bbox_px"]} for w in observed]})
                hits.append({"page_no":page["page_no"],"bbox_px":box,"matched_pass":label,
                             "matched_text":" ".join(w["text"] for w in selected),"readings":readings,
                             "status":"OCR_REVIEW_ONLY","coordinate_space":coordinate,
                             **({"render_dpi":frame["render_dpi"],"render_rgb_sha256":pixel_hash,
                                 "render_width":width,"render_height":height} if is_pdf else {})})
    if sha256_file(archive)!=row["sha256"]:
        raise ValueError("Archived source changed during review.")
    # Recheck exact latest source identity after reading.
    latest,_=_source(db,project_id,name,Path(name).suffix.lower().lstrip("."),allow_partial_pdf_review=True)
    if latest["file_version_id"]!=row["file_version_id"]:
        raise ValueError("Current source changed during review.")
    return {"status":"OCR_REVIEW_ONLY","source_path":row["source_path"],"file_version_id":row["file_version_id"],
            "source_sha256":row["sha256"],"hits":hits,"can_govern_truth":False,"quantity_approved":False}


def answer_raster_review_command(db,project_id,query):
    match=COMMAND.fullmatch(query)
    if not match:return None
    try:
        report=review_raster_text(db,project_id,match[2],match[1])
    except (ValueError,OSError,KeyError,TypeError) as exc:
        return {"answer":f"OCR source review held: {exc}","mode":"refused","citations":[],"supporting_only":True}
    lines=["Unverified OCR readings only. Inspect the original source before using any reading."]
    citations=[]
    for hit in report["hits"]:
        is_pdf=hit["coordinate_space"]=="rendered_page_pixels_top_left"
        location=(f"PDF page {hit['page_no']} rendered pixels {hit['bbox_px']} at {hit['render_dpi']} dpi"
                  if is_pdf else f"Image frame {hit['page_no']} pixels {hit['bbox_px']}")
        lines.append(f"{location}: {hit['matched_text']} ({hit['matched_pass']})")
        for r in hit["readings"]:
            if r["text"] or r["pass"]=="PRIMARY":
                lines.append(f"  {r['pass']}: {r['text'] or 'No reading'}")
        citations.append({"source_path":report["source_path"],"file_version_id":report["file_version_id"],
                          "location":location,"source_type":"pdf_ocr_unverified" if is_pdf else "image_ocr_unverified","authority":"support_only"})
    if not report["hits"]:lines.append("No exact matching observation in the stored passes. This does not prove the source lacks the text.")
    return {"answer":"\n".join(lines),"mode":"answered" if citations else "refused","citations":citations,
            "supporting_only":True,"compliance_status":"OCR_REVIEW_ONLY","raster_observation_review":report}
