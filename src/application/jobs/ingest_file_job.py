import os
import hashlib
import json
import logging
from typing import Dict, Any
from datetime import datetime
import uuid

from src.application.jobs.job_base import Job
from src.application.jobs.job_queue import JobStatus
from src.application.jobs.extract_job import ExtractJob
from src.application.jobs.file_linker_job import FileLinkerJob
from src.infra.persistence.original_archive import capture_original
from src.infra.persistence.windows_paths import io_path

logger = logging.getLogger(__name__)

class IngestFileJob(Job):
    """
    Job: INGEST_FILE
    1. Calculate hash of file at `path`.
    2. Register or update in `file_registry` / `file_versions`.
    3. If new version: spawn subsequent EXTRACT jobs.
    """
    
    TYPE_NAME = "INGEST_FILE"
    
    def __init__(self, job_id: str, project_id: str, file_path: str, rel_path: str = None, force: bool = False, is_global: bool = False, reference_meta: Dict[str, Any] = None, authorized_root: str = None):
        super().__init__(job_id, project_id, priority=50) # High priority
        self.file_path = file_path
        self.rel_path = rel_path
        self.force = force
        self.is_global = is_global
        self.reference_meta=reference_meta or {}
        self.authorized_root = authorized_root

    @property
    def type_name(self) -> str:
        return self.TYPE_NAME

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "file_path": self.file_path,
            "rel_path": self.rel_path,
            "force": self.force,
            "is_global": self.is_global,
            "reference_meta": self.reference_meta,
            "authorized_root": self.authorized_root
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Job':
        return cls(
            job_id=data["job_id"],
            project_id=data["project_id"],
            file_path=data["file_path"],
            rel_path=data.get("rel_path"),
            force=data.get("force", False),
            is_global=data.get("is_global", False),
            reference_meta=data.get("reference_meta",{}),
            authorized_root=data.get("authorized_root")
        )

    def run(self, context) -> Any:
        db = context.get("global_db") if self.is_global else context["db"]
        manager = context["manager"]
        
        from pathlib import Path
        from src.application.jobs.manager import JobManager
        if isinstance(manager,JobManager) and not self.is_global and Path(db.root_dir).name==".serapeum":
            if manager.project_id!=self.project_id or db.project_id!=self.project_id:
                raise ValueError("Input is outside the mounted project")
            from src.application.services.project_intake import authorized_source
            authorized_source(Path(db.root_dir).parent,self.file_path)
        if self.authorized_root is not None:
            from src.application.services.project_intake import authorized_source
            authorized_source(self.authorized_root, self.file_path)
            if self.is_global or os.path.normcase(os.path.realpath(db.root_dir)) != os.path.normcase(os.path.realpath(os.path.join(self.authorized_root, ".serapeum"))):
                raise ValueError("Automatic intake is outside mounted project")
        if not os.path.exists(io_path(self.file_path)):
            raise FileNotFoundError(f"File not found: {self.file_path}")
            
        if self.is_global:
            from src.compliance.standards_db import StandardsDatabase
            if not db:
                raise RuntimeError("Canonical global reference DB unavailable")
            if self.reference_meta.get("project_source_version"):
                from src.reference_service.approved_reference_catalog import admit_project_candidate
                return admit_project_candidate(context["db"],db,self.project_id,self.reference_meta["project_source_version"],confirmed_share=self.reference_meta.get("share_confirmed"))
            return StandardsDatabase(db_path=db.db_path).import_reference_document(self.file_path,**self.reference_meta)

        # Hash a stable local capture, not a mutable path. Unchanged bytes
        # reuse the archive and skip repeat extraction (metadata alone is not
        # proof of unchanged content).
        filename = os.path.basename(self.file_path)
        sha256, archive_relpath, size, mtime = capture_original(
            self.file_path, db.root_dir, hash_file=self._compute_hash
        )
        file_id = hashlib.md5(self.file_path.encode("utf-8")).hexdigest()
        now = int(datetime.utcnow().timestamp())
        db.execute(
            """INSERT OR IGNORE INTO file_registry (file_id, project_id, first_seen_path, created_at)
               VALUES (?, ?, ?, ?)""",
            (file_id, self.project_id, self.file_path, now)
        )
        row = db.execute(
            "SELECT file_version_id FROM file_versions WHERE file_id=? AND sha256=?",
            (file_id, sha256),
        ).fetchone()
        existing = row is not None
        if existing:
            version_id = row[0]
            db.execute(
                "UPDATE file_versions SET size_bytes=?,last_modified_at=?,archive_relpath=? WHERE file_version_id=?",
                (size, mtime, archive_relpath, version_id),
            )
        else:
            # Legacy IDs use SHA alone. Retain these where possible, but
            # identical content at a different logical path must never
            # overwrite or alias that path's version identity.
            version_id = sha256
            owner = db.execute("SELECT file_id FROM file_versions WHERE file_version_id=?", (version_id,)).fetchone()
            if owner and owner[0] != file_id:
                version_id = hashlib.sha256(f"{file_id}:{sha256}".encode("utf-8")).hexdigest()
            db.execute(
                """INSERT OR IGNORE INTO file_versions
                   (file_version_id,file_id,sha256,size_bytes,file_ext,imported_at,source_path,last_modified_at,archive_relpath)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (version_id,file_id,sha256,size,os.path.splitext(filename)[1],now,self.file_path,mtime,archive_relpath),
            )
            identity = db.execute("SELECT file_id,sha256 FROM file_versions WHERE file_version_id=?",
                                  (version_id,)).fetchone()
            if not identity or identity[0] != file_id or identity[1] != sha256:
                raise RuntimeError("File version identity collision")
        if hasattr(db,"commit"):
            db.commit()

        # 4.5 Register in 'documents' table for UI and RAG compatibility
        # This ensures the file appears in the document library and is accessible to agents.
        doc_id = f"doc_{file_id[:12]}"
        prior_projection = db.execute(
            "SELECT file_hash FROM documents WHERE doc_id=? AND project_id=?",
            (doc_id, self.project_id),
        ).fetchone()
        projection_changed = prior_projection is None or prior_projection[0] != sha256
        rel_path = self.rel_path or filename
        db.execute(
            """INSERT INTO documents
               (doc_id, project_id, file_name, rel_path, abs_path, file_ext, file_hash, file_size, file_mtime, created, updated)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(doc_id) DO UPDATE SET
                   file_name=excluded.file_name, rel_path=excluded.rel_path,
                   abs_path=excluded.abs_path, file_ext=excluded.file_ext,
                   file_hash=excluded.file_hash, file_size=excluded.file_size,
                   file_mtime=excluded.file_mtime, updated=excluded.updated""",
            (doc_id, self.project_id, filename, rel_path, self.file_path, os.path.splitext(filename)[1], sha256, size, mtime, now, now)
        )
        if hasattr(db, "commit"):
            db.commit()

        # The current document projection is updated even when the user
        # restores an already-registered older revision at the same path.
        if existing and not self.force:
            # Retry previously blocked OCR only when its missing executable
            # is now present; unchanged accepted extraction is not repeated.
            from src.engine.extractors.local_ocr import ready,missing_runtime_hold
            prior = db.execute(
                "SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",
                (version_id,)).fetchone()
            retry_ocr = False
            if prior and prior[0] == "PARTIAL":
                info = json.loads(prior[1] or "{}")
                retry_ocr = missing_runtime_hold(info) and ready()
            from src.engine.extractors.legacy_office import executable as legacy_executable
            legacy_info=json.loads(prior[1] or "{}") if prior and prior[0]=="PARTIAL" else {}
            retry_legacy = bool(legacy_info.get("legacy_conversion_pending") and legacy_info.get("legacy_conversion_status")!="HOLD_FAILED" and legacy_executable())
            # The current source decoder recovers authored main text without
            # launching an unvetted converter; one backfill for older held runs.
            from src.engine.extractors.legacy_doc_fields import needs_main_story_backfill
            retry_doc_main = bool(os.path.splitext(filename)[1].lower()==".doc" and needs_main_story_backfill(legacy_info))
            from src.engine.extractors.legacy_ppt_source import needs_native_ppt_backfill
            retry_ppt_raw = bool(os.path.splitext(filename)[1].lower()==".ppt" and needs_native_ppt_backfill(legacy_info))
            needs_reindex = bool(db.execute('SELECT 1 FROM doc_blocks WHERE doc_id=? AND (file_version_id IS NULL OR file_version_id<>?) LIMIT 1',(doc_id,version_id)).fetchone())
            from src.engine.extractors.native_reader import retry_needed
            retry_native = bool(prior and prior[0]=="PARTIAL" and retry_needed(os.path.splitext(filename)[1].lower(),json.loads(prior[1] or "{}")))
            from src.engine.extractors.mpxj_wrapper import retry_mpp, helper_paths as mpp_helper_paths
            retry_schedule = bool(prior and prior[0]=="PARTIAL" and os.path.splitext(filename)[1].lower()==".mpp" and retry_mpp(json.loads(prior[1] or "{}")))
            retry_xer_raw=bool(prior and prior[0]=="SUCCESS" and os.path.splitext(filename)[1].lower()==".xer"
                               and not db.execute("SELECT 1 FROM p6_raw_rows WHERE file_version_id=? LIMIT 1",(version_id,)).fetchone())
            retry_schedule_raw=bool(prior and prior[0]=="PARTIAL" and
                (os.path.splitext(filename)[1].lower()==".xml" or
                 (os.path.splitext(filename)[1].lower()==".mpp" and mpp_helper_paths() is not None)) and
                json.loads(prior[1] or "{}").get("schedule_status")=="REVIEW_ONLY" and
                not db.execute("SELECT 1 FROM mspdi_records WHERE file_version_id=? AND record_kind='raw_xml_root' LIMIT 1",(version_id,)).fetchone())
            from importlib.util import find_spec
            from src.document_processing.dgn_v7_reference_source import needs_reference_backfill
            retry_dgn_raw=bool(prior and prior[0] in ("SUCCESS","PARTIAL") and
                os.path.splitext(filename)[1].lower()==".dgn" and
                json.loads(prior[1] or "{}").get("dgn_status")=="read_only" and
                (json.loads(prior[1] or "{}").get("native_inventory_version",0)<3 or needs_reference_backfill(json.loads(prior[1] or "{}"))) and
                find_spec("ezdgn") is not None)
            # Offer a one-time source-only backfill for earlier IFC intake
            # whose authored graph was never attempted. A recorded graph HOLD
            # is not retried automatically, and accepted graph is untouched.
            retry_ifc_graph=bool(prior and prior[0] in ("SUCCESS","PARTIAL")
                and os.path.splitext(filename)[1].lower()==".ifc"
                and "ifc_authored_source_graph" not in json.loads(prior[1] or "{}")
                and not db.execute("SELECT 1 FROM native_reader_records WHERE file_version_id=? AND record_type='ifc_source_graph_chunk' LIMIT 1",(version_id,)).fetchone())
            retry_ifc_space=bool(prior and prior[0] in ("SUCCESS","PARTIAL")
                and os.path.splitext(filename)[1].lower()==".ifc"
                and "ifc_space_identity_evidence" not in json.loads(prior[1] or "{}")
                and db.execute("SELECT 1 FROM ifc_elements WHERE file_version_id=? AND entity_type='IfcSpace' AND raw_properties_json NOT LIKE '%native_space_evidence%' LIMIT 1",(version_id,)).fetchone())
            retry_ifc_door=bool(prior and prior[0] in ("SUCCESS","PARTIAL")
                and os.path.splitext(filename)[1].lower()==".ifc"
                and "ifc_door_identity_evidence" not in json.loads(prior[1] or "{}")
                and db.execute("SELECT 1 FROM ifc_elements WHERE file_version_id=? AND entity_type='IfcDoor' AND raw_properties_json NOT LIKE '%native_door_evidence%' LIMIT 1",(version_id,)).fetchone())
            retry_literal=bool(prior and prior[0] in ("SUCCESS","PARTIAL")
                and os.path.splitext(filename)[1].lower() in (".txt",".md",".log",".csv",".tsv",".json",".yaml",".yml",".xml")
                and not json.loads(prior[1] or "{}").get("schedule_format")
                and "structured_literal_source" not in json.loads(prior[1] or "{}")
                and not db.execute("SELECT 1 FROM native_reader_records WHERE file_version_id=? AND record_type='structured_literal_source_chunk' LIMIT 1",(version_id,)).fetchone())
            from src.engine.extractors.structured_source import needs_delimited_backfill, needs_xml_encoding_backfill,needs_location_backfill,needs_text_encoding_backfill
            retry_delimited=bool(os.path.splitext(filename)[1].lower()==".csv" and
                                 needs_delimited_backfill(db,version_id))
            retry_xml_encoding=bool(os.path.splitext(filename)[1].lower()==".xml" and needs_xml_encoding_backfill(db,version_id))
            retry_struct_location=bool(os.path.splitext(filename)[1].lower() in (".json",".yaml",".yml") and needs_location_backfill(db,version_id))
            from src.engine.extractors.pdf_source_text_operands import needs_pdf_clip_backfill
            from src.engine.extractors.excel_note_source import needs_backfill as needs_excel_note_backfill
            retry_excel_notes=bool(prior and prior[0] in ("SUCCESS","PARTIAL") and os.path.splitext(filename)[1].lower() in (".xlsx",".xlsm") and needs_excel_note_backfill(json.loads(prior[1] or "{}")))
            from src.engine.extractors.pdf_viewport_evidence import needs_viewport_backfill
            retry_pdf_viewport=bool(os.path.splitext(filename)[1].lower()==".pdf" and needs_viewport_backfill(db,version_id))
            retry_pdf_clip=bool(os.path.splitext(filename)[1].lower()==".pdf" and needs_pdf_clip_backfill(db,version_id))
            # Older literal indices were constructed before DB whitespace
            # normalization. Repair source locators using the exact saved
            # page, without repeating accepted extraction, on next intake.
            from src.application.services.literal_source_index import INDEX_VERSION,LITERAL_EXTENSIONS,refresh_literal_index,needs_text_line_index_backfill
            extension=os.path.splitext(filename)[1].lower()
            retry_text_encoding=bool(extension in (".txt",".md",".log") and needs_text_encoding_backfill(db,version_id))
            retry_text_index=bool(extension in (".txt",".md",".log") and needs_text_line_index_backfill(db,version_id))
            if prior and prior[0] in ("SUCCESS","PARTIAL") and extension in LITERAL_EXTENSIONS and not retry_literal and not retry_text_encoding:
                old_info=json.loads(prior[1] or "{}")
                if old_info.get("structured_literal_source") and not old_info.get("schedule_format") and (needs_reindex or retry_text_index or old_info.get("structured_index_version")!=INDEX_VERSION):
                    if refresh_literal_index(db,doc_id,version_id,sha256,old_info,extension):
                        needs_reindex=False
                    else:
                        needs_reindex=True
            if not retry_ocr and not retry_legacy and not retry_doc_main and not retry_ppt_raw and not retry_native and not retry_schedule and not retry_xer_raw and not retry_schedule_raw and not retry_dgn_raw and not retry_ifc_graph and not retry_ifc_space and not retry_ifc_door and not retry_literal and not retry_delimited and not retry_xml_encoding and not retry_struct_location and not retry_text_encoding and not retry_pdf_clip and not retry_pdf_viewport and not retry_excel_notes and not needs_reindex:
                logger.info("File %s bytes unchanged; archive verified, extraction skipped.", filename)
                if projection_changed:
                    # A previously captured revision has become current again.
                    # Refresh only candidate links; never repeat extraction.
                    manager.submit(FileLinkerJob(
                        job_id=f"link_{uuid.uuid4().hex[:8]}",
                        project_id=self.project_id, target_file_id=file_id,
                    ))
                return {"status": "unchanged", "version_id": version_id}

        # 5. Trigger Downstream Jobs
        # A) Extraction (if supported)
        ext = os.path.splitext(filename)[1].lower()
        # Note: extension is lowercased here; any mixed-case extension
        # (e.g. ".JPG") is handled correctly by this normalization.
        # Staging/placeholder extractors are intentionally excluded from
        # the normal pipeline — they must be routed explicitly.
        extractor_map = {
            ".xer": "p6",
            ".mpp": "mpp",
            ".ifc": "ifc",
            ".dwg": "native_dwg",
            ".dgn": "dgn",
            ".rvt": "native_rvt",
            ".rfa": "native_rvt",
            ".pdf": "pdf",
            ".dxf": "dxf",
            ".doc": "word",
            ".docx": "word",
            ".pptx": "pptx",
            ".ppt": "pptx",
            ".xls": "excel",
            ".xlsx": "excel",
            ".xlsm": "excel",
            # Wave A — deterministic text/structured/image formats
            ".txt": "text",
            ".md": "text",
            ".log": "text",
            ".json": "json",
            ".glb": "gltf",
            ".gltf": "gltf",
            ".xml": "xml",
            ".yaml": "yaml",
            ".yml": "yaml",
            ".csv": "csv",
            ".tsv": "csv",
            ".png": "image",
            ".jpg": "image",
            ".jpeg": "image",
            ".bmp": "image",
            ".tif": "image",
            ".tiff": "image",
            ".webp": "image",
        }
        
        if ext in extractor_map:
            extract_job = ExtractJob(
                job_id=f"extract_{uuid.uuid4().hex[:8]}",
                project_id=self.project_id,
                file_version_id=version_id,
                extractor_name=extractor_map[ext]
            )
            manager.submit(extract_job)
            logger.info(f"Triggered ExtractJob for {filename}")
        else:
            db.execute("""INSERT INTO extraction_runs (run_id,file_version_id,extractor_id,extractor_version,started_at,ended_at,status,diagnostics_json) VALUES (?,?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex,version_id,"unsupported-format","1",now,now,"PARTIAL",json.dumps({"unsupported_format":ext,"coverage_holds":["Original captured; no qualified local extractor for this format"]})))
            db.commit()

        # B) File Linking (Representation Strategy)
        linker_job = FileLinkerJob(
            job_id=f"link_{uuid.uuid4().hex[:8]}",
            project_id=self.project_id,
            target_file_id=file_id
        )
        manager.submit(linker_job)
        
        return {"status": "ingested", "version_id": version_id, "file_id": file_id}

    def _compute_hash(self, path: str) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(8192):
                h.update(chunk)
        return h.hexdigest()
