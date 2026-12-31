"""Reuse original Gold benchmark provenance scoring in mounted extraction.

Provenance presence and structural observations are not semantic completeness.
No percentage of all information is asserted without independent ground truth.
"""
from __future__ import annotations

PROVENANCE_REQUIREMENTS: dict[str, dict] = {
    ".pdf": {
        "key": "provenance",
        "fields": ["page", "method"],
        "per_type": {
            "pdf_page": ["page", "method"],
            "doc_classification": ["source"],
            "doc_blocks": ["method"],
        },
    },
    ".docx":     {"key": "provenance", "fields": ["page", "source"]},
    ".doc":      {"key": "provenance", "fields": ["page", "source"]},
    ".pptx":     {"key": "provenance", "fields": ["page", "source"]},
    ".ppt":      {"key": "provenance", "fields": ["page", "source"]},
    ".xlsx":     {"key": "provenance", "fields": ["sheet", "row"]},
    ".xlsm":     {"key": "provenance", "fields": ["sheet", "row"]},
    ".xls":      {"key": "provenance", "fields": ["sheet", "row"]},
    ".glb": {"key": "provenance", "fields": ["source_sha256", "json_pointer"]},
    ".gltf": {"key": "provenance", "fields": ["source_sha256", "json_pointer"]},
    ".ifc":      {"key": "provenance", "fields": ["entity"]},
    ".xer":      {"key": "provenance", "fields": ["table"]},
    ".dxf":      {"key": "data", "fields": ["source_file"]},
    ".csv":      {"key": "provenance", "fields": ["source"]},
    ".tsv":      {"key": "provenance", "fields": ["source"]},
    ".txt":      {"key": "provenance", "fields": ["source"]},
    ".md":       {"key": "provenance", "fields": ["source"]},
    ".log":      {"key": "provenance", "fields": ["source"]},
    ".json":     {"key": "provenance", "fields": ["source"]},
    ".xml":      {"key": "provenance", "fields": ["source"]},
    ".yaml":     {"key": "provenance", "fields": ["source"]},
    ".yml":      {"key": "provenance", "fields": ["source"]},
}

def _provenance_rate(records: list) -> float:
    """Binary key-presence rate (original metric)."""
    if not records:
        return 0.0
    has_key = sum(1 for r in records if isinstance(r, dict) and "provenance" in r)
    return round(has_key / len(records), 4)


def _provenance_quality_rate(records: list, ext: str) -> float:
    """Format-aware provenance quality.

    For DXF: checks data.source_file (no top-level provenance key by design).
    For all others: checks provenance key has all required fields.
    When per_type requirements are defined, uses the record's type to select
    the appropriate field set (e.g., PDF doc_classification needs source,
    not page+method).
    """
    if not records:
        return 0.0
    req = PROVENANCE_REQUIREMENTS.get(ext)
    if not req:
        return 1.0 if _provenance_rate(records) > 0 else 0.0
    key = req["key"]
    default_fields = req["fields"]
    per_type = req.get("per_type", {})
    qualified = 0
    for r in records:
        if not isinstance(r, dict):
            continue
        # Select field set: per-type override if available, else default
        rtype = r.get("type", "")
        fields = per_type.get(rtype, default_fields)
        if key == "data":
            data = r.get("data", {})
            if not isinstance(data, dict):
                continue
            if all(f in data and data[f] for f in fields):
                qualified += 1
        elif key == "provenance":
            prov = r.get("provenance")
            if not isinstance(prov, dict):
                continue
            if all(f in prov and prov[f] is not None for f in fields):
                qualified += 1
    return round(qualified / len(records), 4)




def intake_coverage(result, extension):
    records=result.records or []
    ext=extension.lower()
    summary={"metric_version":"gold-provenance-v1","record_count":len(records),
             "provenance_field_fraction":(_provenance_quality_rate(records,ext)
                 if ext in PROVENANCE_REQUIREMENTS and records else None),
             "structure":None,"semantic_accuracy":None,
             "semantic_accuracy_status":"INDEPENDENT_TRUTH_NOT_AVAILABLE"}
    meta=result.metadata
    # Page count is a structural denominator only: all pages can be visited
    # while OCR, dimensions or symbols remain unresolved.
    if ext==".pdf" and type(meta.get("pdf_page_count")) is int:
        total=meta["pdf_page_count"]
        if total>=0:
            pages={p for r in records if r.get("type")=="pdf_page"
                   for p in [r.get("data",{}).get("page_no")] if type(p) is int and 1<=p<=total}
            observed=len(pages)
            summary["structure"]={"unit":"PDF_PAGES","observed":observed,"expected":total}
    elif ext==".dxf":
        total=meta.get("layout_source_entity_count")
        observed=meta.get("layout_entity_count")
        if type(total) is int and type(observed) is int and 0<=observed<=total:
            summary["structure"]={"unit":"DXF_LAYOUT_ENTITIES_VISITED","observed":observed,"expected":total}
    return summary
