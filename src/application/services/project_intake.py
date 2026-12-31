"""Project-scoped local intake discovery. No network or original writes."""
from __future__ import annotations

import os
import stat
import threading
import uuid
import json
import shutil
from pathlib import Path

from src.infra.persistence.original_archive import sha256_file
from src.infra.persistence.windows_paths import io_path

SOURCE_EXTENSIONS = frozenset(
    ".xer .ifc .mpp .pdf .dxf .doc .docx .pptx .xls .xlsx .xlsm .txt .md .log .json .xml .yaml .yml .csv .tsv .png .jpg .jpeg .bmp .tif .tiff .webp .ppt .dwg .dgn .rvt .rfa .nwd .nwc .skp .3dm .glb .gltf .zip .rar .7z".split()
)

def is_link(path):
    """Reject symbolic links and Windows reparse points (including junctions)."""
    info = os.lstat(io_path(path))
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024)
    )

PROJECT_OUTPUTS = ("Working", "Deliverables")
_OUTPUT_KEYS = frozenset(name.casefold() for name in PROJECT_OUTPUTS)


def project_output_folders(root):
    """Create only the two project output folders; reuse real existing folders."""
    root = Path(root).resolve(strict=True)
    existing = {}
    for child in root.iterdir():
        key = child.name.casefold()
        if key not in _OUTPUT_KEYS:
            continue
        if key in existing or is_link(child) or not child.is_dir():
            raise ValueError(f"Project output name is occupied or unsafe: {child.name}")
        existing[key] = child
    outputs = {name: existing.get(name.casefold(), root / name) for name in PROJECT_OUTPUTS}
    for child in outputs.values():
        child.mkdir(exist_ok=True)
        if is_link(child) or child.resolve().parent != root:
            raise ValueError(f"Unsafe project output folder: {child.name}")
    return outputs


def authorized_source(root, path):
    root = Path(root).resolve(strict=True)
    path = Path(os.path.abspath(path))
    relative = path.relative_to(root)
    if not relative.parts or any(p.casefold() == ".serapeum" for p in relative.parts):
        raise ValueError("Outside source scope")
    if relative.parts[0].casefold() in _OUTPUT_KEYS:
        raise ValueError("Project outputs are not intake sources")
    current = root
    for part in relative.parts:
        current = current / part
        if is_link(current):
            raise ValueError("Linked source outside automatic intake policy")
        if Path(io_path(current)).is_dir() and Path(io_path(current / ".serapeum")).exists():
            raise ValueError("Separate project workspace")
    if not Path(io_path(path)).is_file():
        raise ValueError("Not a source file")
    return path

def recoverable_disk_extractions(db,project_id):
    """Reopen only a known, exact disk-space failure once when space recovers.

    Never reschedule a successful/partial source or auto-retry unrelated reader
    failure, cancelled work, or an earlier resource retry. Per-version job ID
    is the persistent one-attempt receipt, including across restarts.
    """
    try:
        if shutil.disk_usage(db.root_dir).free < 1024*1024*1024:return {}
    except OSError:return {}
    latest={}
    for payload,status in db.execute("SELECT payload_json,status FROM job_queue WHERE project_id=? AND type_name='EXTRACT' ORDER BY rowid",(project_id,)):
        try:latest[json.loads(payload)["file_version_id"]]=status
        except (ValueError,KeyError,TypeError):continue
    attempted={r[0] for r in db.execute("SELECT job_id FROM job_queue WHERE project_id=? AND type_name='INGEST_FILE' AND job_id LIKE 'retry_disk_%'",(project_id,))}
    recoverable={}
    for path,digest,vid,ext,status,raw in db.execute("""SELECT d.abs_path,d.file_hash,v.file_version_id,v.file_ext,er.status,er.diagnostics_json
        FROM documents d JOIN file_versions v ON v.source_path=d.abs_path AND v.sha256=d.file_hash
        JOIN file_registry fr ON fr.file_id=v.file_id AND fr.project_id=d.project_id
        JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=v.file_version_id)
        WHERE d.project_id=? AND er.status='FAILED'""",(project_id,)):
        if str(ext).lower()!='.pdf' or latest.get(vid)!='FAILED' or 'retry_disk_'+vid in attempted:continue
        try:
            details=json.loads(raw or '{}')
            if not isinstance(details,dict):continue
            error=str(details.get('error','')).casefold()
        except (ValueError,TypeError):continue
        if any(marker in error for marker in ('pdf temporary staging disk budget exceeded','pdf staging disk-space limit','pdf temporary staging disk-space limit')):
            recoverable[str(Path(path))]=(digest,vid)
    return recoverable


class ProjectIntake:
    """Single mounted project scan; cache only successful observations in this session.

    Initial/reopened scan hashes bytes to compare with persisted registry. Subsequent
    automatic scans inspect metadata and hash newly observed or changed paths. Manual
    sync always rehashes. Historical archives are retained on rename/removal.
    """
    def __init__(self, root, project_id, manager):
        self.root = Path(root).resolve(strict=True)
        self.project_id = project_id
        self.manager = manager
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self._seen = {}
        self._digests = {}

    def close(self):
        self.stop_event.set()

    def scan(self, *, manual=False):
        from src.application.jobs.ingest_file_job import IngestFileJob

        def stopped():
            return self.stop_event.is_set() or (not manual and self.pause_event.is_set())
        db = self.manager.db_manager
        rows = db.execute(
            "SELECT abs_path,file_hash FROM documents WHERE project_id=?",
            (self.project_id,),
        ).fetchall()
        registered = {str(Path(row[0])): row[1] for row in rows}
        jobs = db.execute(
            "SELECT payload_json,status FROM job_queue WHERE project_id=? AND type_name='INGEST_FILE' ORDER BY rowid",
            (self.project_id,),
        ).fetchall()
        ongoing, last = set(), {}
        for payload, status in jobs:
            try:
                data = json.loads(payload)
                if data.get("is_global"):
                    continue
                path = str(Path(data["file_path"]))
                last[path] = status
                if status in ("PENDING", "RUNNING"):
                    ongoing.add(path)
            except (ValueError, KeyError, TypeError):
                continue
        # Explicit Sync retries failed extraction for unchanged archived bytes;
        # it must not rerun accepted files or keep automatically looping failures.
        failed_extractions = set()
        if manual:
            extract_states = {}
            for payload, status in db.execute(
                "SELECT payload_json,status FROM job_queue WHERE project_id=? AND type_name='EXTRACT' ORDER BY rowid",
                (self.project_id,),
            ).fetchall():
                try:
                    extract_states[json.loads(payload)["file_version_id"]] = status
                except (ValueError, KeyError, TypeError):
                    continue
            for path, digest, version_id in db.execute(
                "SELECT d.abs_path,d.file_hash,v.file_version_id FROM documents d JOIN file_versions v "
                "ON v.source_path=d.abs_path AND v.sha256=d.file_hash WHERE d.project_id=?",
                (self.project_id,),
            ).fetchall():
                if extract_states.get(version_id) in ("FAILED", "CANCELLED"):
                    failed_extractions.add((path,digest))
        disk_recoverable={} if manual else recoverable_disk_extractions(db,self.project_id)
        found, blocked = set(), []
        inventory, walk_failed = {}, False
        count = 0
        ocr_ready = None
        def walk_error(exc):
            nonlocal walk_failed
            walk_failed = True
            blocked.append(str(exc))
        walk_root = Path(io_path(self.root))
        for native_parent, dirs, files in os.walk(walk_root, followlinks=False, onerror=walk_error):
            parent = self.root / Path(native_parent).relative_to(walk_root)
            if stopped():
                break
            for name in dirs[:]:
                path = Path(parent) / name
                if name.casefold() == ".serapeum" or (Path(parent) == self.root and name.casefold() in _OUTPUT_KEYS):
                    dirs.remove(name)
                    continue
                try:
                    if is_link(path) or Path(io_path(path / ".serapeum")).exists():
                        dirs.remove(name)
                        blocked.append(str(path) + " (linked or separate workspace)")
                except OSError as exc:
                    walk_failed = True
                    dirs.remove(name)
                    blocked.append(str(exc))
            for name in files:
                if stopped():
                    break
                if name.startswith((".", "~$")) or not Path(name).suffix:
                    continue
                path = Path(parent) / name
                key = str(path)
                found.add(key)
                try:
                    authorized_source(self.root, path)
                    if path.suffix.lower() not in SOURCE_EXTENSIONS:
                        inventory[key] = "unsupported"
                        continue
                    info = Path(io_path(path)).stat()
                    signature = (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)
                    disk_candidate=disk_recoverable.get(key)
                    # The exact reader staging and persistent DB both need
                    # headroom; the reader's own cap remains authoritative.
                    disk_ready=bool(disk_candidate and shutil.disk_usage(db.root_dir).free>=max(1024**3,2*info.st_size+128*1024**2))
                    if not manual and not disk_ready and self._seen.get(key) == signature and key in self._digests:
                        inventory[key] = self._digests[key]
                        continue
                    digest = sha256_file(path)
                    after = Path(io_path(path)).stat()
                    if signature != (after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_ino):
                        blocked.append(key + " (changing; retry next scan)")
                        inventory[key] = "queued"
                        continue
                    inventory[key] = digest
                    if key in ongoing:
                        continue
                    # An unchanged accepted original does not acquire another
                    # ingestion job on reopen. Failed/cancelled jobs stay visible;
                    # manual Sync can retry them without changing source bytes.
                    retry_native = False
                    if path.suffix.lower() in (".dwg",".rvt",".rfa",".mpp") and registered.get(key)==digest:
                        from src.engine.extractors.native_reader import retry_needed
                        prior=db.execute("SELECT er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id WHERE fv.source_path=? AND fv.sha256=? AND er.status='PARTIAL' ORDER BY er.rowid DESC LIMIT 1",(key,digest)).fetchone()
                        retry_native=bool(prior and retry_needed(path.suffix.lower(),json.loads(prior[0] or "{}")))
                        if path.suffix.lower()==".mpp" and prior:
                            from src.engine.extractors.mpxj_wrapper import retry_mpp
                            retry_native=retry_mpp(json.loads(prior[0] or "{}"))
                    # Only previously successful XER versions missing the newly
                    # introduced immutable raw-row evidence need requalification.
                    retry_xer_raw = False
                    if path.suffix.lower() == ".xer" and registered.get(key) == digest:
                        retry_xer_raw = bool(db.execute(
                            """SELECT 1 FROM file_versions fv
                               WHERE fv.source_path=? AND fv.sha256=?
                               AND (SELECT er.status FROM extraction_runs er WHERE er.file_version_id=fv.file_version_id ORDER BY er.rowid DESC LIMIT 1)='SUCCESS'
                               AND NOT EXISTS (SELECT 1 FROM p6_raw_rows rr WHERE rr.file_version_id=fv.file_version_id)
                               ORDER BY fv.imported_at DESC LIMIT 1""",(key,digest)).fetchone())
                    # Upgrade incomplete native inventory or a V7 receipt
                    # that predates authored attachment observations.
                    retry_dgn_raw = False
                    if path.suffix.lower() == ".dgn" and registered.get(key) == digest:
                        from importlib.util import find_spec
                        prior=db.execute("SELECT er.status,er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id WHERE fv.source_path=? AND fv.sha256=? ORDER BY er.rowid DESC LIMIT 1",(key,digest)).fetchone()
                        if prior and prior[0] in ("SUCCESS","PARTIAL") and find_spec("ezdgn") is not None:
                            receipt=json.loads(prior[1] or "{}")
                            from src.document_processing.dgn_v7_reference_source import needs_reference_backfill
                            retry_dgn_raw=receipt.get("dgn_status")=="read_only" and (receipt.get("native_inventory_version",0)<3 or needs_reference_backfill(receipt))
                    # Recover an earlier frozen legacy DOC body hold once
                    # using the now-available native source path.
                    retry_doc_main = False
                    if path.suffix.lower()==".doc" and registered.get(key)==digest:
                        from src.engine.extractors.legacy_doc_fields import needs_main_story_backfill
                        prior=db.execute("SELECT er.status,er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id WHERE fv.source_path=? AND fv.sha256=? ORDER BY er.rowid DESC LIMIT 1",(key,digest)).fetchone()
                        retry_doc_main=bool(prior and prior[0]=="PARTIAL" and needs_main_story_backfill(json.loads(prior[1] or "{}")))
                    # Upgrade a previously archive-only legacy PPT once,
                    # not accepted native or existing converted evidence.
                    retry_ppt_raw=False
                    if path.suffix.lower()==".ppt" and registered.get(key)==digest:
                        from src.engine.extractors.legacy_ppt_source import needs_native_ppt_backfill
                        prior=db.execute("SELECT er.status,er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id WHERE fv.source_path=? AND fv.sha256=? ORDER BY er.rowid DESC LIMIT 1",(key,digest)).fetchone()
                        retry_ppt_raw=bool(prior and prior[0]=="PARTIAL" and needs_native_ppt_backfill(json.loads(prior[1] or "{}")))
                    # An existing visual hold can become readable after
                    # the local OCR runtime is repaired. Retry on first
                    # observation or explicit Sync; never poll unchanged
                    # known holds or re-run accepted extraction.
                    retry_ocr = False
                    if path.suffix.lower() in (".pdf",".png",".jpg",".jpeg",".bmp",".tif",".tiff",".webp") and registered.get(key)==digest:
                        from src.engine.extractors.local_ocr import missing_runtime_hold,ready as local_ocr_ready
                        prior=db.execute("SELECT er.status,er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id WHERE fv.source_path=? AND fv.sha256=? ORDER BY er.rowid DESC LIMIT 1",(key,digest)).fetchone()
                        if prior and prior[0]=="PARTIAL" and missing_runtime_hold(json.loads(prior[1] or "{}")):
                            if ocr_ready is None:ocr_ready=local_ocr_ready()
                            retry_ocr=bool(ocr_ready)
                    # One migration for old CSV readers that assumed comma.
                    # Inspect only existing receipt metadata; the protected
                    # reader performs the actual corrected source read.
                    retry_delimited=False
                    if path.suffix.lower()==".csv" and registered.get(key)==digest:
                        from src.engine.extractors.structured_source import needs_delimited_backfill
                        version=db.execute("SELECT file_version_id FROM file_versions WHERE source_path=? AND sha256=? ORDER BY rowid DESC LIMIT 1",(key,digest)).fetchone()
                        retry_delimited=bool(version and needs_delimited_backfill(db,version[0]))
                    retry_xml_encoding=False
                    if path.suffix.lower()==".xml" and registered.get(key)==digest:
                        from src.engine.extractors.structured_source import needs_xml_encoding_backfill
                        version=db.execute("SELECT file_version_id FROM file_versions WHERE source_path=? AND sha256=? ORDER BY rowid DESC LIMIT 1",(key,digest)).fetchone()
                        retry_xml_encoding=bool(version and needs_xml_encoding_backfill(db,version[0]))
                    retry_struct_location=False
                    if path.suffix.lower() in (".json",".yaml",".yml") and registered.get(key)==digest:
                        from src.engine.extractors.structured_source import needs_location_backfill
                        version=db.execute("SELECT file_version_id FROM file_versions WHERE source_path=? AND sha256=? ORDER BY rowid DESC LIMIT 1",(key,digest)).fetchone()
                        retry_struct_location=bool(version and needs_location_backfill(db,version[0]))
                    retry_text=False
                    if path.suffix.lower() in (".txt",".md",".log") and registered.get(key)==digest:
                        from src.engine.extractors.structured_source import needs_text_encoding_backfill
                        from src.application.services.literal_source_index import needs_text_line_index_backfill
                        version=db.execute("SELECT file_version_id FROM file_versions WHERE source_path=? AND sha256=? ORDER BY rowid DESC LIMIT 1",(key,digest)).fetchone()
                        retry_text=bool(version and (needs_text_encoding_backfill(db,version[0]) or needs_text_line_index_backfill(db,version[0])))
                    retry_excel_notes=False
                    if path.suffix.lower() in (".xlsx",".xlsm") and registered.get(key)==digest:
                        from src.engine.extractors.excel_note_source import needs_backfill
                        prior=db.execute("SELECT er.status,er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id WHERE fv.source_path=? AND fv.sha256=? ORDER BY er.rowid DESC LIMIT 1",(key,digest)).fetchone()
                        retry_excel_notes=bool(prior and prior[0] in ("SUCCESS","PARTIAL") and needs_backfill(json.loads(prior[1] or "{}")))
                    retry_pdf_clip=False
                    retry_pdf_viewport=False
                    if path.suffix.lower()==".pdf" and registered.get(key)==digest:
                        from src.engine.extractors.pdf_source_text_operands import needs_pdf_clip_backfill
                        version=db.execute("SELECT file_version_id FROM file_versions WHERE source_path=? AND sha256=? ORDER BY rowid DESC LIMIT 1",(key,digest)).fetchone()
                        retry_pdf_clip=bool(version and needs_pdf_clip_backfill(db,version[0]))
                        from src.engine.extractors.pdf_viewport_evidence import needs_viewport_backfill
                        retry_pdf_viewport=bool(version and needs_viewport_backfill(db,version[0]))
                    retry_disk=bool(disk_ready and disk_candidate[0]==digest and registered.get(key)==digest)
                    retry_extract = (key, digest) in failed_extractions or retry_disk
                    if registered.get(key) != digest or retry_native or retry_xer_raw or retry_dgn_raw or retry_doc_main or retry_ppt_raw or retry_ocr or retry_delimited or retry_xml_encoding or retry_struct_location or retry_text or retry_pdf_clip or retry_pdf_viewport or retry_excel_notes or retry_extract or (manual and last.get(key) in ("FAILED","CANCELLED")):
                        if stopped():
                            break
                        self.manager.submit(IngestFileJob(
                            "retry_disk_"+disk_candidate[1] if retry_disk else "scan_" + uuid.uuid4().hex, self.project_id, key,
                            str(path.relative_to(self.root)), force=retry_extract, authorized_root=str(self.root)))
                        ongoing.add(key)  # no fact-only backfill until the queued ingest resolves current source
                        count += 1
                    self._seen[key] = signature
                    self._digests[key] = digest
                except (OSError, ValueError) as exc:
                    inventory[key] = "failed"
                    blocked.append(key + ": " + str(exc))
        # Missing is an observation, not an instruction to erase evidence.
        missing = []
        for key in registered:
            try:
                Path(key).relative_to(self.root)
            except ValueError:
                continue
            if key not in found and not Path(io_path(key)).exists():
                missing.append(key)
                self._seen.pop(key, None)
                self._digests.pop(key, None)
        # An upgraded project can already have fully extracted originals but
        # lack the new deterministic fact pass. Reuse its current extraction
        # rows and persistent job queue; never re-ingest just for facts.
        fact_count = 0
        recovery_count = 0
        if not stopped():
            from src.application.jobs.build_facts_job import BuildFactsJob
            pending, accepted, failed = set(), set(), set()
            statement_backfill=set()
            for payload,status in db.execute("""
                SELECT payload_json,status FROM job_queue WHERE project_id=?
                AND type_name='EXTRACT' AND status IN ('PENDING','RUNNING')
                """,(self.project_id,)):
                try:
                    pending.add(json.loads(payload)["file_version_id"])
                except (TypeError,ValueError,KeyError):
                    continue
            for payload,status,result in db.execute("""
                SELECT payload_json,status,result_json FROM job_queue
                WHERE project_id=? AND type_name='BUILD_FACTS' ORDER BY rowid
                """,(self.project_id,)):
                try:
                    data=json.loads(payload or "{}")
                    if data.get("builder_type") not in ("document","source_assertion"):
                        continue
                    version=data["snapshot_id"]
                    if status in ("PENDING","RUNNING"):
                        pending.add(version)
                    elif status=="COMPLETED":
                        payload=json.loads(result or "{}")
                        if payload.get("source_assertion_v1") and payload.get("source_written_quantity_v1"):
                            ext=db.execute("SELECT file_ext FROM file_versions WHERE file_version_id=?",(version,)).fetchone()
                            latest=db.execute("SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(version,)).fetchone()
                            receipt=payload.get("source_written_quantity_coverage") or {}
                            statement_receipt=payload.get("document_statement_coverage") or {}
                            if ext:
                                kind=ext[0].lower()
                                if kind==".pdf" and latest and receipt.get("source_run_id")==latest[0]:statement_backfill.add(version)
                                if kind==".docx" and latest and (receipt.get("source_run_id")==latest[0] or receipt.get("status")=="OUTSIDE_NATIVE_PDF_SCOPE" and db.execute("SELECT count(*) FROM extraction_runs WHERE file_version_id=?",(version,)).fetchone()[0]==1):statement_backfill.add(version)
                                if kind not in (".pdf",".docx") or latest and payload.get("document_statement_observations_v1") and statement_receipt.get("source_run_id")==latest[0] and ((kind==".pdf" and receipt.get("source_run_id")==latest[0] and statement_receipt.get("status")=="EXACT_NATIVE_SOURCE_GROUP_OBSERVATIONS_REVIEW_ONLY") or (kind==".docx" and statement_receipt.get("status")=="EXACT_NATIVE_WORD_GROUP_OBSERVATIONS_REVIEW_ONLY")):
                                    accepted.add(version)
                    elif status in ("FAILED","CANCELLED"):
                        failed.add(version)
                except (TypeError,ValueError,KeyError,AttributeError):
                    continue
            for path,digest,version in db.execute("""
                SELECT DISTINCT d.abs_path,d.file_hash,fv.file_version_id
                FROM documents d JOIN file_versions fv ON fv.source_path=d.abs_path AND fv.sha256=d.file_hash
                JOIN file_registry fr ON fr.file_id=fv.file_id AND fr.project_id=d.project_id
                WHERE d.project_id=? AND fv.file_ext IN ('.pdf','.docx','.txt','.md','.log')
                AND (SELECT status FROM extraction_runs WHERE file_version_id=fv.file_version_id
                     ORDER BY rowid DESC LIMIT 1) IN ('SUCCESS','PARTIAL')
                """,(self.project_id,)):
                if (stopped() or str(Path(path)) in ongoing or inventory.get(str(Path(path)))!=digest
                        or version in pending or version in accepted
                        or (version in failed and not manual)):
                    continue
                if Path(path).suffix.lower()==".pdf":
                    from src.application.services.source_recovery import pending_native_continuation
                    try:source_pending=pending_native_continuation(db,version)
                    except (ValueError,OSError,RuntimeError,TypeError,KeyError):
                        continue  # exact source/receipt unavailable; no premature fact backfill
                    if source_pending:
                        active=db.execute("""SELECT 1 FROM job_queue WHERE project_id=? AND type_name='ANALYZE_DOC'
                            AND status IN ('PENDING','RUNNING','DEFERRED') AND json_extract(payload_json,'$.file_version_id')=? LIMIT 1""",(self.project_id,version)).fetchone()
                        if active and getattr(self.manager,"managed_recovery_mode",lambda:False)():
                            self.manager.queue.qualify_pending_source_recovery(self.project_id,version)
                        if not active:
                            from src.application.jobs.analyze_doc_job import AnalyzeDocJob
                            did=db.execute("SELECT doc_id FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(self.project_id,path,digest)).fetchone()
                            if did:self.manager.submit(AnalyzeDocJob("recover_resume_"+uuid.uuid4().hex[:8],self.project_id,did[0],file_version_id=version,source_recovery_only=getattr(self.manager,"managed_recovery_mode",lambda:False)()))
                        pending.add(version)
                        continue
                self.manager.submit(BuildFactsJob("assert_backfill_"+uuid.uuid4().hex,
                    self.project_id,"source_assertion",version,statement_only=version in statement_backfill,
                    source_run_id=db.execute("SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(version,)).fetchone()[0]))
                pending.add(version)
                fact_count+=1
            register_pending=set();register_accepted=set();register_failed=set()
            for payload,status,result in db.execute("""SELECT payload_json,status,result_json FROM job_queue
                    WHERE project_id=? AND type_name='BUILD_FACTS' ORDER BY rowid""",(self.project_id,)):
                try:
                    data=json.loads(payload or "{}")
                    if data.get("builder_type")!="register":continue
                    version=data["snapshot_id"]
                    if status in ("PENDING","RUNNING"):register_pending.add(version)
                    elif status=="COMPLETED":
                        value=json.loads(result or "{}");report=value.get("register_source_review") or {}
                        live=db.execute("SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(version,)).fetchone()
                        if value.get("register_builder_v2") and live and report.get("source",{}).get("extraction_run_id")==live[0]:register_accepted.add(version)
                    elif status in ("FAILED","CANCELLED"):register_failed.add(version)
                except (TypeError,ValueError,KeyError,AttributeError):continue
            for path,digest,version in db.execute("""SELECT DISTINCT d.abs_path,d.file_hash,fv.file_version_id
                FROM documents d JOIN file_versions fv ON fv.source_path=d.abs_path AND fv.sha256=d.file_hash
                JOIN file_registry fr ON fr.file_id=fv.file_id AND fr.project_id=d.project_id
                WHERE d.project_id=? AND fv.file_ext IN ('.xlsx','.xlsm','.docx','.pptx') AND
                  (SELECT status FROM extraction_runs WHERE file_version_id=fv.file_version_id ORDER BY rowid DESC LIMIT 1) IN ('SUCCESS','PARTIAL')""",(self.project_id,)):
                if stopped() or str(Path(path)) in ongoing or inventory.get(str(Path(path)))!=digest:continue
                from src.application.services.source_recovery import prepare_legacy_workbook_recovery
                did=db.execute("SELECT doc_id FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(self.project_id,path,digest)).fetchone()
                try:decision=prepare_legacy_workbook_recovery(db,self.manager,version,did[0] if did else None)
                except (ValueError,OSError,RuntimeError,TypeError,KeyError):
                    continue  # source custody/assessment unavailable, no premature fact job
                if decision.get("handled"):
                    if decision.get("queued"):
                        if decision.get("pending"):recovery_count+=1
                        else:fact_count+=1
                    continue
                if Path(path).suffix.lower() not in (".xlsx",".xlsm"):continue
                if version in pending or version in register_pending or version in register_accepted or (version in register_failed and not manual):continue
                self.manager.submit(BuildFactsJob("register_backfill_"+uuid.uuid4().hex,self.project_id,"register",version,source_run_id=db.execute("SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(version,)).fetchone()[0]))
                register_pending.add(version);fact_count+=1
            # Native MSPDI typed source facts were not historically wired to
            # the XER-only fact stage. One current exact fact-only backfill.
            ms_pending=set();ms_accepted=set();ms_failed=set()
            for payload,status,result in db.execute("""SELECT payload_json,status,result_json FROM job_queue
                    WHERE project_id=? AND type_name='BUILD_FACTS' ORDER BY rowid""",(self.project_id,)):
                try:
                    data=json.loads(payload or "{}")
                    if data.get("builder_type")!="schedule":continue
                    version=data["snapshot_id"]
                    if status in ("PENDING","RUNNING"):ms_pending.add(version)
                    elif status=="COMPLETED":
                        value=json.loads(result or "{}");report=value.get("native_mspdi_source_review") or {}
                        live=db.execute("SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(version,)).fetchone()
                        if value.get("native_mspdi_fact_stage_v1") and live and report.get("extraction_run_id")==live[0]:ms_accepted.add(version)
                    elif status in ("FAILED","CANCELLED"):ms_failed.add(version)
                except (TypeError,ValueError,KeyError,AttributeError):continue
            for path,digest,version in db.execute("""SELECT DISTINCT d.abs_path,d.file_hash,fv.file_version_id
                FROM documents d JOIN file_versions fv ON fv.source_path=d.abs_path AND fv.sha256=d.file_hash
                JOIN file_registry fr ON fr.file_id=fv.file_id AND fr.project_id=d.project_id
                JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id)
                WHERE d.project_id=? AND fv.file_ext='.xml' AND er.status IN ('SUCCESS','PARTIAL')
                AND json_valid(er.diagnostics_json) AND json_extract(er.diagnostics_json,'$.schedule_format')='MSPDI'
                AND json_extract(er.diagnostics_json,'$.source_kind')='MSPDI_SOURCE'
                AND json_extract(er.diagnostics_json,'$.schedule_status')='REVIEW_ONLY'""",(self.project_id,)):
                if (stopped() or str(Path(path)) in ongoing or inventory.get(str(Path(path)))!=digest or version in pending or version in ms_pending or version in ms_accepted
                    or (version in ms_failed and not manual)):continue
                self.manager.submit(BuildFactsJob("mspdi_fact_backfill_"+uuid.uuid4().hex,self.project_id,"schedule",version,source_run_id=db.execute("SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(version,)).fetchone()[0]))
                ms_pending.add(version);fact_count+=1
            # Previously held model-unavailable native gaps can resume after a
            # fresh managed session is able to start. Exact current source/run
            # and unfinished eligible scope only; never repeat refusals or
            # terminal source receipts. Existing pending/running source/fact
            # jobs take precedence.
            if getattr(self.manager,"managed_recovery_mode",lambda:False)() and self.manager.can_schedule_source_recovery():
                from src.application.services.source_recovery import assess,record_intake_assessment,_rows,_current_plan_dispositions,PENDING_NATIVE
                from src.application.jobs.analyze_doc_job import AnalyzeDocJob
                for path,digest,version,doc_id in db.execute("""SELECT DISTINCT d.abs_path,d.file_hash,fv.file_version_id,d.doc_id
                    FROM documents d JOIN file_versions fv ON fv.source_path=d.abs_path AND fv.sha256=d.file_hash
                    JOIN file_registry fr ON fr.file_id=fv.file_id AND fr.project_id=d.project_id
                    WHERE d.project_id=? AND (SELECT status FROM source_recovery_receipts
                    WHERE file_version_id=fv.file_version_id AND kind='ASSESSMENT'
                      AND extraction_run_id=(SELECT run_id FROM extraction_runs WHERE file_version_id=fv.file_version_id ORDER BY rowid DESC LIMIT 1)
                    ORDER BY rowid DESC LIMIT 1)='MODEL_UNAVAILABLE_HOLD'""",(self.project_id,)):
                    if stopped() or str(Path(path)) in ongoing or inventory.get(str(Path(path)))!=digest:continue
                    if db.execute("""SELECT 1 FROM job_queue WHERE project_id=? AND status IN ('RUNNING','PENDING')
                        AND ((type_name='EXTRACT' AND json_extract(payload_json,'$.file_version_id')=?)
                        OR (type_name='BUILD_FACTS' AND json_extract(payload_json,'$.snapshot_id')=?)
                        OR (type_name='ANALYZE_DOC' AND json_extract(payload_json,'$.file_version_id')=?)) LIMIT 1""",
                        (self.project_id,version,version,version)).fetchone():continue
                    try:
                        plan,_=assess(db,version)
                        done=_current_plan_dispositions(plan,_rows(db,plan["source"]))
                        if not any(e["eligible_skills"] and (e["page"] not in done or done[e["page"]]["status"] in ("MODEL_UNAVAILABLE_HOLD",PENDING_NATIVE)) for e in plan["entries"]):continue
                        decision=record_intake_assessment(db,version,True)
                        if decision["status"]!="PENDING_APPROVED_RECOVERY":continue
                        if not self.manager.queue.qualify_pending_source_recovery(self.project_id,version):
                            self.manager.submit(AnalyzeDocJob("recover_resume_"+uuid.uuid4().hex[:8],self.project_id,doc_id,file_version_id=version,source_recovery_only=True))
                        recovery_count+=1
                    except (ValueError,OSError,RuntimeError,TypeError,KeyError):
                        continue
            # One common on-reopen disposition catches missing/stale current
            # fact stages (including historical BIM/P6) without repeating
            # exact current completed or failed terminal jobs. Existing
            # source-specific upgrades above remain authoritative.
            from src.application.services.project_readiness import read_intake_readiness
            for source in read_intake_readiness(db,self.project_id,inventory,enumerated=False).sources:
                if stopped():break
                if str(Path(source.path)) in ongoing:continue
                if source.fact_stage_status!="MISSING_OR_STALE" or not source.source_binding or not source.fact_builder:continue
                version,_,run_id=source.source_binding
                active=db.execute("""SELECT 1 FROM job_queue WHERE project_id=? AND type_name='BUILD_FACTS'
                    AND status IN ('PENDING','RUNNING','DEFERRED') AND json_extract(payload_json,'$.snapshot_id')=?
                    AND (json_extract(payload_json,'$.source_run_id') IS NULL OR json_extract(payload_json,'$.source_run_id')=?) LIMIT 1""",(self.project_id,version,run_id)).fetchone()
                if active:continue
                self.manager.submit(BuildFactsJob("current_fact_backfill_"+uuid.uuid4().hex,self.project_id,source.fact_builder,version,source_run_id=run_id))
                fact_count+=1
        return {"queued": count, "fact_builds_queued":fact_count,"source_recoveries_queued":recovery_count,"missing": sorted(missing), "blocked": blocked,
                "inventory": inventory, "enumerated": not walk_failed and not stopped(),
                "failed": sorted(k for k, v in last.items() if v == "FAILED")}
