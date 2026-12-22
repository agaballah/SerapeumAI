"""Decoded PDFium source occurrences, never a physical measurement or fact.

Keep the native drawing representation separate from normalized geometry.
Object ordinals identify *occurrences* in a pinned backend walk, not PDF xrefs.
The archived source is authoritative; no clip or scale assumptions are made.
"""
from __future__ import annotations

import ctypes as C
import hashlib
import json
import math

SCHEMA = "pdfium-source-vector/v1"
RECORD_TYPE = "pdf_raw_vector_chunk"
MAX_CHUNK_BYTES = 65536
MAX_CHUNK_RECORDS = 256
MAX_SEGMENTS_PER_RECORD = 256
MAX_PAGE_OBJECTS = 200_000
MAX_PAGE_SEGMENTS = 1_000_000
MAX_DOCUMENT_BYTES = 96 * 1024 * 1024
MAX_PAGE_BYTES = 32 * 1024 * 1024


class VectorHold(RuntimeError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _finite(values):
    result = [float(x) for x in values]
    if not all(math.isfinite(x) for x in result):
        raise VectorHold("NONFINITE_VECTOR_COORDINATE")
    return result


def capture_page(page, source_sha256, page_no, run_id, first_ordinal, remaining_bytes):
    """Return a manifest plus bounded staging records; fail closed per page.

    A whole page either has complete decoded-path capture or HOLD. Existing
    PDF text/OCR records are independent. Nothing is scaled, classified or
    measured; clips and unknown geometry remain review-only.
    """
    import pypdfium2
    import pypdfium2.raw as R

    backend = {"package": str(pypdfium2.PYPDFIUM_INFO),
               "engine": str(pypdfium2.PDFIUM_INFO)}
    manifest = {"schema": SCHEMA, "source_sha256": source_sha256,
                "page_no": page_no, "run_id": run_id, "backend": backend,
                "coordinate_frame": "PDFium object-local points; parent form matrices separate",
                "use": "SOURCE_REVIEW_ONLY", "status": "HOLD"}
    budget = min(remaining_bytes, MAX_PAGE_BYTES)
    records, packet = [], []
    used_bytes = 0
    packet_bytes = 0
    counts = {"objects": 0, "paths": 0, "forms": 0, "path_segments": 0,
              "clip_segments": 0, "other_objects": 0}

    def flush():
        nonlocal packet, used_bytes, packet_bytes
        if not packet:
            return
        idx = len(records)
        raw = {"schema": SCHEMA, "source_sha256": source_sha256,
               "page_no": page_no, "chunk": idx, "records": packet}
        size = len(canonical(raw).encode("utf-8"))
        if size > MAX_CHUNK_BYTES or used_bytes + size > budget:
            raise VectorHold("VECTOR_STORAGE_BUDGET")
        used_bytes += size
        records.append({"type": "native_reader_record", "data": {
            "run_id": run_id, "ordinal": first_ordinal + idx,
            "native_or_derivative_id": f"pdf-vector:{page_no}:{idx}",
            "record_type": RECORD_TYPE, "raw": raw,
            "derivative_sha256": digest(raw)}})
        packet = []
        packet_bytes = 0

    def emit(loc, kind, data):
        nonlocal packet_bytes
        entry = {"occurrence": loc, "kind": kind, **data}
        size = len(canonical(entry).encode("utf-8"))
        envelope = {"schema": SCHEMA, "source_sha256": source_sha256,
                    "page_no": page_no, "chunk": len(records), "records": []}
        overhead = len(canonical(envelope).encode("utf-8"))
        if packet and (len(packet) >= MAX_CHUNK_RECORDS or
                       overhead + packet_bytes + size + 1 > MAX_CHUNK_BYTES):
            flush()
        packet_bytes += size + bool(packet)
        packet.append(entry)

    def segments(n, get, loc, kind, count_key):
        if n < 0 or counts["path_segments"] + counts["clip_segments"] + n > MAX_PAGE_SEGMENTS:
            raise VectorHold("VECTOR_SEGMENT_BUDGET_OR_INVALID_COUNT")
        counts[count_key] += n
        acc = []
        for i in range(n):
            seg = get(i)
            x, y = C.c_float(), C.c_float()
            if not seg or not R.FPDFPathSegment_GetPoint(seg, C.byref(x), C.byref(y)):
                raise VectorHold("VECTOR_SEGMENT_UNREADABLE")
            t = int(R.FPDFPathSegment_GetType(seg))
            if t not in (R.FPDF_SEGMENT_MOVETO, R.FPDF_SEGMENT_LINETO, R.FPDF_SEGMENT_BEZIERTO):
                raise VectorHold("VECTOR_SEGMENT_TYPE_UNKNOWN")
            acc.append([i, t, *_finite((x.value, y.value)), bool(R.FPDFPathSegment_GetClose(seg))])
            if len(acc) == MAX_SEGMENTS_PER_RECORD:
                emit(loc, kind, {"start": acc[0][0], "segments": acc})
                acc = []
        if acc:
            emit(loc, kind, {"start": acc[0][0], "segments": acc})

    def walk(parent, is_form, prefix, depth=0):
        if depth > 64:
            raise VectorHold("VECTOR_FORM_DEPTH")
        n = (R.FPDFFormObj_CountObjects if is_form else R.FPDFPage_CountObjects)(parent)
        if n < 0 or counts["objects"] + n > MAX_PAGE_OBJECTS:
            raise VectorHold("VECTOR_OBJECT_BUDGET_OR_INVALID_COUNT")
        get = R.FPDFFormObj_GetObject if is_form else R.FPDFPage_GetObject
        for i in range(n):
            counts["objects"] += 1
            if counts["objects"] > MAX_PAGE_OBJECTS:
                raise VectorHold("VECTOR_OBJECT_BUDGET_OR_INVALID_COUNT")
            loc = f"{prefix}/{i}" if prefix else str(i)
            obj = get(parent, i)
            if not obj:
                raise VectorHold("VECTOR_OBJECT_UNREADABLE")
            kind = int(R.FPDFPageObj_GetType(obj))
            matrix = R.FS_MATRIX()
            if not R.FPDFPageObj_GetMatrix(obj, C.byref(matrix)):
                raise VectorHold("VECTOR_MATRIX_UNREADABLE")
            data = {"object_type": kind, "matrix": _finite(getattr(matrix, a) for a in "abcdef")}
            clip = R.FPDFPageObj_GetClipPath(obj)
            nc = R.FPDFClipPath_CountPaths(clip) if clip else 0
            if nc > MAX_PAGE_OBJECTS:
                raise VectorHold("VECTOR_CLIP_BUDGET")
            data["clip_paths"] = nc
            data["clip_status"] = "EXPOSED" if nc > 0 else "NOT_EXPOSED_OR_UNKNOWN"
            if nc > 0:
                for j in range(nc):
                    nclip = R.FPDFClipPath_CountPathSegments(clip, j)
                    segments(nclip, lambda i: R.FPDFClipPath_GetPathSegment(clip, j, i),
                             f"{loc}:clip{j}", "clip_segments", "clip_segments")
            if kind == R.FPDF_PAGEOBJ_PATH:
                count = R.FPDFPath_CountSegments(obj)
                fill, stroke = C.c_int(), C.c_int()
                width, phase = C.c_float(), C.c_float()
                if not R.FPDFPath_GetDrawMode(obj, C.byref(fill), C.byref(stroke)):
                    raise VectorHold("VECTOR_DRAW_MODE_UNREADABLE")
                width_ok = R.FPDFPageObj_GetStrokeWidth(obj, C.byref(width))
                phase_ok = R.FPDFPageObj_GetDashPhase(obj, C.byref(phase))
                ndash = R.FPDFPageObj_GetDashCount(obj)
                if ndash > MAX_SEGMENTS_PER_RECORD:
                    raise VectorHold("VECTOR_DASH_BUDGET")
                dash = (C.c_float * max(0, ndash))()
                dash_ok = ndash == 0 or (ndash > 0 and R.FPDFPageObj_GetDashArray(obj, dash, ndash))
                data.update({"segment_count": count, "fill_mode": fill.value,
                             "stroke": bool(stroke.value),
                             "width": _finite([width.value])[0] if width_ok else None,
                             "dash_phase": _finite([phase.value])[0] if phase_ok else None,
                             "dash": _finite(dash) if dash_ok else None})
                counts["paths"] += 1
                emit(loc, "path", data)
                segments(count, lambda i: R.FPDFPath_GetPathSegment(obj, i),
                         loc, "path_segments", "path_segments")
            else:
                form = kind == R.FPDF_PAGEOBJ_FORM
                counts["forms" if form else "other_objects"] += 1
                emit(loc, "form" if form else "other_object", data)
                if form:
                    walk(obj, True, loc, depth + 1)

    try:
        if budget <= 0:
            raise VectorHold("VECTOR_STORAGE_BUDGET")
        native = page._page
        emit("page", "page_frame", {"box": _finite(native.get_bbox()),
                                   "rotation": native.get_rotation(),
                                   "size": _finite(native.get_size())})
        walk(native.raw, False, "")
        flush()
        hashes = [r["data"]["derivative_sha256"] for r in records]
        manifest.update({"status": "RAW_VECTOR_CAPTURED", "counts": counts,
                         "chunks": len(records), "first_ordinal": first_ordinal,
                         "chunk_set_sha256": digest(hashes), "bytes": used_bytes})
        return manifest, records, used_bytes
    except (VectorHold, AttributeError, TypeError, ValueError, RuntimeError, OverflowError) as exc:
        manifest.update({"reason": str(exc) if isinstance(exc, VectorHold) else "PDFIUM_VECTOR_READ_UNAVAILABLE",
                         "chunks": 0, "bytes": 0})
        return manifest, [], 0
