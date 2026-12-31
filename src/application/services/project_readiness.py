"""Read-only mounted project intake state; readiness is not engineering confidence."""
from __future__ import annotations

import json
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime,timezone

_PENDING = frozenset({"queued", "extracting", "building_facts"})
_USABLE = frozenset({"extracted"})
FACT_BUILDERS=frozenset({"source_assertion","document","bim","schedule","register"})
FACT_STAGE_STATES=frozenset({"NOT_APPLICABLE_SOURCE_ONLY","SOURCE_RECOVERY_PENDING","SOURCE_DISPOSITION_HOLD","PENDING","RUNNING","DEFERRED","FAILED","CANCELLED","TERMINAL_SCOPED_CANDIDATES","TERMINAL_SCOPED_CANDIDATES_WITH_HOLDS","TERMINAL_NO_SCOPED_CANDIDATES","TERMINAL_EXPLICIT_HOLD","MISSING_OR_STALE","UNBOUND_LEGACY"})
# Read a bounded result projection, never materialize arbitrary restored JSON.
MAX_FACT_JOB_RECEIPT_BYTES=8*1024*1024  # existing register report cap is 6 MiB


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
    source_capability_status: str | None = None
    source_capability_held: int | None = None
    source_capability_unknown: int | None = None
    source_recovery_skill_count: int | None = None
    # Internal observation identity for redacted diagnostics. Never serialized to the report.
    source_binding: tuple[str,str,str] | None = field(default=None,repr=False,compare=False)
    fact_builder: str | None = None
    fact_stage_status: str | None = None
    fact_reported_output_count: int | None = None
    pdf_visit: tuple[int,int,int] | None = None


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
    def has_review_holds(self):
        # Chat availability is not complete source or fact qualification.
        return any(source.state!="extracted" for source in self.sources)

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


def expected_fact_builder(path,meta):
    """Only incumbent automatic source-builder routes, not arbitrary semantics."""
    ext=Path(path).suffix.lower()
    if ext==".pdf":return "document"
    if ext in (".docx",".txt",".md",".log"):return "source_assertion"
    if ext==".ifc":return "bim"
    if ext==".xer":return "schedule"
    if ext in (".xlsx",".xlsm"):return "register"
    if ext==".xml" and meta.get("schedule_format")=="MSPDI" and meta.get("source_kind")=="MSPDI_SOURCE" and meta.get("schedule_status")=="REVIEW_ONLY":return "schedule"
    return None

def _time_value(raw):
    if type(raw) in (int,float):return raw
    if isinstance(raw,str):
        try:
            t=datetime.fromisoformat(raw)
            return t.replace(tzinfo=timezone.utc).timestamp() if t.tzinfo is None else t.timestamp()
        except (ValueError,OverflowError,OSError):pass
    return None

def fact_job_disposition(builder,jobs,vid,run_id,assessment_id,started_at,source_status,source_held=False,*,legacy_schema=False,required_source_receipts=None):
    """Select exact current job, not a completed historical version or run.

    Old completed production receipts bind via the exact current raw assessment
    ID. New payloads/results bind explicitly to the source run as well. This is
    a stage disposition, not proof of all expected engineering facts.
    """
    if builder is None:return "NOT_APPLICABLE_SOURCE_ONLY",None
    kinds={builder} if builder!="document" else {"document","source_assertion"}
    for kind,state,payload,result,created in reversed(jobs):
        if kind not in kinds:continue
        explicit=payload.get("source_run_id")
        if explicit is not None and explicit!=run_id:continue
        if state in ("PENDING","RUNNING","DEFERRED","FAILED","CANCELLED"):
            if explicit is None and started_at is not None and (_time_value(created) is None or _time_value(created)<started_at):continue
            return state,None
        if state!="COMPLETED":continue
        if legacy_schema:return "UNBOUND_LEGACY",None
        if result.get("_receipt_state")=="HOLD_INVALID_OR_OVERSIZE":
            if explicit is not None or started_at is None or (_time_value(created) or 0)>=started_at:return "TERMINAL_EXPLICIT_HOLD",None
            continue
        binding=result.get("fact_stage_binding")
        if binding is not None and binding!={"file_version_id":vid,"extraction_run_id":run_id,"builder_type":kind}:continue
        stage=result.get("source_recovery_stage")
        if not isinstance(stage,dict) or stage.get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED" or not assessment_id or assessment_id not in (stage.get("receipt_ids") if isinstance(stage.get("receipt_ids"),list) else []):continue
        if required_source_receipts is not None and not set(required_source_receipts)<=set(stage.get("receipt_ids") or []):continue
        report=result.get("native_mspdi_source_review") or result.get("register_source_review") or result.get("document_statement_coverage") or {}
        if not isinstance(report,dict):return "TERMINAL_EXPLICIT_HOLD",None
        reported=_count(result.get("count"))
        if builder in ("document","source_assertion"):
            def safe_count(key):
                v=result.get(key);return _count(v.get("count")) if isinstance(v,dict) else None
            values=[_count(result.get("source_assertion_count")),safe_count("document_statement_coverage"),safe_count("source_written_quantity_coverage")]
            reported=sum(x for x in values if x is not None) if any(x is not None for x in values) else reported
        if reported is None:return "TERMINAL_EXPLICIT_HOLD",None
        held=source_held or source_status=="PARTIAL" or bool(report.get("holds")) or "HOLD" in str(report.get("status",""))
        # Scope-level explicit holds are not erased by a top-level completed
        # job. Only declared report fields are inspected, no inferred scope.
        for name in ("document_statement_coverage","source_written_quantity_coverage"):
            v=result.get(name)
            if not isinstance(v,dict):continue
            held|=any(isinstance(p,dict) and (p.get("status")=="HOLD" or (_count(p.get("held_groups")) or 0)>0 or (_count(p.get("held_lines")) or 0)>0) for p in (v.get("pages") if isinstance(v.get("pages"),list) else []))
            states=v.get("record_dispositions")
            if isinstance(states,dict):held|=any("HOLD" in k and (_count(n) or 0)>0 for k,n in states.items())
        for sheet in (report.get("sheets") if isinstance(report.get("sheets"),list) else []):
            counts=sheet.get("counts") if isinstance(sheet,dict) else None
            if isinstance(counts,dict):held|=any("HOLD" in k and (_count(n) or 0)>0 for k,n in counts.items())
        if reported==0:return ("TERMINAL_EXPLICIT_HOLD" if held else "TERMINAL_NO_SCOPED_CANDIDATES"),0
        return ("TERMINAL_SCOPED_CANDIDATES_WITH_HOLDS" if held else "TERMINAL_SCOPED_CANDIDATES"),reported
    return ("UNBOUND_LEGACY" if legacy_schema else "MISSING_OR_STALE"),None

def pdf_visit_info(meta,state):
    event=meta.get("pdf_visit" if state=="extracting" else "last_pdf_visit" if state=="failed" else "")
    if not isinstance(event,dict) or event.get("committed") is not False:return None
    page,visited,total=(event.get(k) for k in ("page","visited","total"))
    if any(type(n) is not int for n in (page,visited,total)) or not 1<=page<=total<=4096:return None
    if (event.get("phase"),visited) not in (("PAGE_STARTED",page-1),("PAGE_VISITED",page)):return None
    return page,visited,total


def read_intake_readiness(db, project_id, inventory, *, enumerated):
    """Interpret the observed scan paths against exact current job/extraction records.

    An earlier completed version cannot satisfy a pending re-ingest. Archived,
    deleted, global and other-project records cannot make the active project ready.
    """
    inventory = dict(inventory)
    ingest, extract, fact_build = {}, {}, {}
    jobcols={r[1] for r in db.execute("PRAGMA table_info(job_queue)")}
    result_col=f"CASE WHEN typeof(result_json)='text' AND length(CAST(result_json AS BLOB))<={MAX_FACT_JOB_RECEIPT_BYTES} THEN result_json END" if "result_json" in jobcols else "NULL"
    created_col="created_at" if "created_at" in jobcols else "NULL"
    result_state_col=f"CASE WHEN result_json IS NULL THEN 'MISSING' WHEN typeof(result_json)='text' AND length(CAST(result_json AS BLOB))<={MAX_FACT_JOB_RECEIPT_BYTES} THEN 'BOUNDED' ELSE 'HOLD' END" if "result_json" in jobcols else "'MISSING'"
    for kind, state, payload,raw_result,created,result_state in db.execute(
        f"SELECT type_name,status,CASE WHEN typeof(payload_json)='text' AND length(CAST(payload_json AS BLOB))<=1048576 THEN payload_json END,{result_col},{created_col},{result_state_col} FROM job_queue "
        "WHERE project_id=? AND type_name IN ('INGEST_FILE','EXTRACT','BUILD_FACTS') ORDER BY rowid",
        (project_id,),
    ):
        data = _object(payload)
        if data.get("is_global"):
            continue
        if kind=="BUILD_FACTS":
            if data.get("builder_type") in FACT_BUILDERS and isinstance(data.get("snapshot_id"),str):
                result=_object(raw_result)
                if result_state=="HOLD" or result_state=="BOUNDED" and not result:result={"_receipt_state":"HOLD_INVALID_OR_OVERSIZE"}
                fact_build.setdefault(data["snapshot_id"],[]).append((data["builder_type"],state,data,result,created))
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
    # Older minimal/legacy run registries have no immutable run ID. They can
    # still show readiness, but cannot claim a bound recovery diagnostic.
    runcols={r[1] for r in db.execute("PRAGMA table_info(extraction_runs)")};has_run_id="run_id" in runcols
    run_column="run_id" if has_run_id else "NULL AS run_id"
    start_column="started_at" if "started_at" in runcols else "NULL"
    for version_id, extractor, status, raw, run_id,started_at in db.execute(
        f"SELECT file_version_id,extractor_id,status,diagnostics_json,{run_column},{start_column} "
        "FROM extraction_runs ORDER BY rowid"
    ):
        if version_id in valid_versions:
            latest[version_id] = extractor, status, _object(raw), run_id,started_at

    # Presentation only: show current source recovery pending/held, never
    # pretend a raw OCR candidate closes extraction completeness.
    recovery={};capability={};assessment_ids={};required_receipts={}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_recovery_receipts'").fetchone():
        from src.application.services.source_recovery import MAX_RECEIPT_BYTES,receipt_envelope
        for stored in db.execute("""SELECT s.receipt_id,s.project_id,s.file_version_id,s.extraction_run_id,
            s.source_sha256,s.page_no,s.kind,s.input_sha256,s.status,
            CASE WHEN typeof(s.payload_json)='text' AND length(CAST(s.payload_json AS BLOB))<=?
                 THEN s.payload_json END AS payload_json,s.payload_sha256
            FROM source_recovery_receipts s WHERE s.project_id=? AND s.kind='ASSESSMENT' AND s.extraction_run_id=(
              SELECT run_id FROM extraction_runs WHERE file_version_id=s.file_version_id ORDER BY rowid DESC LIMIT 1)
            ORDER BY s.rowid""",(MAX_RECEIPT_BYTES,project_id)):
            row=dict(stored);vid=row["file_version_id"];rid=row["extraction_run_id"];status=row["status"]
            recovery.pop(vid,None);capability.pop(vid,None);assessment_ids.pop(vid,None);required_receipts.pop(vid,None)  # only latest assessment governs current display
            try:payload=receipt_envelope(row)
            except ValueError:
                recovery[vid]="held";capability[vid]=("SOURCE_RECEIPT_DIGEST_HOLD",None,None,None);continue
            assessment_ids[vid]=row["receipt_id"]
            contract=payload.get("body",{}).get("capability_contract")
            if isinstance(contract,dict):
                states=[c.get("state") for c in contract.get("capabilities",[]) if isinstance(c,dict)]
                unknown=states.count("REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT")
                held=sum(x in ("OBSERVED_COUNT_MISMATCH_HOLD","SOURCE_MANIFEST_OR_CHUNK_HOLD","SOURCE_SCOPE_HOLD","EXPLICIT_SOURCE_GAP") for x in states)
                capability[vid]=(status,held,unknown,len(contract.get("eligible_approved_skills",[])))
                if status=="SOURCE_CUSTODY_MISMATCH_HOLD":recovery[vid]="held"
            required={(e["page"],e.get("input_sha256")) for e in payload.get("body",{}).get("entries",[]) if e.get("eligible_skills")}
            from src.application.services.pdf_render_command_review import legacy_fact_receipt,STATUS as RENDER_STATUS
            paint_receipts=[];paint_invalid=False
            for extra in db.execute("""SELECT receipt_id,project_id,file_version_id,extraction_run_id,source_sha256,page_no,kind,input_sha256,status,
                    CASE WHEN typeof(payload_json)='text' AND length(CAST(payload_json AS BLOB))<=? THEN payload_json END AS payload_json,payload_sha256
                    FROM source_recovery_receipts WHERE file_version_id=? AND extraction_run_id=? AND status=?""",(MAX_RECEIPT_BYTES,vid,rid,RENDER_STATUS)):
                try:
                    x=dict(extra);x["payload"]=receipt_envelope(x,ident=payload["source"])
                    if legacy_fact_receipt(db,payload["source"],x):paint_receipts.append(x["receipt_id"])
                except (ValueError,TypeError,KeyError):paint_invalid=True;break
            if paint_invalid:
                recovery[vid]="held";capability[vid]=("SOURCE_RECEIPT_DIGEST_HOLD",None,None,None);continue
            if not required:
                if paint_receipts:required_receipts[vid]=paint_receipts
                continue
            latest_dispositions={}
            for n,inp,state,receipt_id in db.execute("SELECT page_no,input_sha256,status,receipt_id FROM source_recovery_receipts WHERE file_version_id=? AND extraction_run_id=? AND kind='DISPOSITION' ORDER BY rowid",(vid,rid)):
                if (n,inp) in required:latest_dispositions[(n,inp)]=(state,receipt_id)
            invalid_disposition=False
            for _,receipt_id in latest_dispositions.values():
                saved=db.execute("""SELECT receipt_id,project_id,file_version_id,extraction_run_id,source_sha256,page_no,kind,input_sha256,status,
                    CASE WHEN typeof(payload_json)='text' AND length(CAST(payload_json AS BLOB))<=? THEN payload_json END AS payload_json,payload_sha256
                    FROM source_recovery_receipts WHERE receipt_id=?""",(MAX_RECEIPT_BYTES,receipt_id)).fetchone()
                try:
                    if not saved:raise ValueError("Missing exact current source disposition")
                    receipt_envelope(dict(saved),ident=payload["source"])
                except ValueError:invalid_disposition=True;break
            if invalid_disposition:
                recovery[vid]="held";capability[vid]=("SOURCE_RECEIPT_DIGEST_HOLD",None,None,None);continue
            done={key for key,(state,_) in latest_dispositions.items() if state!="PENDING_NATIVE_CONTINUATION" and not (status=="PENDING_APPROVED_RECOVERY" and state=="MODEL_UNAVAILABLE_HOLD")}
            required_receipts[vid]=[latest_dispositions[k][1] for k in done]+paint_receipts
            recovery[vid]="pending" if status=="PENDING_APPROVED_RECOVERY" and not required<=done else "held"
            # Assessment is historical, not the current source disposition.
            if status=="PENDING_APPROVED_RECOVERY" and required<=done and capability.get(vid):
                _,held,unknown,skills=capability[vid]
                capability[vid]=("SOURCE_RECOVERY_DISPOSITION_RECORDED_REVIEW_ONLY",held,unknown,skills)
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
        extractor, status, meta, run_id,started_at = latest.get(version, (None, None, {}, None,None))
        if job in {"PENDING", "RUNNING"}:
            state = "extracting" if job == "RUNNING" else "queued"
        elif job in {"FAILED", "CANCELLED"} or status in {"FAILED", "CANCELLED"}:
            state = "failed"
        elif isinstance(status,str) and status.startswith("RUNNING"):
            # A run may die before writing its terminal receipt. Only a live
            # queue job can establish active extraction; never spin forever.
            state = "failed"
        elif extractor == "unsupported-format" or meta.get("unsupported_format"):
            state = "unsupported"
        elif meta.get("ocr_holds") and not meta.get("ocr_unverified_pages"):
            state = "needs_visual"
        elif status == "PARTIAL":
            state = "partial"
        elif status == "SUCCESS":state = "review_required" if meta.get("ocr_unverified_pages") else "extracted"
        else:state = "queued"
        builder=expected_fact_builder(path,meta);fact_status=None;fact_count=None
        if status in ("SUCCESS","PARTIAL") and state not in {"queued","extracting","failed","unsupported"}:
            if recovery.get(version)=="pending":
                state="extracting";fact_status="SOURCE_RECOVERY_PENDING" if builder else "NOT_APPLICABLE_SOURCE_ONLY"
            elif builder and (meta.get("source_recovery_assessment_hold") or capability.get(version,(None,))[0] in ("SOURCE_CUSTODY_MISMATCH_HOLD","SOURCE_RECEIPT_DIGEST_HOLD")):
                state="fact_review_required";fact_status="SOURCE_DISPOSITION_HOLD"
            else:
                fact_status,fact_count=fact_job_disposition(builder,fact_build.get(version,[]),version,run_id,assessment_ids.get(version),_time_value(started_at),status,
                    source_held=recovery.get(version)=="held",legacy_schema=not has_run_id or "result_json" not in jobcols,required_source_receipts=required_receipts.get(version))
                if fact_status in ("PENDING","RUNNING","DEFERRED"):state="building_facts"
                elif fact_status in ("FAILED","CANCELLED","MISSING_OR_STALE","TERMINAL_EXPLICIT_HOLD"):state="fact_review_required"
                elif recovery.get(version)=="held" and state=="extracted":state="review_required"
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
                                         fraction,unit,seen,expected,*capability.get(version,(None,None,None,None)),source_binding=(version,digest,run_id) if run_id else None,fact_builder=builder,fact_stage_status=fact_status,fact_reported_output_count=fact_count,pdf_visit=pdf_visit_info(meta,state)))
    return ProjectIntakeReadiness(enumerated, tuple(results))
