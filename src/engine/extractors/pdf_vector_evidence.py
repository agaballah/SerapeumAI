"""Versioned raw PDF marks; never a calibrated engineering measurement."""
import math

MAX_DOCUMENT_ITEMS = 20_000
MAX_PAGE_ITEMS = 4_000


def _coords(value, count):
    points = tuple(float(x) for x in value)
    if len(points) != count or not all(math.isfinite(x) for x in points):
        raise ValueError("Invalid PDF coordinates")
    return list(points)


def _encode_item(item):
    cmd, *args = item
    if (cmd, len(args)) in {("l", 2), ("c", 4)}:
        return [cmd, *(_coords(point, 2) for point in args)]
    if cmd == "re" and len(args) == 2 and args[1] in (-1, 1):
        return [cmd, _coords(args[0], 4), int(args[1])]
    if cmd == "qu" and len(args) == 1:
        return [cmd, *(_coords(getattr(args[0], side), 2) for side in ("ul", "ur", "ll", "lr"))]
    raise ValueError("Unsupported native PDF path item")


def capture_page_vectors(page, backend, remaining):
    """Store bounded, ordered PDF path commands in unrotated page points."""
    if backend != "pymupdf":
        return None, 0
    evidence = {
        "schema": "native-pdf-paths/v1",
        "coordinate_frame": "pymupdf_unrotated_page_points",
        "calibration": "UNVERIFIED",
        "use": "SOURCE_REVIEW_ONLY",
        "paths": [],
    }
    if remaining <= 0:
        return {**evidence, "status": "HOLD", "issues": ["DOCUMENT_VECTOR_BUDGET"]}, 0
    limit = min(remaining, MAX_PAGE_ITEMS)
    used = 0
    issues = set()
    try:
        evidence["rotation_degrees"] = int(page.rotation)
        evidence["crop_box_points"] = _coords(page.cropbox, 4)
        # Keep clip/group boundaries; clipped geometry is not directly measurable.
        for path in page.get_drawings(extended=True):
            if used >= limit:
                issues.add("VECTOR_BUDGET")
                break
            used += 1
            row = {
                "path_order": len(evidence["paths"]) + 1,
                "kind": path.get("type"),
                "level": path.get("level", 0),
                "sequence": path.get("seqno"),
                "layer": path.get("layer") or None,
                "closed": path.get("closePath"),
                "items": [],
            }
            if row["kind"] not in {"s", "f", "fs", "clip", "group"}:
                issues.add("UNSUPPORTED_PATH_KIND")
            for key in ("rect", "scissor"):
                if path.get(key) is not None:
                    try:
                        row[key] = _coords(path[key], 4)
                    except (TypeError, ValueError):
                        issues.add("INVALID_PATH_BOUNDS")
            for item in path.get("items") or ():
                if used >= limit:
                    issues.add("VECTOR_BUDGET")
                    break
                used += 1
                try:
                    row["items"].append(_encode_item(item))
                except (AttributeError, TypeError, ValueError):
                    issues.add("UNSUPPORTED_OR_INVALID_ITEM")
            evidence["paths"].append(row)
            if "VECTOR_BUDGET" in issues:
                break
    except (AttributeError, TypeError, ValueError, RuntimeError, OverflowError):
        issues.add("NATIVE_VECTOR_READ_FAILED")
    if not evidence["paths"] and not issues:
        return None, used
    evidence["status"] = ("PARTIAL" if evidence["paths"] else "HOLD") if issues else "CAPTURED"
    evidence["issues"] = sorted(issues)
    return evidence, used
