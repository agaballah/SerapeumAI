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
schedule_query_tool.py — Schedule Query Tool for LLM Tool Calling
------------------------------------------------------------------

Enables the LLM to query structured schedule data from the database.
Part of Sprint 3: The "Thinker" (Chat UI & Agentic Workflows).
"""

from typing import Any, Dict, Optional
from src.tools.base_tool import BaseTool


class ScheduleQueryTool(BaseTool):
    """Tool for querying schedule activities from the database."""
    
    def __init__(self, db):
        """
        Initialize schedule query tool.
        
        Args:
            db: DatabaseManager instance
        """
        self.db = db
    
    @property
    def name(self) -> str:
        return "query_schedule"
    
    @property
    def description(self) -> str:
        return (
            "Query version-bound construction schedule activities from imported Primavera P6 XER files. "
            "Use this to retrieve source dates, recorded float-derived classifications and counts. "
            "Can filter by criticality status."
        )
    
    def execute(
        self,
        is_critical: Optional[bool] = None,
        count_only: bool = False,
        file_version_id: Optional[str] = None,
        **kwargs
    ) -> str:
        """
        Execute schedule query.
        
        Args:
            is_critical: Filter by critical path (True for critical activities only)
            count_only: If True, return count only; if False, return list
            
        Returns:
            Formatted string with query results
        """
        try:
            rows=self.db.query_p6_evidence(file_version_id=file_version_id,is_critical=is_critical,count_only=count_only,limit=20)
            if not rows:
                return "No matching version-bound XER records; missing float is unknown, not non-critical."
            if count_only:
                return "\n".join(["Counts of matching imported activities per source version (not independently verified CPM):"]+
                    [f"{r['count']} | {r['source_path']} | version {r['file_version_id']}" for r in rows])
            lines=["Source XER records (up to 20; float displayed as 8-hour equivalent, not certified CPM):"]
            for r in rows:
                lines.append(f"{r['code']}: {r['name']} | {r['start_date']} to {r['finish_date']} | "
                             f"float {r['total_float']} | {r['source_path']} | version {r['file_version_id']}")
            return "\n".join(lines)

        except Exception as e:
            return f"Error querying schedule data: {str(e)}"
    
    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "is_critical": {
                    "type": "boolean",
                    "description": (
                        "Filter by critical path status. "
                        "Set to true to get only critical path activities, "
                        "false for non-critical, or omit to get all activities."
                    )
                },
                "file_version_id": {"type":"string","description":"Exact XER file-version ID; omit for current registered versions."},
                "count_only": {
                    "type": "boolean",
                    "description": "If true, return only the count; if false, return a list of activities",
                    "default": False
                }
            },
            "required": []
        }
