"""Native drawing text observations; never infer a view boundary or approve a scale."""
import math
import re

from src.engine.extractors.pdf_written_anchor import _box, _contains, MAX_WORDS, NTS, NO_SCALE, NO_SCALING

MAX_MARKERS = 256
# Native drawing fonts commonly encode prime marks as curly punctuation.
# Keep exact source literals; never normalize a dubious foot/inch mark.
_SCALE_NUMBER = r"(?:[0-9]+[ \t]+)?(?:[0-9]+/[0-9]+|[0-9]*(?:¼|½|¾|⅛|⅜|⅝|⅞)|[0-9]+(?:\.[0-9]+)?)"
_SCALE_FEET = "['′’‘]"
_SCALE_INCH = r"(?:''|[\"″“”])"
_SCALE_UNIT = rf"(?:{_SCALE_INCH}|{_SCALE_FEET}|mm|cm|m)"
SCALE_RATIO = re.compile(r"(?<![\w.:])1[ \t]*:[ \t]*[1-9]\d{0,4}(?:\.\d+)?(?![\w.:])")
SCALE_EXPRESSION = re.compile(rf"(?<![\w.]){_SCALE_NUMBER}[ \t]*(?:{_SCALE_INCH}|mm|cm|m)[ \t]*=[ \t]*{_SCALE_NUMBER}[ \t]*{_SCALE_UNIT}(?:[ \t]*-[ \t]*{_SCALE_NUMBER}[ \t]*{_SCALE_INCH})?",re.I)


def scale_text_context(chars,start):
    """Only directly authored prefixes, no proximity/viewport assignment."""
    prefix=re.split(r"[\r\n]",chars[:start])[-1].strip()
    if re.fullmatch(r"(?:SCALE\s*:\s*)?(?:HOR(?:IZ)?|HORIZONTAL)\.?:?",prefix,re.I):
        return "HORIZONTAL_AXIS_DECLARED"
    if re.fullmatch(r"(?:SCALE\s*:\s*)?(?:VERT|VERTICAL)\.?:?",prefix,re.I):
        return "VERTICAL_AXIS_DECLARED"
    if re.fullmatch(r"SCALE\s*:?",prefix,re.I):return "SCALE_LABEL_DECLARED"
    return "UNSCOPED_SOURCE_EXPRESSION"


def source_text_origin(pdf_page):
    """Producer metadata is a flag, not proof of native text fidelity."""
    try:
        producer=str(getattr(pdf_page.pdf.metadata,"producer","") or "")
    except (AttributeError,TypeError,ValueError):
        producer=""
    if "paper capture" in producer.casefold():
        return "PDF_PRODUCER_REPORTS_OCR"
    return "EMBEDDED_TEXT_ORIGIN_UNVERIFIED"


PATTERNS = (
    ("SCALE_RESTRICTION", NO_SCALING),
    ("NO_SCALE_DECLARATION", NO_SCALE),
    ("NOT_TO_SCALE", NTS),
    ("SCALE_RATIO", SCALE_RATIO),
    ("SCALE_EXPRESSION", SCALE_EXPRESSION),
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
            result.update(status="CAPTURED",page_box=[0,0,w,h],rotation_degrees=rot,source_text_origin=source_text_origin(pdf_page))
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
                record={"kind":kind,"literal":literal,"source_char_range":[start,end],"bbox":bbox}
                if kind in ("SCALE_RATIO","SCALE_EXPRESSION"):
                    record["source_text_context"]=scale_text_context(chars,start)
                    record["view_association"]="UNVERIFIED"
                    record["can_govern_scale"]=False
                result["markers"].append(record)
        finally:
            text.close()
    except (AttributeError,TypeError,ValueError,RuntimeError,OverflowError,KeyError):
        return {**result,"status":"HOLD","reason":"NATIVE_MARKER_READ_FAILED"}
    return result
