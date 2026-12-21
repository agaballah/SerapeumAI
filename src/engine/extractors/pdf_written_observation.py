"""Inspect selected native written text; never measure, approve, or persist a quantity."""
from io import BytesIO
import hashlib
import re

from pypdf import PdfReader
from pypdf.errors import PdfReadError
from src.engine.extractors.pdf_stroke_region import MAX_SOURCE_BYTES
from src.engine.extractors.pdf_written_anchor import (
    DIMENSION, MAX_WORDS, FRAMES, Hold, _box, _contains, capture_written_anchors,
)

BARE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,4})?\Z")
UNIT_NOTE = re.compile(
    r"\b(?:all\s+|figured\s+|written\s+)?dimensions\s+"
    r"(?:(?:are|given|shown|are\s+given|are\s+shown)\s+)?in\s+"
    r"(mm|cm|m|millimet(?:res|ers)|centimet(?:res|ers)|met(?:res|ers))\b",
    re.I,
)
UNIT_WORDS = {
    "millimetres": "mm", "millimeters": "mm", "centimetres": "cm",
    "centimeters": "cm", "metres": "m", "meters": "m",
}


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
