"""Source-bound straight-line measurement; never an approved quantity."""
import math
import re

SCHEMA = "pdf-written-anchor/v1"
MAX_LABELS = 256
MAX_WORDS = 8000
DIMENSION = re.compile(r"([0-9]{1,9}(?:\.[0-9]{1,4})?)\s*(mm|cm|m)\Z", re.I)
UNITS = {"mm": 1, "cm": 10, "m": 1000}
FRAMES = ("pdf_default_user_space", "pymupdf_unrotated_page_points", "pdfium_unrotated_crop_relative_points")
NTS = re.compile(r"\bN\s*\.?\s*T\s*\.?\s*S\b|NOT\s+TO\s+SCALE", re.I)
NO_SCALE = re.compile(r"\bNO\s+SCALE\b", re.I)
NO_SCALING = re.compile(r"\b(?:DO\s+NOT\s+SCALE|(?:USE\s+)?(?:WRITTEN|FIGURED)\s+DIMENSIONS\s+ONLY)\b", re.I)
REL_TOL = 0.02


class Hold(ValueError):
    """A specific condition prevents even a review-only measurement."""


def _box(values):
    a, b, c, d = map(float, values)
    if not all(map(math.isfinite, (a,b,c,d))) or a == c or b == d:
        raise Hold("INVALID_BOUNDS")
    return min(a,c), min(b,d), max(a,c), max(b,d)


def _contains(box, pt):
    x, y = pt
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _length(a, b):
    length = math.dist(a,b)
    if not math.isfinite(length) or length <= 0.001:
        raise Hold("DEGENERATE_LINE")
    return length


def _overlap(a,b):
    return not (a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3])


def scaling_restriction(words):
    """Look for native instructions in their own PDF text block, not OCR."""
    blocks = {}
    for word in words:
        if len(word) >= 8:
            blocks.setdefault(word[5], []).append(str(word[4]))
    for tokens in blocks.values():
        match = NO_SCALING.search(" ".join(tokens)) or NO_SCALE.search(" ".join(tokens))
        if match:
            return match.group(0)
    return None


def capture_written_anchors(fitz_page, pdf_page):
    """Keep literal native metric labels and crop mapping, not inferred anchors."""
    frame = {"schema": SCHEMA, "coordinate_frame": FRAMES[1], "status": "HOLD", "labels": []}
    try:
        unit = float(pdf_page.get("/UserUnit", 1))
        if unit != 1.0:
            return {**frame, "reason": "NON_DEFAULT_USER_UNIT"}
        # A shifted CropBox is in PDF default coordinates (Y up); lines and words
        # are unrotated and crop-relative in MuPDF (Y down). Verify clipping
        # hasn't changed the logical box before constructing the affine mapping.
        crop = _box(pdf_page.cropbox)
        media = _box(pdf_page.mediabox)
        if not all(_contains(media, pt) for pt in (crop[:2], crop[2:])):
            return {**frame, "reason": "CROP_OUTSIDE_MEDIA"}
        w, h = crop[2]-crop[0], crop[3]-crop[1]
        rotation = int(fitz_page.rotation)
        if rotation not in (0,90,180,270) or int(pdf_page.rotation) % 360 != rotation:
            return {**frame, "reason": "ROTATION_MISMATCH"}
        actual = (fitz_page.rect.width, fitz_page.rect.height)
        expected = (h,w) if rotation in (90,270) else (w,h)
        if any(not math.isclose(got,wanted,abs_tol=0.01) for got,wanted in zip(actual,expected)):
            return {**frame, "reason": "PAGE_FRAME_MISMATCH"}
        frame.update(status="CAPTURED", page_box=[0,0,w,h],
                     pdf_to_unrotated=[1,0,0,-1,-crop[0],crop[3]],
                     crop_pdf_space=list(crop), rotation_degrees=rotation)
        words = fitz_page.get_text("words")
        if len(words) > MAX_WORDS:
            return {**frame, "status": "PARTIAL", "reason": "NATIVE_WORD_BUDGET"}
        frame["scaling_restriction"] = scaling_restriction(words)
        frame["nts_regions"] = []
        for i, word in enumerate(words):
            for count in (1,3):
                group=words[i:i+count]
                if len(group)!=count or any(len(w)<8 or w[5:7]!=word[5:7] for w in group):
                    continue
                literal=" ".join(str(w[4]) for w in group)
                if NTS.fullmatch(literal):
                    coords=(min(w[0] for w in group),min(w[1] for w in group),
                            max(w[2] for w in group),max(w[3] for w in group))
                    if len(frame["nts_regions"])>=MAX_LABELS:
                        return {**frame,"status":"PARTIAL","reason":"NTS_REGION_BUDGET"}
                    frame["nts_regions"].append(list(_box(coords)))
        i = 0
        while i < len(words):
            word = words[i]
            i += 1
            if len(word)<8:
                continue
            literal = str(word[4])
            box = word[:4]
            # Do not reinterpret bare numbers (e.g. BOQ IDs or annotation tags).
            if i < len(words) and re.fullmatch(r"[0-9.]+",literal):
                nxt = words[i]
                if (len(nxt)>=8 and str(nxt[4]).lower() in UNITS
                        and tuple(word[5:7]) == tuple(nxt[5:7]) and nxt[7] == word[7]+1
                        and 0 <= nxt[0]-word[2] <= max(4,word[3]-word[1])):
                    literal += " " + str(nxt[4])
                    box = (min(word[0],nxt[0]),min(word[1],nxt[1]),
                           max(word[2],nxt[2]),max(word[3],nxt[3]))
                    i += 1
            if DIMENSION.fullmatch(literal):
                if len(frame["labels"]) >= MAX_LABELS:
                    return {**frame, "status": "PARTIAL", "reason": "NATIVE_LABEL_BUDGET"}
                frame["labels"].append({"label_index":len(frame["labels"])+1,"literal":literal,
                                        "bbox":list(_box(box))})
        return frame
    except (AttributeError, TypeError, ValueError, KeyError, RuntimeError, OverflowError):
        return {**frame, "status": "HOLD", "reason": "NATIVE_ANCHOR_READ_FAILED"}


def _native_line(vector, selector):
    path_order, item_no = selector
    if type(path_order) is not int or type(item_no) is not int or min(path_order,item_no)<1:
        raise Hold("INVALID_LINE_SELECTOR")
    parents = []
    for path in vector["paths"]:
        level = path["level"]
        if type(level) is not int or level < 0 or level > len(parents):
            raise Hold("UNKNOWN_LINE_CLIP")
        del parents[level:]
        if path["path_order"] == path_order:
            break
        if path["kind"] in ("clip","group"):
            parents.append(path)
    else:
        raise Hold("LINE_NOT_AVAILABLE")
    if path["kind"] not in ("s","fs"):
        raise Hold("LINE_NOT_SIMPLE_STROKE")
    if item_no > len(path["items"]):
        raise Hold("LINE_NOT_AVAILABLE")
    cmd,*parts = path["items"][item_no-1]
    if cmd != "l" or len(parts)!=2:
        raise Hold("LINE_NOT_STRAIGHT")
    points = tuple(tuple(map(float,pt)) for pt in parts)
    for parent in parents:
        marks = parent.get("items",[])
        if parent["kind"]!="clip" or len(marks)!=1 or marks[0][0]!="re":
            raise Hold("NON_RECTANGULAR_OR_UNKNOWN_LINE_CLIP")
        # MuPDF can emit a crop clip around all visible geometry. A simple
        # rectangular clip is safe only when both endpoints are strictly inside.
        a,b,c,d = _box(marks[0][1])
        if not all(a<x<c and b<y<d for x,y in points):
            raise Hold("LINE_CROSSES_CLIP")
    return points


def _declared_scale(ratio):
    simple = re.fullmatch(r"\s*1\s*:\s*(\d+(?:\.\d+)?)\s*",ratio)
    if simple:
        return float(simple[1])
    eq = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(mm|cm|m)\s*=\s*(\d+(?:\.\d+)?)\s*(mm|cm|m)\s*",ratio,re.I)
    if eq and float(eq[1])>0:
        return (float(eq[3])*UNITS[eq[4].lower()])/(float(eq[1])*UNITS[eq[2].lower()])
    raise Hold("UNKNOWN_DECLARED_RATIO")


def measure_from_page(meta, *, source_sha, page_no, viewport_index, label_index,
                      anchor_line, measured_line, manual_box=None, manual_view_note=""):
    """Measure only explicit caller-selected anchors and straight strokes.

    A label authenticates its literal and location, not which geometry it
    dimensions. The caller must pair it with the matching stroke in review.
    Manual view is allowed only without a PDF viewport declaration, in the
    unrotated stored geometry frame, and must be marked as a user selection.
    """
    try:
        if (not isinstance(source_sha,str) or not re.fullmatch(r"[a-f0-9]{64}",source_sha)
                or type(page_no) is not int or page_no<1 or type(label_index) is not int):
            raise Hold("INVALID_SOURCE_IDENTITY")
        frame = meta.get("pdf_written_anchor_evidence") or {}
        vector = meta.get("native_vector_evidence") or {}
        if frame.get("scaling_restriction"):
            raise Hold("SOURCE_PROHIBITS_SCALING")
        if frame.get("status")!="CAPTURED" or vector.get("status")!="CAPTURED":
            raise Hold("PAGE_GEOMETRY_OR_LABELS_INCOMPLETE")
        if frame.get("coordinate_frame") not in FRAMES[1:] or vector.get("coordinate_frame")!=frame.get("coordinate_frame"):
            raise Hold("UNSUPPORTED_COORDINATE_FRAME")
        page_box = _box(frame["page_box"])
        viewport = meta.get("pdf_viewport_evidence")
        others = []
        ratio = ""
        if viewport is not None:
            if manual_box is not None or viewport.get("status")!="REVIEW_REQUIRED" or viewport.get("coordinate_frame")!=FRAMES[0]:
                raise Hold("VIEWPORT_DECLARATIONS_INCOMPLETE_OR_OVERRIDDEN")
            transform = frame["pdf_to_unrotated"]
            if len(transform)!=6 or transform[:4]!=[1,0,0,-1]:
                raise Hold("UNKNOWN_COORDINATE_TRANSFORM")
            _,_,_,_,tx,ty = transform
            view = None
            for item in viewport["viewports"]:
                if "bbox" not in item:
                    raise Hold("UNLOCATABLE_VIEWPORT")
                x0,y0,x1,y1 = item["bbox"]
                bounds = _box((x0+tx,-y0+ty,x1+tx,-y1+ty))
                if item["viewport_index"] == viewport_index:
                    view = item
                    box = bounds
                else:
                    others.append(bounds)
            if view is None or view.get("status")!="DECLARED_UNVERIFIED":
                raise Hold("VIEW_HOLD_OR_MISSING")
            ratio = view.get("declared_ratio","")
        else:
            if viewport_index is not None or manual_box is None or not manual_view_note.strip() or NTS.search(manual_view_note) or NO_SCALE.search(manual_view_note):
                raise Hold("MANUAL_VIEW_REQUIRED_OR_NTS")
            box = _box(manual_box)
        if not all(_contains(page_box,pt) for pt in (box[:2],box[2:])):
            raise Hold("VIEW_OUTSIDE_CROP")
        # An overlapping viewport has competing scale even if the chosen
        # strokes happen to sit in only one; don't silently choose priority.
        if any(_overlap(box,other) for other in others):
            raise Hold("OVERLAPPING_VIEWPORTS")
        if any(_overlap(box,_box(region)) for region in frame.get("nts_regions",[])):
            raise Hold("VISIBLE_NOT_TO_SCALE")
        label = next((row for row in frame["labels"] if row["label_index"]==label_index),None)
        if not label:
            raise Hold("LABEL_NOT_AVAILABLE")
        match = DIMENSION.fullmatch(label["literal"])
        if not match:
            raise Hold("LABEL_NOT_EXPLICIT_METRIC")
        mm = float(match[1])*UNITS[match[2].lower()]
        if mm <= 0:
            raise Hold("INVALID_ANCHOR_DIMENSION")
        if tuple(anchor_line) == tuple(measured_line):
            raise Hold("INDEPENDENT_TARGET_REQUIRED")
        anchor = _native_line(vector,anchor_line)
        target = _native_line(vector,measured_line)
        label_box = _box(label["bbox"])
        if not all(box[0]<x<box[2] and box[1]<y<box[3] for x,y in (*anchor,*target,label_box[:2],label_box[2:])):
            raise Hold("LINE_OR_LABEL_OUTSIDE_VIEW")
        anchor_length = _length(*anchor)
        ax,ay = anchor[0]
        vx,vy = anchor[1][0]-ax, anchor[1][1]-ay
        cx,cy = ((label_box[0]+label_box[2])/2,(label_box[1]+label_box[3])/2)
        t = min(1,max(0,((cx-ax)*vx+(cy-ay)*vy)/(anchor_length*anchor_length)))
        if math.hypot(cx-ax-t*vx,cy-ay-t*vy)>24:
            raise Hold("LABEL_TOO_FAR_FROM_SELECTED_ANCHOR")
        mm_per_pt = mm/anchor_length
        if ratio and not math.isclose(mm_per_pt*72/25.4,_declared_scale(ratio),rel_tol=REL_TOL):
            raise Hold("DECLARED_SCALE_CONFLICT")
        return {"status":"REVIEW_ONLY","source_sha":source_sha,"page_no":page_no,
                "viewport_index":viewport_index,"view_bbox":list(box),
                "coordinate_frame":frame["coordinate_frame"],"view_origin":"PDF_DECLARED" if ratio else "USER_SELECTED",
                "label":label,"anchor_line":list(anchor_line),"anchor_points":anchor,
                "measured_line":list(measured_line),"measured_points":target,
                "mm_per_page_point":mm_per_pt,"length_mm":_length(*target)*mm_per_pt,
                **({"source_manifest_sha256":vector["source_manifest_sha256"],
                    "anchor_occurrence":next(p["source_occurrence"] for p in vector["paths"] if p["path_order"]==anchor_line[0]),
                    "measured_occurrence":next(p["source_occurrence"] for p in vector["paths"] if p["path_order"]==measured_line[0])}
                   if frame["coordinate_frame"]==FRAMES[2] else {})}
    except Hold as exc:
        return {"status":"HOLD","reason":str(exc)}
    except (AttributeError,TypeError,ValueError,IndexError,KeyError,OverflowError):
        return {"status":"HOLD","reason":"MALFORMED_MEASUREMENT_EVIDENCE"}
