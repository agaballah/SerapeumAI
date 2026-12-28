"""Verified exact-version review of authored PDF table tags, not table inference."""
import json,sqlite3
from src.engine.extractors.pdf_tagged_table_source import SCHEMA,MAX_BYTES,MAX_ROWS,requested_marks
from src.engine.extractors.pdfium_vector_evidence import canonical,digest
from src.application.services.pdf_authored_text_review import read_page as read_operands
from src.infra.persistence.original_archive import resolve_archive,sha256_file

def read_page(db,vid,page):
    def hold(reason):return {"status":"HOLD","reason":reason,"use":"SOURCE_REVIEW_ONLY"}
    try:
        if type(page) is not int or page<1:return hold("EXACT_PAGE_REQUIRED")
        source=db.execute("SELECT fv.sha256,fv.archive_relpath,fr.project_id FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fv.file_version_id=?",(vid,)).fetchone()
        if not source or source["project_id"]!=db.project_id:return hold("SOURCE_VERSION_NOT_IN_PROJECT")
        run=db.execute("SELECT run_id,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
        if not run or run["status"] not in ("SUCCESS","PARTIAL"):return hold("LATEST_EXTRACTION_NOT_COMPLETE")
        if not db.execute("SELECT 1 FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page)).fetchone():return hold("EXACT_PAGE_REQUIRED")
        pg=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(vid,)).fetchone()
        m=json.loads(pg[0]).get("pdf_authored_table_source") if pg else None
        if (not isinstance(m,dict) or m.get("schema")!=SCHEMA or m.get("source_sha256")!=source["sha256"] or
                m.get("run_id")!=run["run_id"]):return hold("AUTHORED_TABLE_SOURCE_NOT_CAPTURED")
        if not source["archive_relpath"] or sha256_file(resolve_archive(db.root_dir,source["sha256"],source["archive_relpath"]))!=source["sha256"]:
            return hold("ARCHIVE_MISSING_OR_CHANGED")
        if m.get("status")=="HOLD":return hold(m.get("reason","TABLE_SOURCE_HELD"))
        rows=m["records"]
        if (not isinstance(rows,list) or len(rows)>MAX_ROWS or len(rows)!=m.get("record_count") or
                len(canonical(rows).encode("utf-8"))>MAX_BYTES or digest(rows)!=m.get("record_set_sha256")):
            return hold("AUTHORED_TABLE_SOURCE_INTEGRITY_FAILED")
        paths={tuple(r["path"]):r for r in rows}
        if len(paths)!=len(rows) or any(r["parent_table_path"] is not None and tuple(r["parent_table_path"]) not in paths for r in rows):
            return hold("AUTHORED_TABLE_HIERARCHY_INTEGRITY_FAILED")
        selected=set()
        for r in rows:
            if any(c["page"]==page for c in r["content_refs"]):
                key=tuple(r["path"])
                while key not in selected:
                    selected.add(key);parent=paths[key]["parent_table_path"]
                    if parent is None:break
                    key=tuple(parent)
        requested=requested_marks(m).get(page,set())
        marks=[];status=m["status"];holds=list(m.get("holds",[]))
        if requested:
            review=read_operands(db,vid,page)
            rm=review.get("manifest",{})
            if review.get("status") not in ("AUTHORED_TEXT_SOURCE_CAPTURED","PARTIAL_SOURCE_HOLD"):
                holds.append(review.get("reason","AUTHORED_TABLE_TEXT_SOURCE_UNAVAILABLE"));status="PARTIAL_SOURCE_HOLD"
            else:
                marks=[v for v in review["records"] if v.get("kind")=="authored_table_mark"]
                observed={(tuple(x["stream"]) if x["stream"] is not None else None,x["mcid"]) for x in marks}
                if not observed<=requested:return hold("AUTHORED_TABLE_REFERENCE_INTEGRITY_FAILED")
                if observed!=requested or rm.get("authored_table_mark_status")!="CAPTURED":
                    holds.extend(rm.get("authored_table_mark_holds") or ["AUTHORED_TABLE_CONTENT_REFERENCE_HELD"])
                    status="PARTIAL_SOURCE_HOLD"
        return {"status":status,"use":"SOURCE_REVIEW_ONLY","page":page,"source_sha256":source["sha256"],
                "document_record_count":len(rows),"records":[r for r in rows if tuple(r["path"]) in selected],
                "marks":marks,"holds":holds,"can_govern_truth":False}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,sqlite3.Error):
        return hold("AUTHORED_TABLE_SOURCE_UNAVAILABLE")
