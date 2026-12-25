"""Exact archived native char observations; no word/element inference."""
import json,sqlite3
from src.engine.extractors.pdfium_text_evidence import SCHEMA,RECORD_TYPE,MAX_PAGE_CHARS,MAX_PAGE_BYTES,MAX_CHUNK_BYTES,MAX_CHUNK_ROWS
from src.engine.extractors.pdfium_vector_evidence import canonical,digest
from src.infra.persistence.original_archive import resolve_archive,sha256_file

def read_page(db,vid,page):
    def hold(reason):return {"status":"HOLD","reason":reason,"use":"SOURCE_REVIEW_ONLY"}
    try:
        if type(page) is not int or page<1:return hold("EXACT_PAGE_REQUIRED")
        row=db.execute("SELECT fv.sha256,fv.archive_relpath,fr.project_id FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fv.file_version_id=?",(vid,)).fetchone()
        if not row or row["project_id"]!=db.project_id:return hold("SOURCE_VERSION_NOT_IN_PROJECT")
        run=db.execute("SELECT run_id,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
        if not run or run["status"] not in ("SUCCESS","PARTIAL"):return hold("LATEST_EXTRACTION_NOT_COMPLETE")
        pg=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page)).fetchone()
        m=json.loads(pg[0]).get("pdfium_raw_text_manifest") if pg else None
        if not isinstance(m,dict) or m.get("schema")!=SCHEMA or m.get("status")!="NATIVE_TEXT_CAPTURED" or m.get("run_id")!=run["run_id"] or m.get("source_sha256")!=row["sha256"] or m.get("page_no")!=page:
            return hold("NO_EXACT_COMPLETE_MANIFEST")
        if not row["archive_relpath"] or sha256_file(resolve_archive(db.root_dir,row["sha256"],row["archive_relpath"]))!=row["sha256"]:return hold("ARCHIVE_MISSING_OR_CHANGED")
        n,start=m["chunks"],m["first_ordinal"]
        if type(n) is not int or not 0<=n<=MAX_PAGE_CHARS or type(start) is not int or start<0:return hold("INVALID_MANIFEST")
        rows=db.execute("SELECT ordinal,native_or_derivative_id,record_type,raw_json,derivative_sha256 FROM native_reader_records WHERE run_id=? AND file_version_id=? AND ordinal>=? AND ordinal<? ORDER BY ordinal",(run["run_id"],vid,start,start+n)).fetchall()
        if len(rows)!=n:return hold("TEXT_CHUNK_MISSING")
        chars=[];hashes=[];size=0
        for j,r in enumerate(rows):
            raw=json.loads(r["raw_json"]);chunk_bytes=len(canonical(raw).encode("utf-8"))
            if (r["ordinal"]!=start+j or r["native_or_derivative_id"]!=f"pdf-text:{page}:{j}" or r["record_type"]!=RECORD_TYPE or raw.get("page_no")!=page or raw.get("chunk")!=j or raw.get("source_sha256")!=row["sha256"] or raw.get("schema")!=SCHEMA or digest(raw)!=r["derivative_sha256"] or chunk_bytes>MAX_CHUNK_BYTES or not isinstance(raw.get("records"),list) or len(raw["records"])>MAX_CHUNK_ROWS):return hold("TEXT_CHUNK_INTEGRITY_FAILED")
            size+=chunk_bytes;hashes.append(r["derivative_sha256"])
            for ch in raw["records"]:
                if ch.get("char_index")!=len(chars):return hold("TEXT_CHARACTER_SEQUENCE_MISMATCH")
                chars.append(ch)
            if size>MAX_PAGE_BYTES or len(chars)>MAX_PAGE_CHARS:return hold("TEXT_STORAGE_BUDGET")
        if len(chars)!=m["characters"] or size!=m["encoded_bytes"] or digest(hashes)!=m["chunk_set_sha256"]:return hold("TEXT_MANIFEST_INTEGRITY_FAILED")
        return {"status":"NATIVE_TEXT_CAPTURED","use":"SOURCE_REVIEW_ONLY","manifest":m,"characters":chars}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,sqlite3.Error):return hold("TEXT_EVIDENCE_UNAVAILABLE")
