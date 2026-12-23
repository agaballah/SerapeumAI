"""Native drawing text observations; never infer a view boundary or approve a scale."""
import math
import re

from src.engine.extractors.pdf_written_anchor import _box, _contains, MAX_WORDS, NTS, NO_SCALE, NO_SCALING

MAX_MARKERS = 256
PATTERNS = (
    ("SCALE_RESTRICTION", NO_SCALING),
    ("NO_SCALE_DECLARATION", NO_SCALE),
    ("NOT_TO_SCALE", NTS),
    ("SCALE_RATIO", re.compile(r"(?<![\w.:])1[ \t]*:[ \t]*[1-9]\d{0,4}(?:\.\d+)?(?![\w.:])")),
    ("SCALE_EXPRESSION", re.compile(r'(?<![\w.])(?:\d+[ \t]+)?(?:\d+/\d+|\d+(?:\.\d+)?)[ \t]*(?:"|″|mm|cm|m)[ \t]*=[ \t]*\d+(?:\.\d+)?[ \t]*(?:[\'′"″]|mm|cm|m)(?:[ \t]*-[ \t]*\d+[ \t]*["″])?', re.I)),
    ("TITLE_BLOCK_LABEL", re.compile(r"\b(?:DRAWING[ \t]+(?:TITLE|NO\.?|NUMBER)|SHEET[ \t]+(?:TITLE|NO\.?|NUMBER)|PROJECT[ \t]+(?:TITLE|NAME)|REVISION|SCALE)\b", re.I)),
    ("VIEW_LABEL_CANDIDATE", re.compile(r"\b(?:FLOOR[ \t]+PLAN|SITE[ \t]+PLAN|ROOF[ \t]+PLAN|REFLECTED[ \t]+CEILING[ \t]+PLAN|PLAN|SECTION|ELEVATION|DETAIL|PROFILE)\b", re.I)),
)


def capture_pdfium_drawing_markers(page, raw, pdf_page, source_sha, page_no):
    """Capture located native tokens, including repeated occurrences.

    Phrase hits are candidates, not semantic classifications (e.g. 'section'
    can also be a note). No proximity-based assignment of scale to a view.
    """
    result = {"schema":"pdf-drawing-markers/v1", "source_sha":source_sha,
              "page_no":page_no,"coordinate_frame":"pdfium_unrotated_crop_relative_points",
              "use":"SOURCE_REVIEW_ONLY","status":"HOLD","markers":[]}
    try:
        crop,media=_box(pdf_page.cropbox),_box(pdf_page.mediabox)
        w,h=crop[2]-crop[0],crop[3]-crop[1]
        rot=int(pdf_page.rotation)%360
        expected=(h,w) if rot in (90,270) else (w,h)
        if (float(pdf_page.get("/UserUnit",1))!=1 or rot not in (0,90,180,270)
                or not all(_contains(media,p) for p in (crop[:2],crop[2:]))
                or page.get_rotation()!=rot
                or any(not math.isclose(a,b,abs_tol=.01) for a,b in zip(page.get_size(),expected))
                or any(not math.isclose(a,b,abs_tol=.01) for a,b in zip(page.get_bbox(),crop))):
            return {**result,"reason":"NATIVE_PAGE_FRAME_UNVERIFIED"}
        text=page.get_textpage()
        try:
            count=text.count_chars()
            if not 0<=count<=MAX_WORDS*16:
                return {**result,"reason":"NATIVE_CHAR_BUDGET"}
            chars="".join(chr(raw.FPDFText_GetUnicode(text.raw,i)) for i in range(count))
            result.update(status="CAPTURED",page_box=[0,0,w,h],rotation_degrees=rot)
            matches=sorted(((m.start(),m.end(),kind,m[0]) for kind,p in PATTERNS for m in p.finditer(chars)),
                           key=lambda m:(m[0],m[1],m[2]))
            for start,end,kind,literal in matches:
                if len(result["markers"])>=MAX_MARKERS:
                    return {**result,"status":"PARTIAL","reason":"NATIVE_MARKER_BUDGET"}
                boxes=[]
                for i in range(start,end):
                    if chars[i].isspace(): continue
                    l,b,r,t=text.get_charbox(i)
                    if not all(math.isfinite(z) for z in (l,b,r,t)) or l==r or b==t:
                        boxes=[];break
                    boxes.append(_box((l-crop[0],crop[3]-t,r-crop[0],crop[3]-b)))
                if not boxes:
                    result.update(status="PARTIAL",reason="NATIVE_MARKER_POSITION_UNAVAILABLE")
                    continue
                bbox=[min(x[0] for x in boxes),min(x[1] for x in boxes),max(x[2] for x in boxes),max(x[3] for x in boxes)]
                if not all(_contains((0,0,w,h),p) for p in (bbox[:2],bbox[2:])):
                    result.update(status="PARTIAL",reason="NATIVE_MARKER_OUTSIDE_CROP")
                    continue
                result["markers"].append({"kind":kind,"literal":literal,"source_char_range":[start,end],"bbox":bbox})
        finally:
            text.close()
    except (AttributeError,TypeError,ValueError,RuntimeError,OverflowError,KeyError):
        return {**result,"status":"HOLD","reason":"NATIVE_MARKER_READ_FAILED"}
    return result
