"""Bounded mounted-job reuse of exact deterministic literal source records.

Only the explicitly qualified path-independent structured readers participate.
Each original keeps its own file version, extraction run, provenance, scope,
block IDs and fact construction. No facts, source status, or interpretation
are copied. The cache is parent-only, per mounted JobManager, bounded memory.
"""
from __future__ import annotations
from collections import OrderedDict
import json
from pathlib import Path
from src.engine.extractors.base import ExtractionResult
from src.engine.extractors.structured_source import validate_chunks
from src.workers.document_reader_worker import allowed_record,strict_json
from src.infra.persistence.original_archive import sha256_file

ROUTES=frozenset({"text","csv","json","yaml"})
MAX_ENTRY=8*1024*1024
MAX_MEMORY=16*1024*1024

def has_pending_exact_copy(db,project_id,version,source_sha,extension):
    """Only exact current registered source copies with an unstarted job.
    Never use an archived or foreign version as a work-demand signal."""
    return bool(db.execute("""SELECT 1 FROM file_versions v
        JOIN file_registry fr ON fr.file_id=v.file_id AND fr.project_id=?
        JOIN documents d ON d.abs_path=v.source_path AND d.file_hash=v.sha256 AND d.project_id=fr.project_id
        JOIN job_queue q ON q.project_id=fr.project_id AND q.type_name='EXTRACT' AND q.status='PENDING'
          AND CASE WHEN json_valid(q.payload_json) THEN json_extract(q.payload_json,'$.file_version_id') ELSE NULL END=v.file_version_id
        WHERE v.file_version_id<>? AND v.sha256=? AND lower(v.file_ext)=? LIMIT 1""",
        (project_id,version,source_sha,extension.lower())).fetchone())

def key(route,extension,extractor,source_sha):
    if route not in ROUTES:return None
    return (route,extension.lower(),extractor.id,extractor.version,source_sha)

class ExactContentCache:
    def __init__(self):
        self._entries=OrderedDict()
        self._size=0

    def snapshot(self,k,result,context):
        """Capture only complete, successful, validated raw reader output."""
        if k is None or not result.success or result.metadata.get("partial") or result.metadata.get("structured_literal_source",{}).get("status")!="SOURCE_RECORDS_RETAINED":return None
        try:
            if not all(allowed_record(k[0],r,context) for r in result.records):return None
            if sum(r["type"]=="pdf_page" for r in result.records)!=1:return None
            validate_chunks(result.records,result.metadata["structured_literal_source"],context["source_sha256"])
            value={"records":result.records,"metadata":result.metadata,"diagnostics":result.diagnostics,
                   "origin":{"run_id":context["run_id"],"file_version_id":context["file_version_id"]}}
            payload=bytearray()
            for part in json.JSONEncoder(ensure_ascii=False,separators=(",",":"),allow_nan=False).iterencode(value):
                data=part.encode("utf-8")
                if len(payload)+len(data)>MAX_ENTRY:return None
                payload.extend(data)
            return bytes(payload)
        except (ValueError,TypeError,KeyError):return None

    def remember(self,k,payload):
        if k is None or not isinstance(payload,bytes) or len(payload)>MAX_ENTRY:return
        self.discard(k)
        while self._entries and self._size+len(payload)>MAX_MEMORY:
            _,old=self._entries.popitem(last=False);self._size-=len(old)
        self._entries[k]=payload;self._size+=len(payload)

    def discard(self,k):
        if k in self._entries:self._size-=len(self._entries.pop(k))

    def clear(self):
        self._entries.clear();self._size=0

    def lookup(self,k,archived_copy,context,source_path):
        if k is None or k not in self._entries:return None
        try:
            if sha256_file(archived_copy)!=k[-1]:raise ValueError("Exact reuse source identity mismatch")
            payload=strict_json(self._entries[k])
            records=payload["records"];meta=payload["metadata"];origin=payload["origin"]
            for rec in records:
                data=rec["data"]
                # Structured literal records carry run identity only on this
                # outer envelope; their raw payload digest stays identical.
                if rec["type"]=="native_reader_record":
                    if data["record_type"]!="structured_literal_source_chunk" or data["run_id"]!=origin["run_id"]:raise ValueError("Unexpected reuse envelope")
                    data["run_id"]=context["run_id"]
                if not allowed_record(k[0],rec,context):raise ValueError("Unapproved rebound record")
            validate_chunks(records,meta["structured_literal_source"],context["source_sha256"])
            meta.update(doc_id=context["doc_id"],source_path=str(source_path),file_name=Path(source_path).name,
                        exact_content_reuse={"schema":"literal-source-reuse/v1","source_sha256":k[-1],
                            "origin_file_version_id":origin["file_version_id"],"origin_extraction_run_id":origin["run_id"],
                            "new_file_version_id":context["file_version_id"],"new_extraction_run_id":context["run_id"],
                            "scope":"RAW_READER_RECORDS_ONLY","facts_reused":False})
            self._entries.move_to_end(k)
            return ExtractionResult(records=records,metadata=meta,diagnostics=payload["diagnostics"],success=True)
        except (OSError,ValueError,TypeError,KeyError):
            self.discard(k);return None
