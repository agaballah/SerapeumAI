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
RAGService — Retrieval Augmented Generation Service

Uses DatabaseManager's FTS capabilities to find relevant context.

NEW:
    - Prefers block-level retrieval from doc_blocks_fts (section-level chunks).
    - Falls back to document-level retrieval from documents_fts if needed.
    - HYBRID RETRIEVAL: Routes queries to semantic or structured tools based on intent.
"""

from typing import List, Dict, Optional, Any

from src.infra.persistence.database_manager import DatabaseManager
from .query_router import QueryRouter, QueryType

import logging
logger = logging.getLogger(__name__)


class RAGService:
    def __init__(self, db: DatabaseManager, global_db: Optional[DatabaseManager] = None):
        self.db = db
        self.global_db = global_db
        self.router = QueryRouter()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def retrieve_context(self, query: str, limit: int = 5) -> str:
        # No unbound vector, old page, or document-level fallback.
        project_context=self._retrieve_block_level_context(query,limit)
        global_context=[]
        if self.global_db:
            try:
                from src.reference_service.reference_manager import ReferenceManager
                for row in ReferenceManager(self.db).retrieve_pinned_references(self.db.project_id,self.global_db,query,limit):
                    global_context.append(f"[Project-selected reference, review-only | {row.get('standard_title')} | edition {row.get('edition')} | {row.get('publisher')} | {row.get('region')} | {row.get('path')} | source {row.get('source_sha256')} | {(row.get('reference_provenance') or {}).get('applicability','Engineering applicability unverified')}]\n{row.get('text','')}")
            except Exception as exc:
                logger.warning("Global reference retrieval unavailable: %s",exc)
        return "\n\n".join([part for part in (project_context,"\n".join(global_context)) if part])

    def retrieve_evidence(self, query: str, limit: int = 6, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Only current native evidence may support query-time candidate extraction."""
        rows=self.db.search_current_evidence(query,project_id=project_id,limit=limit,native_only=True)
        return [{**row,"evidence_kind":"version-bound native extraction"} for row in rows]

    def retrieve_hybrid_context(
        self,
        query: str,
        limit: int = 5,
        query_type: Optional[str] = None,
    ) -> str:
        """
        NEW: Hybrid retrieval that routes queries to appropriate tools.
        
        Args:
            query: User's natural language question
            limit: Max results to return
            query_type: Optional override ("semantic", "structured_bim", "structured_schedule", "auto")
                       If "auto" or None, uses router to classify
        
        Returns:
            Formatted context string combining structured and semantic results
        """
        query = (query or "").strip()
        if not query:
            return ""
        
        # Route the query
        if query_type == "auto" or query_type is None:
            route_result = self.router.route_query(query)
            classified_type = route_result["query_type"]
        else:
            # Manual override
            classified_type = QueryType(query_type)
            route_result = {"query_type": classified_type, "original_query": query}
        
        # Execute based on classification
        if classified_type == QueryType.STRUCTURED_BIM:
            return self._retrieve_bim_context(route_result, limit)
        
        elif classified_type == QueryType.STRUCTURED_SCHEDULE:
            return self._retrieve_schedule_context(route_result, limit)
        
        else:  # SEMANTIC
            return self.retrieve_context(query, limit)

    # ------------------------------------------------------------------
    # Structured Retrieval (NEW)
    # ------------------------------------------------------------------
    def _retrieve_bim_context(self, route_result: Dict, limit: int) -> str:
        f=route_result.get("filters",{})
        rows=self.db.query_ifc_evidence(element_type=f.get("ifc_type"),level=f.get("level"),
                   name_contains=f.get("name_contains"),count_only=route_result.get("is_count",False),limit=limit)
        if not rows:
            return "No matching current IFC evidence; absence is not established."
        return "--- CURRENT IFC SOURCE RECORDS (not certified takeoff) ---\n"+ "\n".join(str(row) for row in rows)

    def _retrieve_schedule_context(self, route_result: Dict, limit: int) -> str:
        f=route_result.get("filters",{})
        rows=self.db.query_p6_evidence(is_critical=True if f.get("critical_path_only") else None,
                   count_only=route_result.get("is_count",False),limit=limit,status=f.get("status"),
                   start_after=f.get("start_after"),finish_before=f.get("finish_before"),activity_contains=f.get("activity_contains"))
        if not rows:
            return "No matching current XER evidence; absence is not established."
        return "--- CURRENT XER SOURCE RECORDS (not certified CPM; float 8-hour equivalent) ---\n"+"\n".join(str(row) for row in rows)

    # Block-level retrieval
    # ------------------------------------------------------------------
    def _retrieve_block_level_context(self, query: str, limit: int) -> str:
        rows=self.db.search_current_evidence(query,limit=limit)
        lines=[]
        for row in rows:
            kind=row["source_type"]
            location=row.get("location") or "Logical source record"
            if kind.startswith("pdf"):
                location=f"PDF page {row['page_index']+1}: "+location
            review="review-only" if ("ocr" in kind or "unverified" in kind or row["extraction_status"]!="SUCCESS") else "native extraction, not certified"
            lines.append(f"[{row['source_path']} | version {row['file_version_id']} | {location} | {review}]\n{row['text']}")
        return "\n\n".join(lines)

    def _retrieve_document_level_context(self, query: str, limit: int) -> str:
        """
        Original document-level retrieval using documents_fts.

        Kept as a fallback in case block index is empty or not available.
        """
        results = self.db.search_documents(query, limit=limit)
        if not results:
            return ""

        context_parts: List[str] = []
        context_parts.append("--- RELEVANT PROJECT DOCUMENTS ---")
        
        for r in results:
            doc_id = r["doc_id"]
            filename = r["file_name"]

            payload = self.db.get_document_payload(doc_id)
            full_text = payload.get("text", "") or ""
            
            # Simple heuristic: if text is < 2000 chars, include all. 
            # If larger, truncate to keep prompt size under control.
            max_chars = 3000
            if len(full_text) > max_chars:
                display_text = full_text[:max_chars] + "..."
            else:
                display_text = full_text
            
            context_parts.append(f"File: {filename}")
            context_parts.append(f"Content:\n{display_text}\n")
            
            
            # [NEW] Append Vision Data
            logger.debug(f"Checking vision for {doc_id}")
            pages = self.db.list_pages(doc_id)
            logger.debug(f"Found {len(pages)} pages")
            vision_segments = []
            for p in pages:
                 v = (p.get("vision_detailed") or "").strip()
                 if v and len(v) > 10:
                     vision_segments.append(f"[Page {p['page_index']+1} Vision]: {v}")
            
            if vision_segments:
                context_parts.append(f"--- Vision Analysis (File: {filename}) ---")
                context_parts.append("\n".join(vision_segments))
                context_parts.append("")

        return "\n".join(context_parts)
