"""Exact-version read-back of PDFium raw vector chunks, not a quantity source."""
import json
import sqlite3

from src.engine.extractors.pdfium_vector_evidence import (
    SCHEMA, RECORD_TYPE, MAX_CHUNK_BYTES, MAX_CHUNK_RECORDS, MAX_PAGE_BYTES,
    MAX_PAGE_OBJECTS, digest, canonical)
from src.infra.persistence.original_archive import resolve_archive, sha256_file


def read_page(db, file_version_id, page_no):
    """Read only a complete, current extraction run for the requested version.

    A failed retry, missing/corrupt chunk, wrong project or changed archive
    never falls back to an older run. Scope is source review, not engineering.
    """
    def hold(reason):
        return {"status": "HOLD", "reason": reason, "use": "SOURCE_REVIEW_ONLY"}

    try:
        if type(page_no) is not int or page_no < 1:
            return hold("EXACT_PAGE_REQUIRED")
        row = db.execute(
            "SELECT fv.sha256,fv.archive_relpath,fr.project_id FROM file_versions fv "
            "JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fv.file_version_id=?",
            (file_version_id,)).fetchone()
        if not row or row["project_id"] != db.project_id:
            return hold("SOURCE_VERSION_NOT_IN_PROJECT")
        run = db.execute(
            "SELECT run_id,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",
            (file_version_id,)).fetchone()
        if not run or run["status"] not in ("SUCCESS", "PARTIAL"):
            return hold("LATEST_EXTRACTION_NOT_COMPLETE")
        pg = db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                        (file_version_id, page_no)).fetchone()
        m = json.loads(pg[0]).get("pdfium_raw_vector_manifest") if pg else None
        if not isinstance(m, dict) or m.get("schema") != SCHEMA or m.get("run_id") != run["run_id"]:
            return hold("NO_EXACT_RUN_MANIFEST")
        if m.get("source_sha256") != row["sha256"] or m.get("page_no") != page_no:
            return hold("SOURCE_IDENTITY_MISMATCH")
        if m.get("status") != "RAW_VECTOR_CAPTURED":
            return hold(m.get("reason", "VECTOR_CAPTURE_INCOMPLETE"))
        if not row["archive_relpath"]:
            return hold("ARCHIVED_ORIGINAL_MISSING")
        path = resolve_archive(db.root_dir, row["sha256"], row["archive_relpath"])
        if sha256_file(path) != row["sha256"]:
            return hold("ARCHIVED_BYTES_CHANGED")
        n, start = m["chunks"], m["first_ordinal"]
        if type(n) is not int or not 1 <= n <= MAX_PAGE_OBJECTS or type(start) is not int or start < 0:
            return hold("INVALID_MANIFEST")
        rows = db.execute(
            "SELECT ordinal,native_or_derivative_id,record_type,raw_json,derivative_sha256 "
            "FROM native_reader_records WHERE run_id=? AND file_version_id=? "
            "AND ordinal>=? AND ordinal<? ORDER BY ordinal",
            (run["run_id"], file_version_id, start, start+n)).fetchall()
        if len(rows) != n:
            return hold("VECTOR_CHUNK_MISSING")
        chunks, hashes = [], []
        total_bytes = 0
        for idx, r in enumerate(rows):
            raw = json.loads(r["raw_json"])
            if (r["ordinal"] != start+idx or r["native_or_derivative_id"] != f"pdf-vector:{page_no}:{idx}"
                    or r["record_type"] != RECORD_TYPE or raw.get("schema") != SCHEMA
                    or raw.get("source_sha256") != row["sha256"] or raw.get("page_no") != page_no
                    or raw.get("chunk") != idx or digest(raw) != r["derivative_sha256"]
                    or len(canonical(raw).encode("utf-8")) > MAX_CHUNK_BYTES
                    or not isinstance(raw.get("records"), list) or len(raw["records"]) > MAX_CHUNK_RECORDS):
                return hold("VECTOR_CHUNK_INTEGRITY_FAILED")
            total_bytes += len(canonical(raw).encode("utf-8"))
            if total_bytes > MAX_PAGE_BYTES:
                return hold("VECTOR_STORAGE_BUDGET")
            chunks.append(raw)
            hashes.append(r["derivative_sha256"])
        if total_bytes != m.get("bytes") or digest(hashes) != m.get("chunk_set_sha256"):
            return hold("VECTOR_MANIFEST_INTEGRITY_FAILED")
        return {"status": "RAW_VECTOR_CAPTURED", "use": "SOURCE_REVIEW_ONLY",
                "manifest": m, "chunks": chunks}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, sqlite3.Error):
        return hold("VECTOR_EVIDENCE_UNAVAILABLE")
