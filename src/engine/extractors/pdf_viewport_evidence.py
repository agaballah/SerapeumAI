"""Read optional PDF viewport declarations. They are not verified scales."""
import math
from src.engine.extractors.pdf_written_anchor import NTS, NO_SCALE

from pypdf.generic import ArrayObject, DictionaryObject, TextStringObject

MAX_VIEWPORTS = 32
SCHEMA = "pdf-rectilinear-viewport/v1"


def _bounded_text(obj, key):
    value = obj.get(key)
    if isinstance(value, TextStringObject):
        return str(value).strip()[:160]
    return ""


def _box(view):
    raw = view.get("/BBox", ())
    if not isinstance(raw, ArrayObject) or len(raw) != 4:
        raise ValueError("Malformed viewport BBox")
    if any(isinstance(v, (bool, str, bytes)) for v in raw):
        raise ValueError("Non-numeric viewport coordinate")
    values = [float(v) for v in raw]
    if not all(math.isfinite(v) for v in values) or values[0] == values[2] or values[1] == values[3]:
        raise ValueError("Invalid viewport extents")
    # Keep original ordering: the spec uses it to convey axis orientation.
    return values


def read_viewport_declarations(page):
    """Keep scale text scoped to the view; don't map boxes to MuPDF coordinates."""
    result = {
        "schema": SCHEMA,
        "coordinate_frame": "pdf_default_user_space",
        "use": "SOURCE_REVIEW_ONLY",
        "viewports": [],
    }
    try:
        array = page.get("/VP")
        if array is None:
            return None
        array = array.get_object()
        if not isinstance(array, ArrayObject):
            return {**result, "status": "HOLD", "issues": ["INVALID_VIEWPORT_ARRAY"]}
        issues = ["VIEWPORT_BUDGET"] if len(array) > MAX_VIEWPORTS else []
        for idx, value in enumerate(array[:MAX_VIEWPORTS], 1):
            view = {"viewport_index": idx, "status": "HOLD"}
            try:
                obj = value.get_object()
                if not isinstance(obj, DictionaryObject):
                    raise ValueError("Invalid viewport object")
                view["bbox"] = _box(obj)
                view["name"] = _bounded_text(obj, "/Name")
                measure = obj.get("/Measure")
                if measure is not None:
                    measure = measure.get_object()
                if isinstance(measure, DictionaryObject):
                    view["measure_subtype"] = str(measure.get("/Subtype", "/RL"))[:32]
                    view["declared_ratio"] = _bounded_text(measure, "/R")
                if NTS.search(view["name"]) or NTS.search(view.get("declared_ratio", "")) or NO_SCALE.search(view["name"]) or NO_SCALE.search(view.get("declared_ratio", "")):
                    view["reason"] = "EXPLICIT_NOT_TO_SCALE"
                elif not isinstance(measure, DictionaryObject):
                    view["reason"] = "MEASURE_DICTIONARY_MISSING"
                elif view["measure_subtype"] != "/RL":
                    view["reason"] = "NON_RECTILINEAR_MEASURE"
                elif not view["declared_ratio"]:
                    view["reason"] = "DECLARED_RATIO_MISSING"
                else:
                    view["status"] = "DECLARED_UNVERIFIED"
                    view["reason"] = "CHECK_WRITTEN_DIMENSION"
            except (AttributeError, TypeError, ValueError, OverflowError, KeyError):
                view["reason"] = "INVALID_VIEWPORT"
            result["viewports"].append(view)
        return {**result, "status": "PARTIAL" if issues else "REVIEW_REQUIRED", "issues": issues}
    except Exception:
        # Optional metadata must never prevent ordinary PDF text extraction.
        return {**result, "status": "HOLD", "issues": ["VIEWPORT_READ_FAILED"]}
