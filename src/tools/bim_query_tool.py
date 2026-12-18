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
bim_query_tool.py — BIM Query Tool for LLM Tool Calling
--------------------------------------------------------

Enables the LLM to query structured BIM data from the database.
Part of Sprint 3: The "Thinker" (Chat UI & Agentic Workflows).
"""

from typing import Any, Dict, Optional
from src.tools.base_tool import BaseTool


class BIMQueryTool(BaseTool):
    """Tool for querying BIM elements from the database."""
    
    def __init__(self, db):
        """
        Initialize BIM query tool.
        
        Args:
            db: DatabaseManager instance
        """
        self.db = db
    
    @property
    def name(self) -> str:
        return "query_bim"
    
    @property
    def description(self) -> str:
        return (
            "Query BIM (Building Information Model) elements from IFC files. "
            "Use this to count or list building elements like doors, windows, walls, columns, etc. "
            "Can filter by element type and level/floor."
        )
    
    def execute(
        self,
        element_type: Optional[str] = None,
        level: Optional[str] = None,
        count_only: bool = False,
        file_version_id: Optional[str] = None,
        **kwargs
    ) -> str:
        """
        Execute BIM query.
        
        Args:
            element_type: IFC element type (e.g., "IfcDoor", "IfcWindow")
            level: Building level (e.g., "Level 1", "Level 3")
            count_only: If True, return count only; if False, return list
            
        Returns:
            Formatted string with query results
        """
        try:
            rows = self.db.query_ifc_evidence(file_version_id=file_version_id,
                                               element_type=element_type,level=level,
                                               count_only=count_only)
            if not rows:
                return "No matching version-bound IFC evidence; this does not establish that the elements are absent."
            if count_only:
                lines = ["Extracted IFC product counts (per source version; not a verified takeoff):"]
                for row in rows:
                    lines.append(f"{row['count']} | {row['source_path']} | version {row['file_version_id']}")
                return "\n".join(lines)
            lines = ["IFC source records (up to 20; not a verified takeoff):"]
            for row in rows:
                lines.append(f"{row['name'] or row['element_id']} ({row['entity_type']}) | "
                             f"level {row['level'] or 'not recorded'} | GUID {row['element_id']} | "
                             f"{row['source_path']} | version {row['file_version_id']}")
            return "\n".join(lines)

        except Exception as e:
            return f"Error querying BIM data: {str(e)}"
    
    def get_parameters_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "element_type": {
                    "type": "string",
                    "description": (
                        "IFC element type to filter by. Common types: "
                        "IfcDoor, IfcWindow, IfcWall, IfcColumn, IfcBeam, IfcSlab, IfcStair, IfcRoof"
                    ),
                    "enum": [
                        "IfcDoor", "IfcWindow", "IfcWall", "IfcColumn",
                        "IfcBeam", "IfcSlab", "IfcStair", "IfcRoof", "IfcSpace"
                    ]
                },
                "level": {
                    "type": "string",
                    "description": "Building level/floor to filter by (e.g., 'Level 1', 'Level 3')"
                },
                "file_version_id": {
                    "type": "string",
                    "description": "Exact IFC file-version ID. Omit to search current registered versions only."
                },
                "count_only": {
                    "type": "boolean",
                    "description": "If true, return only the count; if false, return a list of elements",
                    "default": False
                }
            },
            "required": []
        }
