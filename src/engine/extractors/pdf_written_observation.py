"""Inspect selected native written text; never measure, approve, or persist a quantity."""
from io import BytesIO
import hashlib
import re
from decimal import Decimal, localcontext
from fractions import Fraction

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from src.engine.extractors.pdf_stroke_region import MAX_SOURCE_BYTES
from src.engine.extractors.pdf_written_anchor import (
    DIMENSION, MAX_WORDS, FRAMES, Hold, _box, _contains, capture_written_anchors,
)

BARE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,4})?\Z")
UNIT_NOTE = re.compile(
    r"\b(?:all\s+|figured\s+|written\s+)?dimensions\s+"
    r"(?:(?:without\s+units\s+are)\s+|(?:(?:are|given|shown|are\s+given|are\s+shown)\s+)?in\s+)"
    r"(mm|cm|m|millimet(?:res|ers)|centimet(?:res|ers)|met(?:res|ers))\b",
    re.I,
)
UNIT_WORDS = {
    "millimetres": "mm", "millimeters": "mm", "centimetres": "cm",
    "centimeters": "cm", "metres": "m", "meters": "m",
}


# Keep source spelling; calculate a review-only numeric normalization from
# explicit feet/inch marks or spelled units. Never apply a drawing scale.
_INT = r"[0-9]{1,6}"
_INCH = rf"(?:{_INT}[ \t-]+{_INT}/{_INT}|{_INT}/{_INT}|{_INT}(?:\.[0-9]{{1,4}})?)"
IMPERIAL_DIMENSION = re.compile(
    rf"(?<![\w.\-/'′’‘\"″“”])(?:(?P<feet>{_INT}(?:\.[0-9]{{1,4}})?)[ \t]*['′’‘](?:[ \t]*-?[ \t]*(?P<inch_with_feet>{_INCH})[ \t]*[\"″“”])?"
    rf"|(?P<inch>{_INCH})[ \t]*[\"″“”]|(?P<spelled>{_INCH})[ \t]+(?P<word>inches|inch|feet|foot)\b)"
    r"(?![\w/'′’‘\"″“”]|\.[0-9]|[ \t]*[-–][ \t]*[0-9])", re.I,
)


def _imperial_value(match):
    """Exact fraction in inches; return a finite decimal or explicit fraction."""
    def number(value):
        if value is None:
            return Fraction(0)
        parts = re.split(r"[ \t-]+", value)
        return sum((Fraction(part) for part in parts), Fraction(0))
    try:
        if match["feet"] is not None:
            inches = number(match["inch_with_feet"])
            if inches >= 12 or ("." in match["feet"] and match["inch_with_feet"] is not None):
                return None
            value = number(match["feet"])*12 + inches
        elif match["inch"] is not None:
            value = number(match["inch"])
        else:
            value = number(match["spelled"]) * (12 if match["word"].lower() in ("feet","foot") else 1)
        if value <= 0:
            return None
        # Preserve an exact rational alongside decimal display; do not round a
        # recurring fraction to an allegedly exact engineering dimension.
        denominator = value.denominator
        while denominator % 2 == 0:
            denominator //= 2
        while denominator % 5 == 0:
            denominator //= 5
        if denominator == 1:
            with localcontext() as ctx:
                ctx.prec = 64
                display = format(Decimal(value.numerator)/Decimal(value.denominator), "f")
        else:
            display = str(value)
        return display, [value.numerator,value.denominator]
    except (ValueError, ZeroDivisionError):
        return None


def _note_rows(words):
    blocks = {}
    for word in words:
        if len(word) >= 8:
            blocks.setdefault(word[5], []).append(word)
    notes = []
    for block in blocks.values():
        parts, spans, cursor = [], [], 0
        for row in block:
            token = str(row[4])
            parts.append(token)
            spans.append((cursor, cursor+len(token), row))
            cursor += len(token)+1
        literal = " ".join(parts)
        for match in UNIT_NOTE.finditer(literal):
            chosen = [r for start,end,r in spans if start < match.end() and end > match.start()]
            if not chosen:
                continue
            box = _box((min(r[0] for r in chosen),min(r[1] for r in chosen),
                        max(r[2] for r in chosen),max(r[3] for r in chosen)))
            unit = match[1].lower()
            notes.append({"literal":match[0],"bbox":list(box),"unit":UNIT_WORDS.get(unit,unit)})
    return notes


def read_archived_written_page(archive, digest, page_no):
    """Return selectable text and its page coordinate frame, without using OCR."""
    import fitz
    with open(archive,"rb") as stream:
        data=stream.read(MAX_SOURCE_BYTES+1)
    if len(data)>MAX_SOURCE_BYTES or hashlib.sha256(data).hexdigest()!=digest:
        raise Hold("The archived PDF is too large or failed verification.")
    try:
        with fitz.open(stream=data,filetype="pdf") as doc:
            if type(page_no) is not int or not 1<=page_no<=len(doc):
                raise Hold("The exact page is unavailable.")
            page=doc[page_no-1]
            frame=capture_written_anchors(page,PdfReader(BytesIO(data)).pages[page_no-1])
            if frame["status"]!="CAPTURED":
                raise Hold("The native page text or its coordinate frame is incomplete.")
            words=page.get_text("words")
            if len(words)>MAX_WORDS:
                raise Hold("The native page exceeds the text review limit.")
            notes=_note_rows(words)
            explicit=[]
            for row in frame["labels"]:
                match=DIMENSION.fullmatch(row["literal"])
                if match and float(match[1])>0:
                    explicit.append({"literal":row["literal"],"bbox":row["bbox"],
                                     "value":match[1],"unit":match[2].lower()})
            bare=[]
            for word in words:
                if not BARE.fullmatch(str(word[4])) or float(word[4])<=0:
                    continue
                box=_box(word[:4])
                if any(all(_contains(row["bbox"],corner) for corner in (box[:2],box[2:]))
                       for row in explicit):
                    continue
                bare.append({"literal":word[4],"bbox":list(box),"value":word[4],"unit":None})
            if not explicit and not bare:
                raise Hold("No selectable native number on this page. OCR is not used here.")
            return {"source_sha":digest,"page_no":page_no,"coordinate_frame":FRAMES[1],
                    "page_frame":{"page_box":frame["page_box"],"rotation_degrees":frame["rotation_degrees"]},
                    "candidates":explicit+bare,"unit_notes":notes}
    except (PdfReadError, RuntimeError) as exc:
        raise Hold("The archived PDF text could not be read.") from exc


def _one_hit(rows, point, message):
    hits=[row for row in rows if _contains(row["bbox"],point)]
    if len(hits)!=1:
        raise Hold(message)
    return hits[0]


def select_written_text(evidence, numeric_point, unit_note_point=None):
    number=_one_hit(evidence["candidates"],numeric_point,"Click one native number, not a tag.")
    base={key:evidence[key] for key in ("source_sha","page_no","coordinate_frame")}
    base["number"]=number
    unit_note=None
    if number["unit"] is None:
        notes=evidence["unit_notes"]
        units={row["unit"] for row in notes}
        if not units:
            raise Hold("Bare number: no explicit dimension-unit note on this page.")
        if len(units)!=1:
            raise Hold("Conflicting dimension-unit notes on this page.")
        if unit_note_point is None:
            return {**base,"status":"SELECT_UNIT_NOTE"}
        unit_note=_one_hit(notes,unit_note_point,"Click the explicit dimension-unit note on this page.")
    elif unit_note_point is not None:
        raise Hold("This native number already includes its own unit.")
    return {**base,"status":"WRITTEN_TEXT_REVIEW_ONLY","value":number["value"],
            "unit":number["unit"] or unit_note["unit"],"unit_note":unit_note,
            "basis":"USER_SELECTED_NATIVE_PDF_TEXT","engineering_dimension_verified":False}


def read_pdfium_written_page(archive, digest, page_no):
    """Exact PDFium native characters and boxes; no OCR, no geometry scaling.

    Same written-size selector as the incumbent. Simple explicit imperial
    size pairs from a printed schedule are observations, not quantities.
    """
    import math
    import pypdfium2
    import pypdfium2.raw as raw
    from src.infra.persistence.original_archive import sha256_file

    # Preserve the exact source read limits and identity.
    with open(archive,"rb") as stream:
        data=stream.read(MAX_SOURCE_BYTES+1)
    if len(data)>MAX_SOURCE_BYTES or hashlib.sha256(data).hexdigest()!=digest:
        raise Hold("The archived PDF is too large or failed verification.")
    reader=PdfReader(BytesIO(data))
    if type(page_no) is not int or not 1<=page_no<=len(reader.pages):
        raise Hold("The exact page is unavailable.")
    source=reader.pages[page_no-1]
    crop,media=_box(source.cropbox),_box(source.mediabox)
    if float(source.get("/UserUnit",1))!=1 or not all(_contains(media,p) for p in (crop[:2],crop[2:])):
        raise Hold("The native page coordinate frame is incomplete.")
    w,h=crop[2]-crop[0],crop[3]-crop[1]
    rot=int(source.rotation)%360
    if rot not in (0,90,180,270):
        raise Hold("The native page coordinate frame is incomplete.")
    frame={"page_box":[0,0,w,h],"rotation_degrees":rot}
    # No crossing line boundaries for explicit dimension tokens.
    dimension=re.compile(r"(?<![\w.])([0-9]{1,9}(?:\.[0-9]{1,4})?)[ \t]*(mm|cm|m)(?![\w/²³])",re.I)
    imperial_pair=re.compile(r'(?<![\w.])([0-9]{1,6}(?:\.[0-9]{1,4})?)[ \t]*["″“”][ \t]*[x×][ \t]*([0-9]{1,6}(?:\.[0-9]{1,4})?)[ \t]*["″“”](?!\w)',re.I)
    bare_token=re.compile(r"(?<![\w.\-/'\u2032’‘])([0-9]{1,9}(?:\.[0-9]{1,4})?)(?![\w.\-/'\u2032’‘\"\u2033“”])")
    from src.engine.extractors.pdf_drawing_markers import SCALE_RATIO,SCALE_EXPRESSION,scale_text_context,source_text_origin
    candidates,notes,occupied,scale_observations=[],[],[],[]
    with pypdfium2.PdfDocument(data) as doc:
        if len(doc)!=len(reader.pages):
            raise Hold("The native page coordinate frame is incomplete.")
        page=doc[page_no-1]
        try:
            expected=(h,w) if rot in (90,270) else (w,h)
            if (page.get_rotation()!=rot or any(not math.isclose(a,b,abs_tol=.01) for a,b in zip(page.get_size(),expected))
                    or any(not math.isclose(a,b,abs_tol=.01) for a,b in zip(page.get_bbox(),crop))):
                raise Hold("The native page coordinate frame is incomplete.")
            text=page.get_textpage()
            try:
                count=text.count_chars()
                if not 0<=count<=MAX_WORDS*16:
                    raise Hold("The native page exceeds the text review limit.")
                # Native PDFium character indices are stable within this reader
                # and exact source; generated CR/LF are retained, not guessed.
                chars="".join(chr(raw.FPDFText_GetUnicode(text.raw,i)) for i in range(count))
                def bounds(match):
                    boxes=[]
                    for i in range(match.start(),match.end()):
                        if chars[i].isspace():continue
                        l,b,r,t=text.get_charbox(i)
                        if not all(math.isfinite(z) for z in (l,b,r,t)) or l==r or b==t:
                            raise Hold("Native written token has incomplete positioning.")
                        boxes.append(_box((l-crop[0],crop[3]-t,r-crop[0],crop[3]-b)))
                    if not boxes:return None
                    box=(min(x[0] for x in boxes),min(x[1] for x in boxes),
                         max(x[2] for x in boxes),max(x[3] for x in boxes))
                    return list(box) if all(_contains((0,0,w,h),p) for p in (box[:2],box[2:])) else None
                def row(match,value,unit,kind):
                    box=bounds(match)
                    return {"literal":match[0],"bbox":box,"value":value,"unit":unit,
                            "source_char_range":[match.start(),match.end()],"kind":kind} if box else None
                # A ratio is not a dimension. Preserve the exact source scale
                # expression separately and never return either operand as a
                # standalone engineering written dimension.
                for pattern in (SCALE_RATIO,SCALE_EXPRESSION):
                    for match in pattern.finditer(chars):
                        occupied.append(match.span())
                        box=bounds(match)
                        if box:
                            scale_observations.append({"literal":match[0],"bbox":box,"source_char_range":[match.start(),match.end()],"source_text_context":scale_text_context(chars,match.start()),"view_association":"UNVERIFIED","can_govern_scale":False})
                for match in UNIT_NOTE.finditer(chars):
                    box=bounds(match)
                    if box:
                        unit=match[1].lower()
                        notes.append({"literal":match[0],"bbox":box,"unit":UNIT_WORDS.get(unit,unit),
                                      "source_char_range":[match.start(),match.end()]})
                        occupied.append(match.span())
                for pattern in (imperial_pair,IMPERIAL_DIMENSION,dimension):
                    for match in pattern.finditer(chars):
                        if any(a<match.end() and b>match.start() for a,b in occupied):
                            continue
                        if pattern is imperial_pair:
                            if float(match[1])<=0 or float(match[2])<=0:continue
                            record=row(match,f"{match[1]} × {match[2]}","in","PRINTED_SIZE_PAIR")
                        elif pattern is IMPERIAL_DIMENSION:
                            parsed=_imperial_value(match)
                            if parsed is None:
                                continue
                            record=row(match,parsed[0],"in","PRINTED_DIMENSION")
                            if record:
                                record["exact_inches_fraction"]=parsed[1]
                        else:
                            if float(match[1])<=0:continue
                            record=row(match,match[1],match[2].lower(),"PRINTED_DIMENSION")
                        if record:
                            candidates.append(record)
                            occupied.append(match.span())
                for match in bare_token.finditer(chars):
                    if float(match[1])<=0 or any(a<match.end() and b>match.start() for a,b in occupied):
                        continue
                    record=row(match,match[1],None,"BARE_NATIVE_NUMBER")
                    if record:candidates.append(record)
            finally:text.close()
        finally:page.close()
    if sha256_file(archive)!=digest:
        raise Hold("The archived PDF failed verification.")
    if not candidates:
        raise Hold("No selectable native number on this page. OCR is not used here.")
    if len(candidates)+len(notes)>MAX_WORDS:
        raise Hold("The native page exceeds the text review limit.")
    return {"source_sha":digest,"page_no":page_no,"coordinate_frame":FRAMES[2],
            "page_frame":frame,"candidates":candidates,"unit_notes":notes,"scale_observations":scale_observations,"source_text_origin":source_text_origin(source)}
