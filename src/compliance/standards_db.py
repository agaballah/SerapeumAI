# -*- coding: utf-8 -*-
# Copyright (c) 2025 Ahmed Gaballa
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
standards_db.py — Global Standards Database
-------------------------------------------
Legacy compatibility wrapper over the canonical global standards DB.
"""

import json
import sqlite3
from contextlib import closing
from typing import List, Dict, Any

from src.infra.persistence.global_db_initializer import ensure_global_db, global_db_path

class StandardsDatabase:
    def __init__(self, db_path: str | None = None):
        self.db_path = db_path or global_db_path()
        self._init_db()

    def _init_db(self):
        ensure_global_db(self.db_path)

    def ingest_standard(self, meta: Dict[str, Any], clauses: List[Dict[str, Any]]):
        """Idempotent canonical standards insert; never overwrite another edition."""
        import hashlib
        sid=int(meta["id"])
        name=str(meta.get("name") or meta.get("code") or "Unnamed reference")
        region=str(meta.get("region") or "UNSPECIFIED")
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=ON")
            old=conn.execute("SELECT meta FROM standards WHERE id=?",(sid,)).fetchone()
            if old and json.loads(old[0] or "{}")!=meta:
                raise ValueError("Standard identity already belongs to different source metadata")
            conn.execute("INSERT OR IGNORE INTO standards(id,name,region,meta) VALUES(?,?,?,?)",
                         (sid,name,region,json.dumps(meta,ensure_ascii=False,sort_keys=True)))
            for cl in clauses:
                path=str(cl.get("path") or cl.get("clause_id") or "").strip()
                text=str(cl.get("text") or "")
                if not path or not text.strip():
                    continue
                cid=int(hashlib.sha256(f"{sid}:{path}:{text}".encode()).hexdigest()[:15],16)
                conn.execute("INSERT OR IGNORE INTO clauses(id,standard_id,path,text,meta) VALUES(?,?,?,?,?)",
                    (cid,sid,path,text,json.dumps(cl.get("meta") or {},ensure_ascii=False,sort_keys=True)))
        return sid

    def import_reference_document(self, source_path, *, code, edition, region, publisher="", source_type="", share_confirmed=False, selected_native_pages=None):
        """Capture local source bytes, then index review-only original locators.

        The engineer supplies identity/edition. No automatic interpretation
        of a PDF page as a clause or engineering approval is performed.
        """
        import hashlib
        import time
        import uuid
        from pathlib import Path
        from src.infra.persistence.original_archive import capture_original,extraction_copy
        from src.infra.services.document_reader_process import execute_reader
        from src.workers.document_reader_worker import strict_json
        from src.reference_service.reference_authority import identity_holds
        if share_confirmed is not True:
            raise ValueError("Global reference import requires explicit cross-project permission")
        code,edition,region,publisher=[str(v or "").strip() or "UNKNOWN" for v in (code,edition,region,publisher)]
        declared={"code":code,"edition":edition,"region":region,"publisher":publisher,
                  "source_type":str(source_type or "").upper(),"scope":"GENERAL_REFERENCE",
                  "share_confirmed":True}
        authority_holds=identity_holds(declared)
        path=Path(source_path).resolve()
        if selected_native_pages is not None:
            from src.reference_service.native_reference_pages import selected_pages
            if path.suffix.lower()!=".pdf":raise ValueError("Selected physical reference pages require PDF.")
            selected_native_pages=selected_pages(selected_native_pages)
        base=Path(self.db_path).resolve().parent
        from src.reference_service.approved_reference_catalog import require_known_scope, SHA
        from src.infra.persistence.original_archive import sha256_file
        observed=sha256_file(path)
        provenance=require_known_scope(observed,declared,selected_native_pages)
        digest,rel,size,mtime=capture_original(str(path),str(base),expected_sha=observed)
        identity=":".join((code.casefold(),edition.casefold(),region.casefold(),publisher.casefold(),declared["source_type"],digest))
        sid=int(hashlib.sha256(identity.encode()).hexdigest()[:15],16)
        file_id=hashlib.sha256(str(path).encode()).hexdigest()
        vid=hashlib.sha256(f"{file_id}:{digest}".encode()).hexdigest()
        now=int(time.time())
        with closing(sqlite3.connect(self.db_path)) as conn:
            prior=conn.execute("SELECT diagnostics_json,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
            if prior:
                existing=json.loads(prior[0] or "{}")
                existing_sid=existing.get("standard_id")
                if existing_sid and existing_sid!=sid:
                    previous=conn.execute("SELECT meta FROM standards WHERE id=?",(existing_sid,)).fetchone()
                    prior_identity=json.loads(previous[0]) if previous else {}
                    if not identity_holds(prior_identity):
                        raise ValueError("Same source version already has a different declared reference identity; review its existing record")
                    # Incomplete historical candidate remains a held audit row;
                    # a newly supplied identity may be registered explicitly.
                if existing_sid==sid and prior[1] in ("SUCCESS","PARTIAL") and selected_native_pages is None and not existing.get("selected_native_pages"):
                    return {**existing,"status":prior[1],"file_version_id":vid,"source_sha256":digest,"unchanged":True}
            duplicate=conn.execute("SELECT meta FROM standards WHERE id=?",(sid,)).fetchone()
            if duplicate:
                existing=json.loads(duplicate[0])
                if existing.get("file_version_id")!=vid:
                    old_run=conn.execute("SELECT diagnostics_json,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(existing["file_version_id"],)).fetchone()
                    if old_run and selected_native_pages is None:
                        return {**json.loads(old_run[0]),"status":old_run[1],"file_version_id":existing["file_version_id"],"source_sha256":digest,"unchanged":True}
        clauses,holds=[],list(authority_holds)
        source_read_boundary=None
        ext=path.suffix.lower()
        extractor={".pdf":"pdf",".docx":"word",".txt":"text",".md":"text"}.get(ext)
        with extraction_copy(str(base),digest,rel,str(path)) as archived:
            if selected_native_pages is not None:
                from src.reference_service.native_reference_pages import index_pages
                clauses,page_holds=index_pages(archived,digest,selected_native_pages)
                holds.extend(["Selected native physical pages only; unindexed reference content and applicability remain held.",*page_holds])
            elif ext==".json":
                if size>64*1024*1024:raise ValueError("Supplied reference JSON exceeds bounded source budget")
                data=strict_json(Path(archived).read_bytes())
                if not isinstance(data,dict) or not isinstance(data.get("clauses"),list):
                    holds.append("JSON requires an explicit clauses array with source path and text")
                else:
                    for item in data["clauses"]:
                        if not isinstance(item,dict) or not item.get("path") or not item.get("text"):
                            holds.append("Unusable supplied clause row")
                            continue
                        clauses.append({"path":str(item["path"]),"text":str(item["text"]),
                            "meta":{"quality":"SUPPLIED_UNVERIFIED","source_sha256":digest}})
            elif extractor:
                from contextlib import nullcontext
                from src.engine.extractors.pdf_record_spool import PdfRecordSpool
                try:
                    with closing(PdfRecordSpool(base)) if ext==".pdf" else nullcontext(None) as record_spool:
                        result=execute_reader(extractor,archived,{"doc_id":str(sid),"file_version_id":vid,"run_id":uuid.uuid4().hex,"source_sha256":digest,"db_root":str(base)},record_spool=record_spool)
                        source_read_boundary=result.metadata.get("document_reader_process_boundary")
                        if not result.success:
                            holds.extend(result.diagnostics)
                        else:
                            holds.extend(result.metadata.get("coverage_holds",[]))
                            holds.extend(result.metadata.get("ocr_holds",[]))
                            for rec in result.records:
                                if rec["type"]!="pdf_page": continue
                                data=rec["data"]; meta=data.get("metadata") or {}
                                if isinstance(meta,str): meta=json.loads(meta)
                                text=data.get("text_content") or ""
                                if not text.strip(): continue
                                quality=meta.get("evidence_quality") or "NATIVE_LOGICAL"
                                if ext==".pdf":
                                    location=f"PDF page {data['page_no']}"
                                else:
                                    location=meta.get("location") or "Logical document text"
                                for offset in range(0,len(text),1000):
                                    end=min(len(text),offset+1000)
                                    clauses.append({"path":f"{location}, chars {offset+1}-{end}","text":text[offset:end],
                                                    "meta":{"quality":quality,"source_sha256":digest}})
                except (OSError,ValueError,RuntimeError,TypeError,KeyError) as exc:
                    clauses.clear()
                    holds.append("Protected reference reader hold: "+str(exc)[:200])
            else:
                holds.append("No qualified local reference extractor; original archived only")
        # A supplied clause ID must not carry contradictory source wording.
        # Retain the immutable original and explicit hold; index only the
        # non-conflicting locators. No silent choice of one text.
        groups={}
        for clause in clauses:
            key=" ".join(clause["path"].split()).casefold()
            groups.setdefault(key,[]).append(clause)
        conflict_locators=[group[0]["path"] for group in groups.values()
                           if len({cl["text"].strip() for cl in group})>1]
        if conflict_locators:
            holds.extend("Conflicting supplied locator: "+loc for loc in conflict_locators)
        clauses=[group[0] for group in groups.values() if len({cl["text"].strip() for cl in group})==1]
        meta={"id":sid,**declared,"name":code,"conflict_locators":conflict_locators,
              "source_sha256":digest,"file_version_id":vid,"archive_relpath":rel,"source_path":str(path),"source_status":"CANDIDATE","authority_status":"IDENTITY_DECLARED" if not authority_holds else "IDENTITY_HOLD",
              "coverage_holds":holds,**({"reference_provenance":provenance} if provenance else {})}
        # An identical edition and bytes are immutable; repeated imports are
        # not new clause records. Keep prior registered metadata if replayed.
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            old=conn.execute("SELECT meta FROM standards WHERE id=?",(sid,)).fetchone()
        if old:
            meta=json.loads(old[0])
            if provenance and meta.get("reference_provenance")!=provenance: raise ValueError("Existing official source scope differs; explicit review required")
            if selected_native_pages is not None and meta["file_version_id"]!=vid:
                vid=meta["file_version_id"]
                with closing(sqlite3.connect(self.db_path)) as conn:
                    canonical=conn.execute("SELECT file_id,source_path,archive_relpath,size_bytes,last_modified_at FROM file_versions WHERE file_version_id=? AND sha256=?",(vid,digest)).fetchone()
                if not canonical:raise ValueError("Canonical reference version unavailable.")
                file_id,source_path,rel,size,mtime=canonical;path=Path(source_path);ext=path.suffix.lower()
        self.ingest_standard(meta,clauses)
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("INSERT OR IGNORE INTO file_registry(file_id,project_id,first_seen_path,created_at) VALUES (?,?,?,?)",
                         (file_id,"GLOBAL",str(path),now))
            conn.execute("""INSERT OR IGNORE INTO file_versions(file_version_id,file_id,sha256,size_bytes,file_ext,imported_at,source_path,last_modified_at,archive_relpath)
                            VALUES (?,?,?,?,?,?,?,?,?)""",(vid,file_id,digest,size,ext,now,str(path),mtime,rel))
            doc_id="std_"+str(sid)
            conn.execute("""INSERT OR IGNORE INTO documents(doc_id,project_id,file_name,rel_path,abs_path,file_ext,file_hash,file_size,file_mtime,created,updated)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",(doc_id,"GLOBAL",path.name,path.name,str(path),ext,digest,size,mtime,now,now))
            status="PARTIAL" if holds or not clauses else "SUCCESS"
            diagnostics={"standard_id":sid,"reference_status":"CANDIDATE","authority_status":meta.get("authority_status"),"coverage_holds":holds,"clause_spans":len(clauses),**({"reference_provenance":provenance} if provenance else {}),**({"source_read_boundary":source_read_boundary} if source_read_boundary else {}),**({"selected_native_pages":selected_native_pages} if selected_native_pages is not None else {})}
            prior=conn.execute("SELECT 1 FROM extraction_runs WHERE file_version_id=? AND diagnostics_json=?",(vid,json.dumps(diagnostics,ensure_ascii=False))).fetchone()
            if not prior:
                conn.execute("""INSERT INTO extraction_runs(run_id,file_version_id,extractor_name,extractor_version,status,started_at,ended_at,diagnostics_json)
                                VALUES (?,?,?,?,?,?,?,?)""",(uuid.uuid4().hex,vid,"local-reference","1",status,now,now,json.dumps(diagnostics,ensure_ascii=False)))
        return {"status":status,"standard_id":sid,"file_version_id":vid,"source_sha256":digest,"clause_spans":len(clauses),"holds":holds}

    def search_clauses(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Search clauses against the canonical global standards schema.
        Returns legacy-friendly keys for compatibility."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT c.id, c.standard_id, c.path, c.text, c.meta,
                   s.name as std_code, s.name as std_name
            FROM clauses c
            JOIN standards s ON c.standard_id = s.id
            WHERE c.text LIKE ? OR s.name LIKE ? OR c.path LIKE ?
            LIMIT ?
        """, (f"%{query}%", f"%{query}%", f"%{query}%", limit)).fetchall()
        conn.close()
        out = []
        for r in rows:
            d = dict(r)
            meta = {}
            try:
                if d.get("meta"):
                    meta = json.loads(d["meta"])
            except Exception:
                meta = {}
            d.setdefault("clause_id", d.get("path"))
            d.setdefault("title", meta.get("title") or d.get("path"))
            d.setdefault("section", meta.get("section") or "")
            d.setdefault("tags", meta.get("tags") or "")
            out.append(d)
        return out

    def get_all_clauses(self, limit: int = 100) -> List[Dict[str, Any]]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT c.*, s.name as std_code 
            FROM clauses c 
            JOIN standards s ON c.standard_id = s.id 
            LIMIT ?
        """, (limit,)).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    
    def get_schema_info(self) -> Dict[str, Any]:
        """
        Get schema information for introspection.
        Returns table names, columns, and row counts.
        """
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        info = {"tables": {}}
        
        # Get all tables
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        tables = [row[0] for row in cursor.fetchall()]
        
        for table in tables:
            # Get columns
            cursor.execute(f"PRAGMA table_info({table})")
            columns = [
                {
                    "name": col["name"],
                    "type": col["type"],
                    "not_null": bool(col["notnull"]),
                    "pk": bool(col["pk"])
                }
                for col in cursor.fetchall()
            ]
            
            # Get row count
            try:
                cursor.execute(f"SELECT COUNT(*) as cnt FROM {table}")
                row_count = cursor.fetchone()["cnt"]
            except Exception as e:
                print(f"[WARN] Could not get row count for table {table}: {e}")
                row_count = 0
            
            info["tables"][table] = {
                "columns": columns,
                "row_count": row_count
            }
        
        conn.close()
        return info
    
    def bulk_ingest_clauses(self, standard_id: str, clauses: List[Dict[str, Any]]) -> int:
        """
        Efficiently ingest multiple clauses for a standard.
        
        Args:
            standard_id: ID of the parent standard
            clauses: List of clause dictionaries with keys:
                     clause_id, section, title, text, tags (optional)
        
        Returns:
            Number of clauses inserted
        """
        if not clauses:
            return 0
        
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        
        try:
            # Batch insert
            clause_tuples = [
                (
                    standard_id,
                    cl.get("clause_id", ""),
                    cl.get("section", ""),
                    cl.get("title", ""),
                    cl.get("text", ""),
                    cl.get("tags", "")
                )
                for cl in clauses
            ]
            
            c.executemany(
                """
                INSERT INTO clauses (standard_id, clause_id, section, title, text, tags)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                clause_tuples
            )
            
            conn.commit()
            inserted = c.rowcount
            
        except Exception as e:
            conn.rollback()
            print(f"[ERROR] Bulk ingest failed: {e}")
            inserted = 0
        finally:
            conn.close()
        
        return inserted
