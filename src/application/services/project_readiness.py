"""Read-only mounted project intake state; readiness is not engineering confidence."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

_PENDING = frozenset({"queued", "extracting", "building_facts"})
_USABLE = frozenset({"extracted"})


@dataclass(frozen=True)
class SourceIntakeState:
    path: str
    state: str
    observed_pages: int | None = None
    total_pages: int | None = None
    record_count: int | None = None
    provenance_field_fraction: float | None = None
    structure_unit: str | None = None
    structure_observed: int | None = None
    structure_expected: int | None = None


@dataclass(frozen=True)
class ProjectIntakeReadiness:
    enumerated: bool
    sources: tuple[SourceIntakeState, ...]

    @property
    def dispositioned(self):
        return sum(source.state not in _PENDING for source in self.sources)

    @property
    def chat_ready(self):
        return (self.enumerated and self.dispositioned == len(self.sources)
                and any(source.state in _USABLE for source in self.sources))

    @property
    def review_ready(self):
        # A fully accounted partial-only project can be inspected using exact
        # bounded review routes, not treated as complete project evidence.
        return (self.enumerated and self.dispositioned == len(self.sources)
                and any(source.state in {"partial","review_required","needs_visual","fact_review_required"}
                        for source in self.sources))


def workspace_chat_mode(readiness,initially_ready=False):
    if not readiness or not readiness.enumerated:return "WAITING"
    if readiness.chat_ready:return "READY"
    if readiness.review_ready:return "REVIEW_ONLY"
    if initially_ready and any(s.state=="extracted" for s in readiness.sources):
        return "UPDATING"
    return "WAITING"


def _object(raw):
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _count(value):
    return value if type(value) is int and value >= 0 else None


def read_intake_readiness(db, project_id, inventory, *, enumerated):
    """Interpret the observed scan paths against exact current job/extraction records.

    An earlier completed version cannot satisfy a pending re-ingest. Archived,
    deleted, global and other-project records cannot make the active project ready.
    """
    inventory = dict(inventory)
    ingest, extract, fact_build = {}, {}, {}
    for kind, state, payload in db.execute(
        "SELECT type_name,status,payload_json FROM job_queue "
        "WHERE project_id=? AND type_name IN ('INGEST_FILE','EXTRACT','BUILD_FACTS') ORDER BY rowid",
        (project_id,),
    ):
        data = _object(payload)
        if data.get("is_global"):
            continue
        if kind=="BUILD_FACTS":
            if data.get("builder_type") in ("source_assertion","document") and isinstance(data.get("snapshot_id"),str):
                fact_build[data["snapshot_id"]] = state
            continue
        key = data.get("file_path" if kind == "INGEST_FILE" else "file_version_id")
        if not isinstance(key, str):
            continue
        if kind == "INGEST_FILE":
            ingest[str(Path(key))] = state
        else:
            extract[key] = state

    versions = {}
    for path, version_id, digest, origin in db.execute(
        "SELECT d.abs_path,v.file_version_id,v.sha256,v.source_path "
        "FROM documents d JOIN file_versions v ON v.sha256=d.file_hash "
        "WHERE d.project_id=? ORDER BY v.rowid", (project_id,),
    ):
        if str(Path(path)) == str(Path(origin)):
            versions[str(Path(path))] = (version_id, digest)

    latest = {}
    valid_versions = {pair[0] for pair in versions.values()}
    for version_id, extractor, status, raw in db.execute(
        "SELECT file_version_id,extractor_id,status,diagnostics_json "
        "FROM extraction_runs ORDER BY rowid"
    ):
        if version_id in valid_versions:
            latest[version_id] = extractor, status, _object(raw)

    results = []
    for path, observation in sorted(inventory.items()):
        if observation in {"unsupported", "failed"}:
            results.append(SourceIntakeState(path, observation))
            continue
        version, digest = versions.get(path, (None, None))
        job = ingest.get(path)
        if job in {"PENDING", "RUNNING"} or observation == "queued":
            results.append(SourceIntakeState(path, "queued" if job != "RUNNING" else "extracting"))
            continue
        if job in {"FAILED", "CANCELLED"} and digest != observation:
            results.append(SourceIntakeState(path, "failed"))
            continue
        if not version or digest != observation:
            results.append(SourceIntakeState(path, "queued"))
            continue
        job = extract.get(version)
        extractor, status, meta = latest.get(version, (None, None, {}))
        if job in {"PENDING", "RUNNING"} or status == "RUNNING":
            state = "extracting" if job == "RUNNING" or status == "RUNNING" else "queued"
        elif extractor == "unsupported-format" or meta.get("unsupported_format"):
            state = "unsupported"
        elif job in {"FAILED", "CANCELLED"} or status in {"FAILED", "CANCELLED"}:
            state = "failed"
        elif meta.get("ocr_holds") and not meta.get("ocr_unverified_pages"):
            state = "needs_visual"
        elif status == "PARTIAL":
            state = "partial"
        elif status == "SUCCESS":
            fact_state=fact_build.get(version)
            if fact_state in ("PENDING","RUNNING"):
                state="building_facts"
            elif fact_state in ("FAILED","CANCELLED"):
                state="fact_review_required"
            else:
                state = "review_required" if meta.get("ocr_unverified_pages") else "extracted"
        else:
            state = "queued"
        total = _count(meta.get("pdf_page_count"))
        observed = _count(meta.get("page_count")) if state == "extracted" else None
        if observed is None or total is None or observed > total:
            observed = None
        # Persisted metrics describe the exact extraction run, not accuracy.
        coverage=meta.get("intake_coverage",{})
        if not isinstance(coverage,dict) or state in _PENDING or state in {"failed","unsupported"}:
            coverage={}
        fraction=coverage.get("provenance_field_fraction")
        if type(fraction) not in (int,float) or not 0<=fraction<=1:
            fraction=None
        structure=coverage.get("structure") or {}
        if not isinstance(structure,dict):structure={}
        unit=structure.get("unit")
        seen,expected=_count(structure.get("observed")),_count(structure.get("expected"))
        if unit not in {"PDF_PAGES","DXF_LAYOUT_ENTITIES_VISITED"} or seen is None or expected is None or seen>expected:
            unit=seen=expected=None
        if unit=="PDF_PAGES":
            # Even a held file can have visited all its pages, while information
            # on those pages remains unread or unverified.
            observed,total=seen,expected
        results.append(SourceIntakeState(path,state,observed,total,_count(coverage.get("record_count")),
                                         fraction,unit,seen,expected))
    return ProjectIntakeReadiness(enumerated, tuple(results))
