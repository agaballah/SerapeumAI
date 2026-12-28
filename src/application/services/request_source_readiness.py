"""Hold only requests that explicitly depend on an unready local project file."""
from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from src.application.services.project_readiness import read_intake_readiness
from src.infra.persistence.original_archive import sha256_file
from src.infra.persistence.windows_paths import io_path


def _mentioned(query, value):
    # Match the whole name, not an extension or part of another file's name.
    return re.search(r"(?<![\w./-])" + re.escape(value) + r"(?![\w/-]|\.[\w])", query) is not None


_PROJECT_SOURCE_SCOPE=ContextVar("explicit_project_source_scope",default=())
_REFERENCE_SOURCE_SCOPE=ContextVar("explicit_reference_source_scope",default=())

@contextmanager
def explicit_source_scope(paths, reference_paths=()):
    token=_PROJECT_SOURCE_SCOPE.set(tuple(paths))
    reference_token=_REFERENCE_SOURCE_SCOPE.set(tuple(reference_paths))
    try:yield
    finally:
        _REFERENCE_SOURCE_SCOPE.reset(reference_token)
        _PROJECT_SOURCE_SCOPE.reset(token)

def current_explicit_source_scope():
    return _PROJECT_SOURCE_SCOPE.get()

def current_explicit_reference_scope():
    return _REFERENCE_SOURCE_SCOPE.get()

def selected_reference_source_paths(db,global_db,project_id):
    """Only exact project-selected reference source names may be in scope."""
    if global_db is None:return ()
    import json
    from src.reference_service.reference_manager import ReferenceManager
    manager=ReferenceManager(db)
    active=manager.get_active(project_id)
    if not active or (active.get("meta") or {}).get("project_id")!=project_id:return ()
    out=[]
    for item in active.get("items",[]):
        if item.get("type")!="standard" or item.get("status")!="SELECTED":continue
        row=global_db.get_standard(item["standard_id"])
        if not row:continue
        try:meta=json.loads(row.get("meta") or "{}")
        except (TypeError,ValueError):continue
        if meta.get("source_path") and all(meta.get(k)==item.get(k) for k in ("source_sha256","edition","file_version_id","region","publisher")):
            out.append(meta["source_path"])
    return tuple(out)

def explicit_project_source_hold(db, project_id, root, query, observed_paths=(), *, resolved_paths=None,
                                 reference_sources=(), resolved_reference_paths=None,allow_partial_pdf_review=False,allow_partial_schedule_review=False,allow_partial_workbook_review=False,allow_partial_bid_review=False,allow_partial_positioned_pdf_review=False,allow_partial_ifc_space_review=False,allow_partial_native_revision=False,allow_partial_xer_logic=False,allow_partial_raster_chain=False):
    """Check exact current bytes in the background request thread.

    General references are not looked up here. The only candidates are paths
    observed under this project or paths already in this project database.
    Existing engineering source/edition checks still run on allowed requests.
    """
    root = Path(root).resolve()
    query = query.replace("\\", "/").casefold()
    paths = set(map(str, observed_paths))
    paths.update(str(row[0]) for row in db.execute(
        "SELECT abs_path FROM documents WHERE project_id=?", (project_id,)
    ) if row[0])
    groups = {}
    known_mentions=[]
    for name in paths:
        path = Path(name)
        try:
            relative = path.relative_to(root)
        except ValueError:
            continue
        short = path.name.casefold()
        explicit_absolute=_mentioned(query,path.as_posix().casefold())
        explicit_relative = len(relative.parts)>1 and _mentioned(query,relative.as_posix().casefold())
        if explicit_absolute or explicit_relative or _mentioned(query,short):
            value=path.as_posix().casefold() if explicit_absolute else relative.as_posix().casefold() if explicit_relative else short
            known_mentions.extend(m.span() for m in re.finditer(r"(?<![\w./-])"+re.escape(value)+r"(?![\w/-]|\.[\w])",query))
            matches = groups.setdefault(short, [])
            matches.append((path,relative,explicit_absolute or explicit_relative))
    chosen_references=[]
    reference_names={}
    for path in reference_sources:
        short=str(path).replace("\\","/").rsplit("/",1)[-1].casefold()
        if _mentioned(query,short):
            reference_names.setdefault(short,[]).append(path)
            known_mentions.extend(m.span() for m in re.finditer(r"(?<![\w./-])"+re.escape(short)+r"(?![\w/-]|\.[\w])",query))
    for short,matched in reference_names.items():
        if len(matched)>1 or short in groups:
            return "Several selected project/reference files share this name. Select the exact source: "+short
        chosen_references.extend(matched)
    if resolved_reference_paths is not None:resolved_reference_paths.extend(chosen_references)
    # An explicit unknown file cannot be answered from another file.
    # Remove only already matched exact names before looking for missing ones.
    from src.application.services.project_intake import SOURCE_EXTENSIONS
    residual=list(query)
    for lo,hi in known_mentions:residual[lo:hi]=" "*(hi-lo)
    remaining="".join(residual)
    extensions="|".join(sorted((re.escape(x[1:]) for x in SOURCE_EXTENSIONS),key=len,reverse=True))
    unknown=re.search(r'(?<![\w./-])(?:[^\s"\'<>]+|["\'][^"\'\r\n]+)\.(?:'+extensions+r')(?![\w/-]|\.[\w])',remaining,re.I)
    if unknown:
        return "The explicitly named source is not in the current project: "+unknown.group(0).strip("\"'")+". Open or select the exact project file or pinned reference before asking."
    chosen = {}
    for matches in groups.values():
        scoped = [m for m in matches if m[2]] or matches
        if len(scoped)>1 and not all(m[2] for m in scoped):
            return "Several project files have this name. Specify the folder and file name: " + scoped[0][0].name
        for path, relative, _ in scoped:
            chosen[str(path)] = relative
    if not chosen:
        return None

    from src.application.services.project_intake import SOURCE_EXTENSIONS, authorized_source
    exact = {}
    for path, relative in sorted(chosen.items()):
        if relative.suffix.casefold() not in SOURCE_EXTENSIONS:
            return f"Project source is not supported: {relative.as_posix()}."
        try:
            local = authorized_source(root,path)
            before = Path(io_path(local)).stat()
            digest = sha256_file(local)
            after = Path(io_path(local)).stat()
        except (OSError, ValueError):
            return f"Project source is missing or cannot be read: {relative.as_posix()}."
        if (before.st_size,before.st_mtime_ns,before.st_ctime_ns,before.st_ino) != (
                after.st_size,after.st_mtime_ns,after.st_ctime_ns,after.st_ino):
            return f"Project source is changing or waiting to be read: {relative.as_posix()}."
        exact[path] = digest

    current = read_intake_readiness(db,project_id,exact,enumerated=True)
    for source in current.sources:
        if source.state in {"extracted", "review_required"}:
            continue
        # Exact raw-source reinspection remains possible for an explicitly
        # terminal held scope. Failed/stale/pending fact construction is not
        # a general partial-source waiver.
        review_state="partial" if source.state=="fact_review_required" and source.fact_stage_status=="TERMINAL_EXPLICIT_HOLD" else source.state
        # A current partially read PDF may be inspected for explicitly stored
        # OCR observations, but remains blocked for engineering reliance.
        if allow_partial_pdf_review and review_state=="partial" and chosen[source.path].suffix.casefold()==".pdf":
            continue
        if (allow_partial_bid_review or allow_partial_positioned_pdf_review) and review_state in {"partial","needs_visual"} and chosen[source.path].suffix.casefold()==".pdf":
            # Exact native bid-source skill independently verifies each selected
            # original page, quote, issuer clause and revision. Unread visual
            # content remains held, never general engineering authority.
            native=db.execute("""SELECT 1 FROM pdf_pages p JOIN file_versions fv ON p.file_version_id=fv.file_version_id
                JOIN file_registry fr ON fr.file_id=fv.file_id
                WHERE fr.project_id=? AND fv.source_path=? AND fv.sha256=? AND json_valid(p.metadata_json)
                AND json_extract(p.metadata_json,'$.pdfium_raw_text_manifest.status')='NATIVE_TEXT_CAPTURED' LIMIT 1""",
                (project_id,source.path,exact[source.path])).fetchone()
            if native:continue
        if allow_partial_raster_chain and review_state in {"partial","needs_visual"}:
            from src.application.services.raster_dimension_review import EXTENSIONS
            if chosen[source.path].suffix.casefold() in EXTENSIONS:
                # Manual crop transcription is useful even without OCR. Only
                # an exact current decoded source frame permits guidance or
                # the existing selection-revalidated raster chain skill.
                frame=db.execute("""SELECT 1 FROM pdf_pages p JOIN file_versions fv ON p.file_version_id=fv.file_version_id
                    JOIN file_registry fr ON fr.file_id=fv.file_id
                    WHERE fr.project_id=? AND fv.source_path=? AND fv.sha256=? AND json_valid(p.metadata_json)
                    AND json_extract(p.metadata_json,'$.raster_source_receipt.status')='DECODED_SOURCE_COORDINATE_RECEIPT' LIMIT 1""",
                    (project_id,source.path,exact[source.path])).fetchone()
                if frame:continue
        if allow_partial_native_revision and review_state in {"partial","needs_visual"} and chosen[source.path].suffix.casefold() in {".pdf",".docx"}:
            # The explicit pair workflow checks every native page/record from the
            # protected original; visual and other held content remains held.
            native=db.execute("""SELECT 1 FROM pdf_pages p JOIN file_versions fv ON p.file_version_id=fv.file_version_id
                JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fr.project_id=? AND fv.source_path=? AND fv.sha256=?
                AND json_valid(p.metadata_json) AND (json_extract(p.metadata_json,'$.text_layer_evidence.native.status')='RAW_NATIVE_TEXT'
                    OR json_extract(p.metadata_json,'$.evidence_quality')='NATIVE_LOGICAL') LIMIT 1""",
                (project_id,source.path,exact[source.path])).fetchone()
            if native:continue
        if allow_partial_ifc_space_review and review_state=="partial" and chosen[source.path].suffix.casefold()==".ifc":
            native=db.execute("""SELECT 1 FROM ifc_elements e JOIN file_versions fv ON fv.file_version_id=e.file_version_id
                JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fr.project_id=? AND fv.source_path=? AND fv.sha256=?
                AND ((e.entity_type='IfcSpace' AND e.raw_properties_json LIKE '%native_space_evidence%') OR (e.entity_type='IfcDoor' AND e.raw_properties_json LIKE '%native_door_evidence%')) LIMIT 1""",
                (project_id,source.path,exact[source.path])).fetchone()
            if native:continue # only exact source-bound space handover review
        if allow_partial_workbook_review and review_state=="partial" and chosen[source.path].suffix.casefold()==".xlsx":
            continue # exact selected cells revalidated against the original by the review skill
        if allow_partial_xer_logic and review_state=="partial" and chosen[source.path].suffix.casefold()==".xer":
            # Exact source-specific checklist or explicit XER revision only; both workflows revalidate all native XER rows.
            native=db.execute("""SELECT 1 FROM p6_raw_rows p JOIN file_versions fv ON p.file_version_id=fv.file_version_id
                JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fr.project_id=? AND fv.source_path=? AND fv.sha256=? LIMIT 1""",
                (project_id,source.path,exact[source.path])).fetchone()
            if native:continue
        if allow_partial_schedule_review and review_state=="partial" and chosen[source.path].suffix.casefold() in (".mpp",".xml"):
            # U05 is expressly review-only for saved schedule records. The
            # workflow independently checks the exact version, source and
            # reader receipts; never allow ordinary project reliance.
            import json
            run=db.execute("""SELECT er.diagnostics_json FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id
                JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id)
                WHERE fr.project_id=? AND fv.source_path=? AND fv.sha256=?""",(project_id,source.path,exact[source.path])).fetchone()
            if run and json.loads(run[0] or "{}").get("schedule_status")=="REVIEW_ONLY":continue
        path = chosen[source.path].as_posix()
        labels = {
            "queued": "waiting to be read", "extracting": "still being read",
            "failed": "not readable", "partial": "only partly read",
            "needs_visual": "waiting for visual processing", "unsupported": "not supported",
            "building_facts":"still building current source facts", "fact_review_required":"held for current source fact review",
        }
        return f"Project source is {labels.get(source.state, 'not ready')}: {path}."
    if resolved_paths is not None:resolved_paths.extend(exact)
    return None
