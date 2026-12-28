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
reference_manager — manages reference corpora used for grounding, citations, and lookups.

Concepts
--------
ReferenceSet: a named collection of items (documents or external pointers) the user
may switch between when chatting/analyzing.

Storage
-------
- KV: reference:sets:index               -> [ {id,name,created,meta}, ... ]
- KV: reference:set:<id>                 -> { id, name, items: [ {type, doc_id|href|path, title, tags, meta}, ... ] }
- KV: reference:active:<project_id>      -> <set_id>  (which set is active for a project)

Item types (minimal)
--------------------
- "doc"     : internal document; requires doc_id
- "external": any URL or path; requires href or path

Public API
----------
ReferenceManager(db)
  - list_sets() -> list[dict]
  - get_set(set_id) -> dict|None
  - create_set(name, items=None, meta=None) -> dict
  - add_items(set_id, items) -> dict
  - remove_item(set_id, predicate) -> dict
  - set_active(project_id, set_id) -> None
  - get_active(project_id) -> dict|None
  - build_context(set_id, *, max_chars=200_000) -> str  # concatenated text of doc items (for quick contexts)
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Sequence

from src.infra.persistence.database_manager import DatabaseManager


class ReferenceManager:
    def set_governing_reference(self, project_id, standard_id, path, *, global_db, reason, confirmed=False):
        from src.application.services.procedure_catalog import governing_selection
        selection=governing_selection(self.db,global_db,project_id,standard_id,path,reason=reason,confirmed=confirmed)
        self.db.set_kv(f"reference:governing:{project_id}",selection)
        return selection

    def get_governing_reference(self, project_id):
        value=self.db.get_kv(f"reference:governing:{project_id}")
        return value if isinstance(value, dict) and value.get("standard_id") and value.get("path") else None

    def clear_governing_reference(self, project_id):
        self.db.set_kv(f"reference:governing:{project_id}", None)
    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # ------------------------------ Sets --------------------------------- #

    def list_sets(self) -> List[Dict[str, Any]]:
        idx = self.db.get_kv("reference:sets:index") or []
        return [x for x in idx if isinstance(x, dict)]

    def get_set(self, set_id: str) -> Optional[Dict[str, Any]]:
        s = self.db.get_kv(f"reference:set:{set_id}") or None
        return s if isinstance(s, dict) else None

    def create_set(self, name: str, *, items: Optional[Sequence[Dict[str, Any]]] = None, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        set_id = self._new_id(name)
        rec = {"id": set_id, "name": name, "created": int(time.time()), "meta": meta or {}, "items": list(items or [])}
        self.db.set_kv(f"reference:set:{set_id}", rec)

        idx = self.list_sets()
        idx = [x for x in idx if x.get("id") != set_id]
        idx.append({"id": set_id, "name": name, "created": rec["created"], "meta": rec["meta"]})
        self.db.set_kv("reference:sets:index", idx)
        return rec

    def add_items(self, set_id: str, items: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
        s = self.get_set(set_id) or {"id": set_id, "name": set_id, "created": int(time.time()), "meta": {}, "items": []}
        cur = list(s.get("items") or [])
        for it in items:
            if isinstance(it, dict):
                cur.append(it)
        s["items"] = cur
        self.db.set_kv(f"reference:set:{set_id}", s)
        return s

    def remove_item(self, set_id: str, predicate) -> Dict[str, Any]:
        """
        predicate: callable(item_dict) -> bool; items returning True are REMOVED
        """
        s = self.get_set(set_id) or {"id": set_id, "name": set_id, "created": int(time.time()), "meta": {}, "items": []}
        cur = list(s.get("items") or [])
        keep = [it for it in cur if not predicate(it)]
        s["items"] = keep
        self.db.set_kv(f"reference:set:{set_id}", s)
        return s

    # ------------------------------ Active -------------------------------- #

    def set_active(self, project_id: str, set_id: str) -> None:
        self.db.set_kv(f"reference:active:{project_id}", set_id)

    def get_active(self, project_id: str) -> Optional[Dict[str, Any]]:
        set_id = self.db.get_kv(f"reference:active:{project_id}") or None
        if not isinstance(set_id, str):
            return None
        return self.get_set(set_id)

    def pin_standard(self, project_id: str, set_id: str, global_db, standard_id: int) -> Dict[str, Any]:
        """Explicit engineer selection of a specific source/edition; not certification."""
        import json
        if self.db.project_id and self.db.project_id!=project_id:
            raise ValueError("Reference selection is outside active project")
        row=global_db.get_standard(standard_id)
        if not row:
            raise ValueError("Reference edition not found")
        meta=json.loads(row.get("meta") or "{}")
        from src.reference_service.reference_authority import identity_holds
        if identity_holds(meta):
            raise ValueError("Reference identity or cross-project authority is incomplete: "+"; ".join(identity_holds(meta)))
        if not all(meta.get(k) for k in ("edition","source_sha256","archive_relpath","code","region")):
            raise ValueError("Reference edition has no immutable local source")
        from src.infra.persistence.original_archive import resolve_archive,sha256_file
        source=resolve_archive(global_db.root_dir,meta["source_sha256"],meta["archive_relpath"])
        if not source.is_file() or sha256_file(source)!=meta["source_sha256"]:
            raise ValueError("Reference source archive is missing or corrupt")
        if not global_db.execute("SELECT 1 FROM clauses WHERE standard_id=? LIMIT 1",(standard_id,)).fetchone():
            raise ValueError("Reference contains no indexed text")
        selected=self.get_set(set_id)
        if not selected or (selected.get("meta") or {}).get("project_id") not in (None,project_id):
            raise ValueError("Reference set is not owned by active project")
        selected.setdefault("meta",{})["project_id"]=project_id
        for item in selected.get("items",[]):
            if item.get("type")=="standard" and item.get("standard_id")==standard_id and item.get("status")=="SELECTED" and item.get("file_version_id")==meta["file_version_id"]:
                self.set_active(project_id,set_id)
                return item
        # Keep prior choices; only one active edition per code and region.
        for item in selected.get("items",[]):
            if item.get("type")=="standard" and item.get("code")==meta["code"] and item.get("region")==meta["region"] and item.get("status")=="SELECTED":
                item["status"]="SUPERSEDED"
        item={"type":"standard","standard_id":standard_id,"code":meta["code"],"edition":meta["edition"],"region":meta["region"],
              "source_sha256":meta["source_sha256"],"publisher":meta["publisher"],"source_type":meta["source_type"],
              "file_version_id":meta["file_version_id"],"status":"SELECTED","selected_at":int(time.time())}
        selected.setdefault("items",[]).append(item)
        self.db.set_kv(f"reference:set:{set_id}",selected)
        self.set_active(project_id,set_id)
        return item

    def retrieve_pinned_references(self, project_id: str, global_db, query: str, limit: int=6):
        import json
        from src.infra.persistence.original_archive import resolve_archive,sha256_file
        from src.reference_service.reference_authority import identity_holds
        if self.db.project_id and self.db.project_id!=project_id:
            return []
        active=self.get_active(project_id)
        if not active or (active.get("meta") or {}).get("project_id")!=project_id:
            return []
        selected={it["standard_id"]:it for it in active.get("items",[]) if it.get("type")=="standard" and it.get("status")=="SELECTED"}
        rows=[]
        verified_archives={}
        for row in global_db.search_standards(query,limit=limit,standard_ids=list(selected)):
            try:
                meta=json.loads(row.get("standard_meta") or "{}")
                pinned=selected[row["standard_id"]]
                if identity_holds(meta) or any(meta.get(k)!=pinned.get(k) for k in ("source_sha256","edition","region","publisher","source_type","file_version_id")):
                    continue
                source=resolve_archive(global_db.root_dir,pinned["source_sha256"],meta["archive_relpath"])
                digest=pinned["source_sha256"]
                if digest not in verified_archives:
                    verified_archives[digest]=source.is_file() and sha256_file(source)==digest
                if not verified_archives[digest]:
                    continue
                contested=global_db.execute("SELECT COUNT(DISTINCT text) FROM clauses WHERE standard_id=? AND lower(trim(path))=lower(trim(?))",(row["standard_id"],row["path"])).fetchone()[0]
                if contested>1 or row["path"] in meta.get("conflict_locators",[]):
                    continue
                clause=json.loads(row.get("clause_meta") or "{}")
                if clause.get("source_sha256")!=digest or not row.get("path"):
                    continue
                from src.reference_service.native_reference_pages import verify_indexed_clause
                verify_indexed_clause(source,meta["source_path"],row["path"],row["text"],clause)
                rows.append({**row,"edition":pinned["edition"],"source_sha256":pinned["source_sha256"],
                             "source_path":meta["source_path"],"file_version_id":meta.get("file_version_id"),"archive_path":str(source),"quality":clause.get("quality"),
                             "publisher":pinned["publisher"],"source_type":pinned["source_type"],"region":pinned["region"],
                             "reference_provenance":meta.get("reference_provenance"),"applicability":"ENGINEER_SELECTED_REVIEW_ONLY","reference_status":"PROJECT_SELECTED_REVIEW_ONLY"})
            except (ValueError,KeyError,OSError,RuntimeError,TypeError,ImportError):
                continue
        return rows

    # ------------------------------ Context -------------------------------- #

    def build_context(self, set_id: str, *, max_chars: int = 200_000) -> str:
        """
        Concatenate text from doc items up to max_chars. Best-effort if docs missing.
        """
        s = self.get_set(set_id)
        if not s:
            return ""
        out = []
        total = 0
        for it in s.get("items") or []:
            if not isinstance(it, dict):
                continue
            if it.get("type") == "doc":
                doc_id = str(it.get("doc_id") or "")
                if not doc_id:
                    continue
                payload = self.db.get_document_payload(doc_id)
                txt = payload.get("text") or ""
                if not txt:
                    continue
                left = max(0, int(max_chars) - total)
                if left <= 0:
                    break
                frag = txt[:left]
                out.append(frag)
                total += len(frag)
        return "\n\n".join(out)

    # ------------------------------ Utils ---------------------------------- #

    def _new_id(self, name: str) -> str:
        import hashlib
        # SHA1 used for ID generation only, not cryptography
        h = hashlib.sha1(usedforsecurity=False)
        h.update(f"{name}:{time.time()}".encode("utf-8", errors="ignore"))
        return h.hexdigest()[:16]
