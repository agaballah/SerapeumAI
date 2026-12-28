import json
import logging
from typing import List, Dict, Any, Optional
from src.domain.facts.models import Fact, Link, FactStatus, normalize_rejection_status
from src.infra.persistence.database_manager import DatabaseManager

logger = logging.getLogger(__name__)

class FactRepository:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def update_fact_status(self, fact_id: str, new_status: str) -> bool:
        """
        Canonical human-review state transition for facts.

        This is the single domain path used by UI review actions so that
        Certify/Reject update the same fact.status values consumed by
        FactQueryAPI, CoverageGate, and chat.
        """
        status = normalize_rejection_status(str(new_status or "").upper())
        allowed = {s.value for s in FactStatus}
        if status not in allowed:
            raise ValueError(f"Unsupported fact status: {new_status}")

        existing = self.db.execute(
            "SELECT fact_id,project_id,fact_type,subject_id,unit,method_id FROM facts WHERE fact_id = ?",
            (fact_id,),
        ).fetchone()
        if not existing:
            return False

        if existing["method_id"] in ("document_builder.semantic_extract.v2","schedule_builder.native_mspdi_source.v1") and status in ("VALIDATED","HUMAN_CERTIFIED"):
            # Unqualified old semantic claims and native MSPDI literal source
            # observations are not independently governing schedule/project facts.
            return False
        if existing["fact_type"] in ("project.assertion.bid_current","project.assertion.bid_prior","project.observation.raster_dimension","project.observation.raster_visual_region","project.observation.mpp_native_schedule","project.observation.printed_programme_label","project.observation.cobie_space_reconciliation","project.observation.cobie_door_reconciliation","project.observation.cobie_component_type_reference","project.observation.ifc_distribution_system_source","project.observation.ifc_material_assignment_source","project.observation.explicit_revision_difference","project.observation.schedule_logic_screen","project.observation.written_requirement_value","project.observation.ifc_workbook_quantity_reconciliation","project.observation.written_drawing_dimension","project.observation.pdf_drawing_region","project.observation.pdf_visual_region","project.observation.drawing_note_reconciliation","project.observation.drawing_sheet_register","project.observation.drawing_view_register","project.observation.drawing_schedule_reconciliation","project.observation.ruled_table_source","project.observation.door_workgroup","project.observation.written_quantity_occurrence","project.observation.native_statement","project.observation.authored_register_row","project.observation.register_activity_reference") and status in ("VALIDATED","HUMAN_CERTIFIED"):
            # Exact source observation is not a settled payment entitlement.
            return False
        if status == FactStatus.HUMAN_CERTIFIED.value and existing["fact_type"] == "project.assertion.numeric":
            from src.application.services.fact_source_review import current_numeric_assertion_group
            members=current_numeric_assertion_group(self.db,existing["project_id"],existing["subject_id"],existing["unit"])
            if fact_id not in {m["fact_id"] for m in members} or len({m["value"] for m in members}) != 1:
                return False

        self.db.execute(
            "UPDATE facts SET status = ?, updated_at = ? WHERE fact_id = ?",
            (status, self.db._ts(), fact_id),
        )
        self.db.commit()
        logger.info("Fact %s review status updated to %s", fact_id, status)
        return True

    def certify_fact(self, fact_id: str) -> bool:
        """Promote a fact to HUMAN_CERTIFIED so it becomes governing truth."""
        return self.update_fact_status(fact_id, FactStatus.HUMAN_CERTIFIED.value)

    def reject_fact(self, fact_id: str) -> bool:
        """Reject a fact so it is excluded from trusted answer paths."""
        return self.update_fact_status(fact_id, FactStatus.REJECTED.value)

    def save_facts(self, facts: List[Fact]):
        if not facts:
            return

        with self.db.transaction():
            for fact in facts:
                # Rebuilding the exact same source-derived fact must not
                # erase a human review. A changed assertion or lineage must
                # return to candidate status rather than inherit a decision.
                val_json = json.dumps(fact.value) if isinstance(fact.value, (dict, list)) else str(fact.value)
                as_of_json = json.dumps(fact.as_of)
                scope_json = json.dumps(fact.scope) if fact.scope is not None else None
                existing = self.db.execute(
                    "SELECT * FROM facts WHERE fact_id=?", (fact.fact_id,)).fetchone()
                status = fact.status.value
                if existing:
                    if existing["project_id"] != fact.project_id:
                        raise ValueError("Fact ID belongs to another project")
                    reviewed = normalize_rejection_status(existing["status"]) in ("HUMAN_CERTIFIED", "REJECTED", "SUPERSEDED")
                    if reviewed:
                        def canonical(raw):
                            try:
                                return json.dumps(json.loads(raw), sort_keys=True, ensure_ascii=False)
                            except (ValueError, TypeError):
                                return raw

                        old_inputs = {(r[0], canonical(r[1]), r[2]) for r in self.db.execute(
                            "SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",
                            (fact.fact_id,)).fetchall()}
                        new_inputs = {(i.file_version_id, canonical(json.dumps(i.location)), i.input_kind) for i in fact.inputs}
                        unchanged = (
                            existing["fact_type"] == fact.fact_type
                            and existing["subject_kind"] == fact.subject_kind
                            and existing["subject_id"] == fact.subject_id
                            and existing["value_type"] == fact.value_type.value
                            and canonical(existing["value_json"]) == canonical(val_json)
                            and existing["method_id"] == fact.method_id
                            and canonical(existing["as_of_json"]) == canonical(as_of_json)
                            and canonical(existing["scope_json"]) == canonical(scope_json)
                            and existing["unit"] == fact.unit
                            and old_inputs == new_inputs
                        )
                        if unchanged:
                            continue
                        status = FactStatus.CANDIDATE.value
                    elif existing["status"] == FactStatus.CANDIDATE.value:
                        # Re-running a builder is not an explicit validation
                        # or engineer decision for an existing candidate.
                        status = FactStatus.CANDIDATE.value

                self.db.execute(
                    """
                    INSERT INTO facts
                    (fact_id, project_id, fact_type, subject_kind, subject_id,
                     value_type, value_json, status, method_id, created_at, updated_at, as_of_json,scope_json,unit)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(fact_id) DO UPDATE SET
                    fact_type=excluded.fact_type,subject_kind=excluded.subject_kind,
                    subject_id=excluded.subject_id,value_type=excluded.value_type,
                    value_json=excluded.value_json,value_num=NULL,value_text=NULL,value_bool=NULL,
                    status=excluded.status,method_id=excluded.method_id,updated_at=excluded.updated_at,
                    as_of_json=excluded.as_of_json,scope_json=excluded.scope_json,unit=excluded.unit
                    """,
                    (
                        fact.fact_id, fact.project_id, fact.fact_type, fact.subject_kind, fact.subject_id,
                        fact.value_type.value, val_json, status, fact.method_id,
                        fact.created_at, fact.updated_at, as_of_json,scope_json,fact.unit
                    )
                )

                # 2. Fact Inputs (Lineage)
                # clear old inputs for this fact
                self.db.execute("DELETE FROM fact_inputs WHERE fact_id=?", (fact.fact_id,))
                
                for inp in fact.inputs:
                    self.db.execute(
                        """
                        INSERT INTO fact_inputs (fact_id, file_version_id, location_json, input_kind)
                        VALUES (?, ?, ?, ?)
                        """,
                        (fact.fact_id, inp.file_version_id, json.dumps(inp.location), inp.input_kind)
                    )

    def update_link_status(self, link_id: str, new_status: str) -> bool:
        from src.domain.facts.models import LinkStatus
        target=str(new_status).upper()
        if target not in {s.value for s in LinkStatus}:raise ValueError("Unsupported link status")
        row=self.db.execute("SELECT project_id,method_id,status FROM links WHERE link_id=?",(link_id,)).fetchone()
        if not row or row["project_id"]!=self.db.project_id:return False
        if row["method_id"]=="related_evidence_candidate.v1" and target!="REJECTED":return False
        self.db.execute("UPDATE links SET status=?,validated_at=? WHERE link_id=?",(target,self.db._ts() if target=="VALIDATED" else None,link_id));self.db.commit()
        return True

    def save_links(self, links: List[Link]):
        if not links:
            return

        with self.db.transaction():
            for link in links:
                if link.method_id=="related_evidence_candidate.v1" and link.project_id!=self.db.project_id:raise ValueError("Link belongs to another project")
                existing=self.db.execute("SELECT project_id,method_id,status FROM links WHERE link_id=?",(link.link_id,)).fetchone()
                if existing and existing["project_id"]!=link.project_id:raise ValueError("Link identifier belongs to another project")
                if link.method_id=="related_evidence_candidate.v1":
                    if link.status.value!="CANDIDATE" or link.confidence_tier!="CANDIDATE":raise ValueError("Related evidence remains candidate-only.")
                    if existing and (existing["method_id"]!=link.method_id or existing["status"]=="REJECTED"):continue
                if existing and existing["method_id"]=="related_evidence_candidate.v1" and link.method_id!=existing["method_id"]:raise ValueError("Related evidence link cannot be overwritten.")
                self.db.execute(
                    """
                    INSERT OR REPLACE INTO links 
                    (link_id, project_id, link_type, from_kind, from_id, to_kind, to_id, 
                     status, confidence, confidence_tier, method_id, created_at, validated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        link.link_id, link.project_id, link.link_type, link.from_kind, link.from_id,
                        link.to_kind, link.to_id, link.status.value, link.confidence, 
                        link.confidence_tier, link.method_id, link.created_at, link.validated_at
                    )
                )
    
    def query_facts(
        self,
        fact_type: Optional[str] = None,
        subject_id: Optional[str] = None,
        subject_kind: Optional[str] = None,
        status: str = "CANDIDATE",
        project_id: Optional[str] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """
        Query facts with filters.
        Returns list of fact records as dicts.
        """
        sql = "SELECT * FROM facts WHERE 1=1"
        params = []
        
        if fact_type:
            sql += " AND fact_type = ?"
            params.append(fact_type)
        
        if subject_id:
            sql += " AND subject_id = ?"
            params.append(subject_id)
        
        if subject_kind:
            sql += " AND subject_kind = ?"
            params.append(subject_kind)
        
        if status:
            sql += " AND status = ?"
            params.append(status)
        
        if project_id:
            sql += " AND project_id = ?"
            params.append(project_id)
        
        sql += f" ORDER BY created_at DESC LIMIT {limit}"
        
        rows = self.db.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]
    
    def get_fact_lineage(self, fact_id: str) -> List[Dict[str, Any]]:
        """Get lineage/provenance for a fact."""
        rows = self.db.execute(
            """
            SELECT fi.*, fv.source_path, fv.file_ext
            FROM fact_inputs fi
            JOIN file_versions fv ON fi.file_version_id = fv.file_version_id
            WHERE fi.fact_id = ?
            """,
            (fact_id,)
        ).fetchall()
        return [dict(row) for row in rows]

    # ──────────────────────────────────────────────────────────────────────
    # CAD evidence queries — deterministic lookups for DXF-derived data
    # ──────────────────────────────────────────────────────────────────────

    def _cad_version_in_project(self, project_id, file_version_id):
        if not project_id or not file_version_id:
            return False
        mounted = getattr(self.db, "project_id", None)
        if mounted and mounted != project_id:
            return False
        return self.db.execute(
            "SELECT 1 FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id "
            "WHERE fv.file_version_id=? AND fr.project_id=?",
            (file_version_id, project_id)
        ).fetchone() is not None

    def query_cad_layers(
        self, project_id: str, file_version_id: str
    ) -> List[Dict[str, Any]]:
        """Return all layer records for a file version, with entity counts."""
        if not self._cad_version_in_project(project_id, file_version_id):
            return []
        rows = self.db.execute(
            """
            SELECT l.layer_name, l.color, l.linetype, l.frozen, l.locked, l.on_flag,
                   COALESCE(e.cnt, 0) AS entity_count, l.raw_json
            FROM cad_layers l
            LEFT JOIN (
                SELECT layer, file_version_id, COUNT(*) AS cnt
                FROM cad_entities
                GROUP BY layer, file_version_id
            ) e ON e.file_version_id = l.file_version_id AND e.layer = l.layer_name
            WHERE l.file_version_id = ?
            ORDER BY l.layer_name
            """,
            (file_version_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def count_cad_entities_by_type(
        self, project_id: str, file_version_id: str, entity_type: str
    ) -> int:
        """Return count of entities of a given type on a file version."""
        if not self._cad_version_in_project(project_id, file_version_id):
            return 0
        row = self.db.execute(
            """
            SELECT COUNT(*) AS cnt FROM cad_entities
            WHERE file_version_id = ? AND entity_type = ?
            """,
            (file_version_id, entity_type),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def count_cad_entities_on_layer(
        self, project_id: str, file_version_id: str, layer_name: str
    ) -> int:
        """Return count of entities on a given layer."""
        if not self._cad_version_in_project(project_id, file_version_id):
            return 0
        row = self.db.execute(
            """
            SELECT COUNT(*) AS cnt FROM cad_entities
            WHERE file_version_id = ? AND layer = ?
            """,
            (file_version_id, layer_name),
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def cad_modelspace_layer_inventory(self, project_id: str, file_version_id: str, layer_name: str):
        """Exact top-level handles across the existing geometry/text/dimension tables."""
        if not self._cad_version_in_project(project_id,file_version_id):
            return []
        rows=self.db.execute("""
            SELECT handle,entity_type,layer FROM cad_entities
            WHERE file_version_id=? AND lower(layout) IN ('model','modelspace')
            UNION ALL
            SELECT handle,entity_type,layer FROM cad_text_annotations
            WHERE file_version_id=? AND lower(json_extract(raw_json,'$.layout')) IN ('model','modelspace')
            UNION ALL
            SELECT handle,'DIMENSION' AS entity_type,layer FROM cad_dimensions
            WHERE file_version_id=? AND lower(json_extract(raw_json,'$.layout')) IN ('model','modelspace')
        """,(file_version_id,)*3).fetchall()
        return [dict(row) for row in rows if row["layer"].casefold()==layer_name.casefold()]

    def list_cad_inserts_on_layer(
        self, project_id: str, file_version_id: str, layer_name: str
    ) -> List[Dict[str, Any]]:
        """Return INSERT entities on a specific layer (for counting/retrieval)."""
        if not self._cad_version_in_project(project_id, file_version_id):
            return []
        rows = self.db.execute(
            """
            SELECT handle, raw_json FROM cad_entities
            WHERE file_version_id = ? AND entity_type = 'INSERT' AND layer = ?
            ORDER BY handle
            """,
            (file_version_id, layer_name),
        ).fetchall()
        result = []
        for r in rows:
            try:
                d = json.loads(r["raw_json"]) if r["raw_json"] else {}
            except Exception:
                d = {}
            d["handle"] = r["handle"]
            result.append(d)
        return result

    def list_cad_text_annotations(
        self, project_id: str, file_version_id: str
    ) -> List[Dict[str, Any]]:
        """Return all TEXT/MTEXT annotations for a file version."""
        if not self._cad_version_in_project(project_id, file_version_id):
            return []
        rows = self.db.execute(
            """
            SELECT handle, entity_type, layer, text_content, x, y, z,
                   rotation_deg, height, source_file, raw_json
            FROM cad_text_annotations
            WHERE file_version_id = ?
            ORDER BY handle
            """,
            (file_version_id,),
        ).fetchall()
        result=[]
        for row in rows:
            item=dict(row)
            try:
                raw=json.loads(item.pop("raw_json") or "{}")
                if not isinstance(raw,dict):raw={}
            except (ValueError,TypeError):
                raw={}
            item["raw_text"]=raw.get("raw_text",item["text_content"])
            item["plain_text"]=raw.get("plain_text",item["text_content"])
            result.append(item)
        return result

    def list_cad_dimensions(
        self, project_id: str, file_version_id: str
    ) -> List[Dict[str, Any]]:
        """Return all dimension records for a file version."""
        if not self._cad_version_in_project(project_id, file_version_id):
            return []
        rows = self.db.execute(
            """
            SELECT handle, layer, dimension_type, measurement,
                   text_override, dimstyle, raw_json
            FROM cad_dimensions
            WHERE file_version_id = ?
            ORDER BY handle
            """,
            (file_version_id,),
        ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            try:
                raw = json.loads(item.pop("raw_json") or "{}")
                if not isinstance(raw, dict):
                    raw = {}
            except (ValueError, TypeError):
                raw = {}
            item.update({k: raw.get(k) for k in ("measurement_status", "source_recorded_measurement",
                "geometry_derived_measurement", "measurement_unit","source_display_status","source_display_observations")})
            if item["measurement_status"] not in ("SOURCE_AND_GEOMETRY_AGREE", "SOURCE_RECORDED_ONLY",
                    "GEOMETRY_DERIVED_ONLY", "SOURCE_GEOMETRY_CONFLICT_HOLD", "SCALAR_UNAVAILABLE"):
                item["measurement_status"] = "LEGACY_DIMENSION_REEXTRACTION_REQUIRED"
                item["measurement"] = None
            elif item["measurement_status"] in ("SOURCE_GEOMETRY_CONFLICT_HOLD","SCALAR_UNAVAILABLE"):
                item["measurement"] = None
            out.append(item)
        return out

    def get_cad_drawing_summary(
        self, project_id: str, file_version_id: str
    ) -> Optional[Dict[str, Any]]:
        """Return the drawing-level metadata summary."""
        if not self._cad_version_in_project(project_id, file_version_id):
            return None
        row = self.db.execute(
            """
            SELECT drawing_version, modelspace_entity_count, layer_count,
                   layout_count, cap_reached, raw_json
            FROM cad_drawings
            WHERE file_version_id = ?
            """,
            (file_version_id,),
        ).fetchone()
        return dict(row) if row else None
