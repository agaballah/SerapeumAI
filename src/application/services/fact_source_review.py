"""Review source assertions without turning matching text into engineering truth.

The raw extraction remains unchanged. Matching occurs only against version-bound
native records from current project documents; the selected fact's exact lineage
may still be historical and is available separately for audit.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal

from src.application.services.file_inspector_presentation import verified_inspector_archive

# Deliberately bounded: same explicit label, same stated unit, different number.
# This is a possible conflict for an engineer, not a claim of equivalent scope.
_NUMERIC = re.compile(
    r"(?P<label>[^:\n]{12,120}):\s*(?:shall be\s+|must be\s+)?"
    r"(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>mm|cm|m|m²|m³|kg|kPa|MPa|kN)\s*\.?$"
)
_MAX_RECORDS = 2000
_MAX_MATCHES = 100


def _dict(value):
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _normal(text):
    # Ignore layout whitespace only. Do not remove negation or case, units,
    # punctuation, clause numbers or qualifiers.
    return " ".join(str(text or "").split()).strip(" \t\r\n-•*")


def _native_location(row):
    meta = _dict(row["metadata_json"])
    ext = str(row["file_ext"]).lower()
    if ext == ".pdf" and meta.get("evidence_quality") == "NATIVE" and meta.get("composition") == "vector":
        return f"Page {row['page_no']}"
    if ext == ".docx" and meta.get("evidence_quality") == "NATIVE_LOGICAL" and meta.get("location_kind") == "paragraph":
        return meta.get("location") or None
    return None


def _lines(text):
    for match in re.finditer(r"[^\r\n]+", text or ""):
        literal = match.group()
        if _normal(literal):
            yield literal, match.start(), match.end()


def _verified(db, row, cache):
    key = (row["sha256"], row["archive_relpath"])
    if key not in cache:
        try:
            verified_inspector_archive(db, row)
            cache[key] = True
        except (ValueError, OSError):
            cache[key] = False
    return cache[key]


def fact_source_review(db, fact_id):
    """Exact source inputs + related current evidence for a selected fact.

    No write, no AI, no authority promotion. Related matches show original
    extracted literal and offsets, preserving copied/repeated occurrences.
    """
    project = getattr(db, "project_id", None)
    result = {"status": "HOLD", "reason": "EXACT_PROJECT_FACT_REQUIRED",
              "sources": [], "matches": [], "unique_matching_hashes": 0,
              "review_only": True, "truncated": False}
    if not project or not fact_id:
        return result
    fact = db.execute("SELECT * FROM facts WHERE fact_id=? AND project_id=?",
                      (fact_id, project)).fetchone()
    if not fact:
        return result
    fact = dict(fact)
    result["fact"] = fact
    cache = {}
    inputs = db.execute("""
        SELECT fi.location_json, fi.input_kind, fv.*, fr.project_id,
        EXISTS(SELECT 1 FROM documents d WHERE d.project_id=fr.project_id
          AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256) AS is_current,
        (SELECT status FROM extraction_runs er WHERE er.file_version_id=fv.file_version_id
            ORDER BY er.rowid DESC LIMIT 1) AS extraction_status
        FROM fact_inputs fi JOIN file_versions fv ON fv.file_version_id=fi.file_version_id
        JOIN file_registry fr ON fr.file_id=fv.file_id
        WHERE fi.fact_id=? AND fr.project_id=? ORDER BY fv.source_path,fi.location_json
        """, (fact_id, project)).fetchall()
    seed = None
    for raw in inputs:
        row = dict(raw)
        location = _dict(row["location_json"])
        page = location.get("page_or_slide", location.get("page"))
        page = page if type(page) is int and page > 0 else None
        verified = _verified(db, row, cache)
        source = {"file_version_id": row["file_version_id"], "source_path": row["source_path"],
                  "sha256": row["sha256"], "page_no": page, "location": location,
                  "verified_archive": verified, "is_current": bool(row["is_current"]),
                  "extraction_status": row["extraction_status"]}
        result["sources"].append(source)
        if not (verified and row["is_current"] and row["extraction_status"] == "SUCCESS"
                and page and isinstance(location.get("snippet"), str)):
            continue
        record = db.execute("SELECT * FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                            (row["file_version_id"], page)).fetchone()
        if not record:
            continue
        rec = dict(record)
        rec["file_ext"] = row["file_ext"]
        if not _native_location(rec):
            continue
        wanted = _normal(location["snippet"])
        # A truncated or inferred snippet cannot seed full-literal matching.
        if not 12 <= len(wanted) < 500:
            continue
        if any(_normal(literal) == wanted for literal, _, _ in _lines(rec["text_content"])):
            if seed is not None and seed != wanted:
                result["reason"] = "MULTIPLE_DISTINCT_SOURCE_ASSERTIONS"
                return result
            seed = wanted

    if seed is None:
        result["reason"] = "NO_CURRENT_EXACT_NATIVE_ASSERTION"
        return result

    numeric = _NUMERIC.fullmatch(seed)
    label = numeric.group("label") if numeric else seed
    # A search prefilter only; final matching is exact on full line.
    token = max(re.findall(r"[^\W_]+", label), key=len, default="")
    if not token:
        result["reason"] = "NO_SEARCHABLE_LITERAL"
        return result
    rows = db.execute("""
        SELECT p.*, fv.source_path, fv.file_ext, fv.sha256, fv.archive_relpath, fr.file_id
        FROM pdf_pages p JOIN file_versions fv ON fv.file_version_id=p.file_version_id
        JOIN file_registry fr ON fr.file_id=fv.file_id
        JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
        JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs
                                             WHERE file_version_id=fv.file_version_id)
        WHERE fr.project_id=? AND er.status='SUCCESS' AND fv.file_ext IN ('.pdf','.docx')
          AND instr(p.text_content,?)>0 ORDER BY fv.source_path,p.page_no LIMIT ?
        """, (project, token, _MAX_RECORDS + 1)).fetchall()
    result["truncated"] = len(rows) > _MAX_RECORDS
    for raw in rows[:_MAX_RECORDS]:
        row = dict(raw)
        loc = _native_location(row)
        if not loc:
            continue
        for literal, start, end in _lines(row["text_content"]):
            line = _normal(literal)
            relation = None
            if line == seed:
                relation = "EXACT_TEXT"
            elif numeric:
                other = _NUMERIC.fullmatch(line)
                if (other and other.group("label") == numeric.group("label")
                        and other.group("unit") == numeric.group("unit")
                        and Decimal(other.group("number")) != Decimal(numeric.group("number"))):
                    relation = "POSSIBLE_DIFFERING_VALUE"
            if not relation or not _verified(db, row, cache):
                continue
            if len(result["matches"]) >= _MAX_MATCHES:
                result["truncated"] = True
                break
            result["matches"].append({
                "relation": relation, "literal": literal, "char_start": start, "char_end": end,
                "record_id": row["page_id"], "page_no": row["page_no"], "location_label": loc,
                "file_version_id": row["file_version_id"], "source_path": row["source_path"],
                "sha256": row["sha256"], "file_id": row["file_id"],
            })
        if result["truncated"] and len(result["matches"]) >= _MAX_MATCHES:
            break
    result.update(status="REVIEW_ONLY", reason="SOURCE_ASSERTIONS_NOT_PROJECT_APPROVAL",
                  unique_matching_hashes=len({r["sha256"] for r in result["matches"] if r["relation"] == "EXACT_TEXT"}))
    return result
