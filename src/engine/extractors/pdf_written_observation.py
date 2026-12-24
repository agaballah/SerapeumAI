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

VARIABLE_DIMENSION = re.compile(r"(?<![\w.])(?P<variable>[A-Z][A-Z0-9]{0,5})[ \t]+(?P<operator>[+−-])[ \t]+(?P<offset>[0-9]{1,9}(?:\.[0-9]{1,4})?)(?:[ \t]+(?:min|max)\.?)?(?![\w.])",re.I)
DIMENSION_CHAIN = re.compile(r"(?<![\w.])(?P<count>[1-9][0-9]{0,5})[ \t]*@[ \t]*(?P<spacing>[0-9]{1,9}(?:\.[0-9]{1,4})?)[ \t]*=[ \t]*(?P<total>[0-9]{1,9}(?:\.[0-9]{1,4})?)(?![\w.])")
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
_INCH_MARK = r"(?:''|[\"″“”])"
IMPERIAL_DIMENSION = re.compile(
    rf"(?<![\w.\-/'′’‘\"″“”])(?:(?P<feet>{_INT}(?:\.[0-9]{{1,4}})?)[ \t]*['′’‘](?:[ \t]*-?[ \t]*(?P<inch_with_feet>{_INCH})[ \t]*{_INCH_MARK})?"
    rf"|(?P<inch>{_INCH})[ \t]*{_INCH_MARK}|(?P<spelled>{_INCH})[ \t]+(?P<word>inches|inch|feet|foot)\b)"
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
    if number.get("kind")=="PRINTED_DIMENSION_CHAIN" and not number.get("printed_arithmetic_consistent"):
        raise Hold("Printed dimension chain is arithmetically inconsistent; review the source, not a derived value.")
    base={key:evidence[key] for key in ("source_sha","page_no","coordinate_frame")}
    base["number"]=number
    context=evidence.get("source_dimension_relationships")
    if isinstance(context,dict):
        if context.get("status")=="SOURCE_RELATIONSHIPS_CAPTURED":
            span=number.get("source_char_range")
            links=[r for r in context["relationships"] if any(x.get("source_char_range")==span for x in r["label_candidates"])]
            base["source_dimension_context"]={"status":"SOURCE_CANDIDATE_FOUND" if links else "NO_EXACT_SOURCE_RELATIONSHIP",
                "relationships":links,"source_manifest_sha256":context["source_manifest_sha256"],"can_govern_quantity":False}
        else:base["source_dimension_context"]={"status":"HOLD","reason":context.get("reason","SOURCE_GEOMETRY_UNAVAILABLE"),"can_govern_quantity":False}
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


def split_bare_native_token(start,end,boxes):
    """Split only an unmistakable spatial discontinuity between source glyphs.

    The raw native character stream is preserved separately. No digit is
    generated or reordered, and contiguous digits remain one observation.
    """
    import math
    groups=[];begin=start;last=None
    for i in range(start,end):
        box=boxes(i)
        c=((box[0]+box[2])/2,(box[1]+box[3])/2)
        size=math.hypot(box[2]-box[0],box[3]-box[1])
        if last is not None:
            old,old_size=last
            if math.dist(old,c)>max(2.,1.8*max(old_size,size)):
                groups.append((begin,i));begin=i
        last=(c,size)
    if begin<end:groups.append((begin,end))
    return groups


def positioned_newline_digit_groups(chars,boxes):
    """Recover a digit sequence only when source glyph positions corroborate it.

    Some rotated CAD labels have a generated CR/LF after every individual
    digit. Preserve raw indices/separators, and split on spatial discontinuity
    or change of direction rather than joining unrelated labels.
    """
    import math
    pattern=re.compile(r"(?<![0-9])(?:[0-9](?:\r\n|\n|\r))+[0-9](?![0-9])")
    for match in pattern.finditer(chars):
        ids=[i for i in range(match.start(),match.end()) if chars[i].isdigit()]
        group=[];last=None;axis=None
        for i in ids:
            b=boxes(i);c=((b[0]+b[2])/2,(b[1]+b[3])/2);size=math.hypot(b[2]-b[0],b[3]-b[1])
            if last is not None:
                prev,prior_size=last;dx,dy=c[0]-prev[0],c[1]-prev[1];length=math.hypot(dx,dy)
                d=(dx/length,dy/length) if length else None
                aligned=d is not None and (axis is None or d[0]*axis[0]+d[1]*axis[1]>=.97)
                if not aligned or not .5<=length<=1.15*max(prior_size,size):
                    if len(group)>=2:yield group
                    group=[];axis=None
                elif axis is None:axis=d
            group.append(i);last=(c,size)
        if len(group)>=2:yield group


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
    imperial_pair=re.compile(rf"(?<![\w.])([0-9]{{1,6}}(?:\.[0-9]{{1,4}})?)[ \t]*{_INCH_MARK}[ \t]*[x×][ \t]*([0-9]{{1,6}}(?:\.[0-9]{{1,4}})?)[ \t]*{_INCH_MARK}(?![\w'′’‘\"″“”])",re.I)
    bare_token=re.compile(r"(?<![\w.\-/'\u2032’‘])([0-9]{1,9}(?:\.[0-9]{1,4})?)(?![\w.\-/'\u2032’‘\"\u2033“”])")
    from src.engine.extractors.pdf_drawing_markers import SCALE_RATIO,SCALE_EXPRESSION,scale_text_context,source_text_origin
    candidates,notes,occupied,scale_observations,conditional_observations=[],[],[],[],[]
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
                def glyph_box(i):
                    l,b,r,t=text.get_charbox(i)
                    if not all(math.isfinite(z) for z in (l,b,r,t)) or l==r or b==t:
                        raise Hold("Native written token has incomplete positioning.")
                    return _box((l-crop[0],crop[3]-t,r-crop[0],crop[3]-b))
                def bounds_span(start,end):
                    boxes=[]
                    for i in range(start,end):
                        if chars[i].isspace():continue
                        boxes.append(glyph_box(i))
                    if not boxes:return None
                    box=(min(x[0] for x in boxes),min(x[1] for x in boxes),
                         max(x[2] for x in boxes),max(x[3] for x in boxes))
                    return list(box) if all(_contains((0,0,w,h),p) for p in (box[:2],box[2:])) else None
                def bounds(match):return bounds_span(match.start(),match.end())
                def native_glyphs(start,end):
                    return [{"source_char_index":i,"literal":chars[i],"bbox":list(glyph_box(i))}
                            for i in range(start,end) if not chars[i].isspace()]
                def row(match,value,unit,kind):
                    box=bounds(match)
                    return {"literal":match[0],"bbox":box,"value":value,"unit":unit,
                            "source_char_range":[match.start(),match.end()],"kind":kind,"source_glyph_boxes":native_glyphs(match.start(),match.end())} if box else None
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
                for match in VARIABLE_DIMENSION.finditer(chars):
                    if any(a<match.end() and b>match.start() for a,b in occupied):continue
                    occupied.append(match.span())
                    box=bounds(match)
                    if box:
                        conditional_observations.append({"literal":match[0],"bbox":box,"source_char_range":[match.start(),match.end()],
                           "kind":"PRINTED_VARIABLE_DIMENSION_EXPRESSION","variable":match["variable"],"operator":match["operator"],
                           "printed_offset":match["offset"],"source_glyph_boxes":native_glyphs(match.start(),match.end()),"can_govern_quantity":False})
                # A native alternative is one conditional observation,
                # not two interchangeable exact engineering dimensions. Only
                # a single source line containing both explicit operands qualifies.
                explicit_operand=rf"(?:{_INCH}[ \t]*{_INCH_MARK}|{_INT}(?:\.[0-9]{{1,4}})?[ \t]*['′’‘]|{_INT}(?:\.[0-9]{{1,4}})?[ \t]*(?:mm|cm|m))"
                alternative=re.compile(rf"(?<![\w.])(?:var(?:iable)?\.?[ \t]+)?(?P<first>{explicit_operand})[ \t]+or[ \t]+(?P<second>{explicit_operand})(?![\w.])",re.I)
                for match in alternative.finditer(chars):
                    if any(a<match.end() and b>match.start() for a,b in occupied):continue
                    box=bounds(match)
                    if box:
                        occupied.append(match.span())
                        conditional_observations.append({"literal":match[0],"bbox":box,"source_char_range":[match.start(),match.end()],
                           "kind":"PRINTED_VARIABLE_DIMENSION_EXPRESSION","operator":"or",
                           "alternatives":[{"literal":match[g],"source_char_range":list(match.span(g))} for g in ("first","second")],
                           "source_glyph_boxes":native_glyphs(match.start(),match.end()),"can_govern_quantity":False})
                for match in DIMENSION_CHAIN.finditer(chars):
                    if any(a<match.end() and b>match.start() for a,b in occupied):continue
                    # Retain count, spacing and total as actually written;
                    # a computed check is not a new dimension or correction.
                    occupied.append(match.span())
                    record=row(match,match["total"],None,"PRINTED_DIMENSION_CHAIN")
                    if record:
                        record["printed_count"]=match["count"];record["printed_spacing"]=match["spacing"]
                        record["printed_total"]=match["total"]
                        record["printed_arithmetic_consistent"]=(Fraction(match["count"])*Fraction(match["spacing"])==Fraction(match["total"]))
                        candidates.append(record)
                for pattern in (imperial_pair,IMPERIAL_DIMENSION,dimension):
                    for match in pattern.finditer(chars):
                        if any(a<match.end() and b>match.start() for a,b in occupied):
                            continue
                        if pattern is imperial_pair:
                            if float(match[1])<=0 or float(match[2])<=0:continue
                            record=row(match,f"{match[1]} × {match[2]}","in","PRINTED_SIZE_PAIR")
                            if record and "''" in match[0]:record["inch_mark_source_spelling"]="PAIRED_ASCII_APOSTROPHES"
                        elif pattern is IMPERIAL_DIMENSION:
                            parsed=_imperial_value(match)
                            if parsed is None:
                                continue
                            record=row(match,parsed[0],"in","PRINTED_DIMENSION")
                            if record:
                                record["exact_inches_fraction"]=parsed[1]
                                if "''" in match[0]:
                                    record["inch_mark_source_spelling"]="PAIRED_ASCII_APOSTROPHES"
                        else:
                            if float(match[1])<=0:continue
                            record=row(match,match[1],match[2].lower(),"PRINTED_DIMENSION")
                        if record:
                            candidates.append(record)
                            occupied.append(match.span())
                # Some CAD text streams concatenate a dimension's
                # closing inch mark with an adjacent authored word. A
                # spatially verified glyph gap, not mere text proximity,
                # can recover the explicit number while retaining raw text.
                adjacent_pattern=re.compile(IMPERIAL_DIMENSION.pattern.replace(
                    r"(?![\w/'′’‘\"″“”]",r"(?![\d/'′’‘\"″“”]")+r"(?=[A-Za-z])",re.I)
                for match in adjacent_pattern.finditer(chars):
                    if not match[0].endswith(('"','″','“','”',"''")) or any(a<match.end() and b>match.start() for a,b in occupied):continue
                    parsed=_imperial_value(match)
                    if parsed is None:continue
                    try:
                        record=row(match,parsed[0],"in","PRINTED_DIMENSION")
                        if not record or len(record["source_glyph_boxes"])<2:continue
                        glyphs=record["source_glyph_boxes"];next_box=list(glyph_box(match.end()))
                        a,b=record["bbox"],next_box
                        def centre(g):return [(g[0]+g[2])/2,(g[1]+g[3])/2]
                        first,last=centre(glyphs[0]["bbox"]),centre(glyphs[-1]["bbox"])
                        axis=0 if abs(last[0]-first[0])>=abs(last[1]-first[1]) else 1;other=1-axis
                        direction=1 if last[axis]>first[axis] else -1
                        cross=a[other+2]-a[other]
                        if abs(last[axis]-first[axis])<1 or abs(last[other]-first[other])>max(2.,cross):continue
                        gap=b[axis]-a[axis+2] if direction==1 else a[axis]-b[axis+2]
                        if not max(.35,.20*cross)<=gap<=max(6.,2*cross):continue
                        if not min(a[other+2],b[other+2])-max(a[other],b[other])>=.15*min(cross,b[other+2]-b[other]):continue
                        record["exact_inches_fraction"]=parsed[1]
                        if "''" in match[0]:record["inch_mark_source_spelling"]="PAIRED_ASCII_APOSTROPHES"
                        record["source_adjacent_word_boundary"]={"status":"VERIFIED_POSITIONED_GLYPH_GAP_REVIEW_ONLY",
                            "next_char_index":match.end(),"next_literal":chars[match.end()],"next_bbox":next_box,
                            "gap_pt":gap,"axis":axis,"can_govern_quantity":False}
                        candidates.append(record);occupied.append(match.span())
                    except Hold:
                        continue
                # A printed dimension may be followed on the same native
                # baseline by a qualifier (e.g. normal, typical, min/max).
                # Preserve numeric bbox and literal separately from the
                # additional source glyph envelope used for association.
                qualifier=re.compile(r"[ \t]+(?:\(\s*)?(?:norm(?:al)?|typ(?:ical)?|min(?:imum)?|max(?:imum)?)[.]?(?:\s*\))?(?![\w.])",re.I)
                for record in candidates:
                    if record.get("kind")!="PRINTED_DIMENSION":continue
                    start,end=record["source_char_range"]
                    suffix=qualifier.match(chars,end)
                    if not suffix or "\r" in suffix[0] or "\n" in suffix[0]:continue
                    glyphs=record["source_glyph_boxes"]
                    if len(glyphs)<2:continue
                    try:
                        extra=native_glyphs(end,suffix.end())
                        if not extra:continue
                        def center(g):
                            a,b,c,d=g["bbox"]
                            return ((a+c)/2,(b+d)/2)
                        first,last=center(glyphs[0]),center(glyphs[-1])
                        dx,dy=last[0]-first[0],last[1]-first[1]
                        axis=0 if abs(dx)>=abs(dy) else 1;other=1-axis
                        direction=1 if last[axis]>first[axis] else -1
                        if abs(last[axis]-first[axis])<1 or abs(last[other]-first[other])>max(2.,.5*abs(last[axis]-first[axis])):continue
                        cross=record["bbox"][other+2]-record["bbox"][other]
                        previous=last;valid=True
                        for g in extra:
                            c=center(g)
                            if not 0<direction*(c[axis]-previous[axis])<=max(5.,2.5*cross) or abs(c[other]-first[other])>max(2.,cross):
                                valid=False;break
                            previous=c
                        if not valid:continue
                        box=bounds_span(start,suffix.end())
                        if box:
                            record["source_dimension_qualifier"]={"literal":suffix[0],"source_char_range":[end,suffix.end()],
                                "source_glyph_boxes":extra,"combined_bbox":box,"axis":axis,"status":"SOURCE_BASELINE_QUALIFIER_REVIEW_ONLY",
                                "can_govern_quantity":False}
                    except Hold:
                        # Do not lose any already extracted numeric glyph.
                        continue
                # Native layout may insert CR/LF between the digits of a
                # rotated written size. Preserve literal character indices
                # and require contiguous, collinear source glyph positions.
                for ids in positioned_newline_digit_groups(chars,glyph_box):
                    start,end=ids[0],ids[-1]+1
                    if any(a<end and b>start for a,b in occupied):continue
                    literal="".join(chars[i] for i in ids)
                    if not BARE.fullmatch(literal) or float(literal)<=0:continue
                    box=bounds_span(start,end)
                    if not box:continue
                    candidates.append({"literal":literal,"bbox":box,"value":literal,"unit":None,"source_char_range":[start,end],
                                       "kind":"BARE_NATIVE_NUMBER","source_char_indices":ids,
                                       "source_unsplit_literal":chars[start:end],"source_glyph_boxes":native_glyphs(start,end),
                                       "split_reason":"CONTIGUOUS_POSITIONED_DIGITS_WITH_NATIVE_NEWLINES"})
                    occupied.append((start,end))
                for match in bare_token.finditer(chars):
                    if float(match[1])<=0 or any(a<match.end() and b>match.start() for a,b in occupied):
                        continue
                    groups=split_bare_native_token(match.start(),match.end(),glyph_box)
                    for start,end in groups:
                        literal=chars[start:end]
                        if not BARE.fullmatch(literal) or float(literal)<=0:continue
                        box=bounds_span(start,end)
                        if not box:continue
                        record={"literal":literal,"bbox":box,"value":literal,"unit":None,
                                "source_char_range":[start,end],"kind":"BARE_NATIVE_NUMBER","source_glyph_boxes":native_glyphs(start,end)}
                        if len(groups)>1:
                            record.update(source_unsplit_literal=match[0],source_unsplit_char_range=list(match.span()),
                                          split_reason="DISCONTIGUOUS_NATIVE_GLYPH_POSITIONS")
                        candidates.append(record)
            finally:text.close()
        finally:page.close()
    if sha256_file(archive)!=digest:
        raise Hold("The archived PDF failed verification.")
    if not candidates:
        raise Hold("No selectable native number on this page. OCR is not used here.")
    if len(candidates)+len(notes)>MAX_WORDS:
        raise Hold("The native page exceeds the text review limit.")
    return {"source_sha":digest,"page_no":page_no,"coordinate_frame":FRAMES[2],
            "page_frame":frame,"candidates":candidates,"unit_notes":notes,"scale_observations":scale_observations,"source_text_origin":source_text_origin(source),"conditional_dimension_observations":conditional_observations}
