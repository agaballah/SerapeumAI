# -*- coding: utf-8 -*-
"""
conflict_detector.py — Cross-source conflict detection for engineering facts.

Detects when two or more facts share the same subject but have different values.
Design principles:
  - Failure-isolated: conflicts never invalidate existing facts
  - Conservative: only flags genuine disagreements, not formatting differences
  - Additive: new table, no schema changes to existing tables
  - Human-required: conflicts are OPEN until a human resolves them
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass
class FactConflict:
    """Represents a detected conflict between facts."""
    conflict_id: str
    project_id: str
    subject_id: str
    fact_type: str
    source_count: int
    values_json: str  # JSON list of {fact_id, value, source, confidence}
    conflict_type: str  # VALUE | REVISION | DISCIPLINE
    resolution: str = "UNRESOLVED"  # UNRESOLVED | REVIEWED | RESOLVED
    resolved_by: Optional[str] = None
    resolved_at: Optional[int] = None
    created_at: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "conflict_id": self.conflict_id,
            "project_id": self.project_id,
            "subject_id": self.subject_id,
            "fact_type": self.fact_type,
            "source_count": self.source_count,
            "values": json.loads(self.values_json),
            "conflict_type": self.conflict_type,
            "resolution": self.resolution,
            "resolved_by": self.resolved_by,
            "resolved_at": self.resolved_at,
            "created_at": self.created_at,
        }


def _normalize_value(value: Any) -> str:
    """Normalize a value for comparison. Returns string representation."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, dict)):
        return json.dumps(value, sort_keys=True, default=str)
    return str(value).strip()


def _values_are_equivalent(v1: Any, v2: Any) -> bool:
    """Check if two values represent the same semantic content."""
    n1 = _normalize_value(v1)
    n2 = _normalize_value(v2)
    if not n1 or not n2:
        return n1 == n2
    # Case-insensitive text comparison
    if n1.lower() == n2.lower():
        return True
    # Numeric tolerance (floats that round to same int)
    try:
        f1, f2 = float(n1), float(n2)
        if abs(f1 - f2) < 0.001:
            return True
    except (ValueError, TypeError):
        pass
    return False


def _observation_signature(values):
    """Exact member values and sources, independent of review state/order."""
    return json.dumps(sorted(({
        "fact_id": v["fact_id"], "value": v.get("value"),
        "inputs": sorted(v.get("inputs") or [], key=lambda x: json.dumps(x, sort_keys=True, default=str)),
    } for v in values), key=lambda v: v["fact_id"]), sort_keys=True, default=str)


def _detect_conflicts_in_batch(
    facts: List[Dict[str, Any]],
    project_id: str,
) -> List[FactConflict]:
    """
    Group facts by (subject_id, fact_type) and detect value conflicts.

    A conflict exists when 2+ facts have the SAME subject+type but DIFFERENT values.
    Formatting-only differences are ignored (false positive control).
    """
    # Group by (subject_id, fact_type)
    groups: Dict[Tuple[str, str, str, str], List[Dict]] = {}
    for fact in facts:
        if fact.get("project_id") != project_id:
            continue
        key = (fact.get("subject_id", ""), fact.get("fact_type", ""),
               fact.get("subject_kind", ""), fact.get("unit", ""))
        if key[0] and key[1]:
            groups.setdefault(key, []).append(fact)

    conflicts = []
    for (subject_id, fact_type, subject_kind, unit), group in groups.items():
        if len(group) < 2:
            continue  # Need at least 2 facts to have a conflict

        # Check for value differences (with normalization)
        unique_values = {}
        for fact in group:
            val = fact.get("value")
            val_key = _normalize_value(val)
            if val_key not in unique_values:
                unique_values[val_key] = {
                    "value": val,
                    "facts": [],
                }
            unique_values[val_key]["facts"].append(fact)

        if len(unique_values) <= 1:
            continue  # All same value, no conflict

        # Build conflict record
        values_list = []
        for val_key, bucket in unique_values.items():
            for f in bucket["facts"]:
                values_list.append({
                    "fact_id": f["fact_id"],
                    "value": f.get("value"),
                    "status": f.get("status"),
                    "confidence": f.get("confidence", 1.0),
                    "method_id": f.get("method_id", "unknown"),
                    "inputs": f.get("inputs", []),
                })

        # Bind a decision to exact observations and their lineage, not just
        # a subject label. New revisions form a different review set.
        identity = _observation_signature(values_list)
        cid_data = json.dumps([project_id, subject_id, fact_type, subject_kind, unit, identity],
                              sort_keys=True, default=str)
        conflict_id = "conflict_" + hashlib.sha256(cid_data.encode()).hexdigest()

        conflicts.append(FactConflict(
            conflict_id=conflict_id,
            project_id=project_id,
            subject_id=subject_id,
            fact_type=fact_type,
            source_count=len(group),
            values_json=json.dumps(values_list, default=str),
            conflict_type="VALUE",
            created_at=0,  # Set by caller
        ))

    return conflicts


def detect_and_store_conflicts(
    db,  # DatabaseManager
    project_id: str,
    facts: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Main entry point: detect conflicts and store in database.

    This function is failure-isolated: if it raises, the caller should catch
    and log but NOT abort fact persistence.

    Returns list of conflict dicts (for UI display).
    """
    try:
        conflicts = _detect_conflicts_in_batch(facts, project_id)
        if not conflicts:
            return []

        now = db._ts()
        result = []
        for c in conflicts:
            c.created_at = now
            # Reuse a legacy receipt when the same exact inputs and values
            # were already reviewed. A new source/revision gets a new record.
            signature = _observation_signature(json.loads(c.values_json))
            for prior in db.execute(
                "SELECT conflict_id,values_json FROM fact_conflicts WHERE project_id=? AND subject_id=? AND fact_type=?",
                (c.project_id,c.subject_id,c.fact_type)
            ).fetchall():
                try:
                    if _observation_signature(json.loads(prior["values_json"])) == signature:
                        c.conflict_id = prior["conflict_id"]
                        break
                except (TypeError, ValueError, KeyError):
                    continue
            # Never replace an existing review or accepted decision on the
            # exact same observation set.
            db.execute(
                """
                INSERT OR IGNORE INTO fact_conflicts
                (conflict_id, project_id, subject_id, fact_type, source_count,
                 values_json, conflict_type, resolution, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'UNRESOLVED', ?)
                """,
                (c.conflict_id, c.project_id, c.subject_id, c.fact_type,
                 c.source_count, c.values_json, c.conflict_type, c.created_at),
            )
            existing = db.get_conflict_by_id(c.conflict_id)
            if not existing or existing["resolution"] == "RESOLVED":
                continue
            result.append(c.to_dict() | {"resolution":existing["resolution"]})
            for v in json.loads(c.values_json):
                fid = v.get("fact_id")
                if fid:
                    db.execute(
                        "UPDATE facts SET conflict_flag=1 WHERE fact_id=? AND project_id=?",
                        (fid, project_id),
                    )

        db.commit()
        logger.info("[ConflictDetector] Found %d conflicts for project %s", len(conflicts), project_id)
        return result

    except Exception as e:
        logger.warning("[ConflictDetector] Conflict detection failed (non-fatal): %s", e)
        return []
