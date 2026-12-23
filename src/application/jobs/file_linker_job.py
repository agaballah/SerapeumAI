import os
import hashlib
import json
import logging
from typing import Dict, Any
from src.application.jobs.job_base import Job

logger = logging.getLogger(__name__)

class FileLinkerJob(Job):
    """
    Job: FILE_LINKER
    Scans the registry for "Sibling Files" (same basename, different extension)
    and proposes unverified REPRESENTATION_OF links for engineer review.
    """
    
    TYPE_NAME = "FILE_LINKER"
    
    def __init__(self, job_id: str, project_id: str, target_file_id: str):
        super().__init__(job_id, project_id, priority=20)
        self.target_file_id = target_file_id

    @property
    def type_name(self) -> str:
        return self.TYPE_NAME

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "target_file_id": self.target_file_id
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Job':
        return cls(
            job_id=data["job_id"],
            project_id=data["project_id"],
            target_file_id=data["target_file_id"]
        )

    def run(self, context) -> Any:
        db = context["db"]
        
        if getattr(db, "project_id", None) and db.project_id != self.project_id:
            return {"status": "skipped", "reason": "outside_mounted_project"}

        # Match names only as a review suggestion. Both endpoints must be
        # the exact current document projections in this project. Keep any
        # human decision and any existing evidence on that version pair.
        with db.transaction():
            target = db.execute(
                "SELECT file_id, first_seen_path FROM file_registry WHERE file_id=? AND project_id=?",
                (self.target_file_id, self.project_id)
            ).fetchone()
            if not target or not target["first_seen_path"]:
                return {"status": "skipped", "reason": "target_not_found_or_unbound"}

            path = target["first_seen_path"]
            directory = os.path.dirname(path)
            basename = os.path.splitext(os.path.basename(path))[0]
            candidates = db.execute(
                "SELECT file_id, first_seen_path FROM file_registry WHERE project_id=? AND file_id<>?",
                (self.project_id, self.target_file_id)
            ).fetchall()

            linked_count = 0
            for cand in candidates:
                c_path = cand["first_seen_path"]
                if not c_path or os.path.dirname(c_path) != directory:
                    continue
                if os.path.splitext(os.path.basename(c_path))[0] != basename:
                    continue

                parent_id, child_id = self._determine_hierarchy(
                    (self.target_file_id, os.path.splitext(path)[1].lower()),
                    (cand["file_id"], os.path.splitext(c_path)[1].lower())
                )
                if not parent_id or not child_id:
                    continue
                v_parent = self._get_current_version(db, parent_id)
                v_child = self._get_current_version(db, child_id)
                if not v_parent or not v_child:
                    continue

                # Do not truncate version digests and never REPLACE reviewed rows.
                key = json.dumps([self.project_id, v_parent, v_child], separators=(",", ":"))
                link_id = "link_file_candidate_" + hashlib.sha256(key.encode("utf-8")).hexdigest()
                cur = db.execute("""
                    INSERT INTO links(link_id, project_id, link_type, from_kind, from_id,
                        to_kind, to_id, status, confidence, confidence_tier, method_id, created_at, validated_at)
                    SELECT ?,?, 'REPRESENTATION_OF', 'file_version', ?, 'file_version', ?,
                        'CANDIDATE', 0.0, 'CANDIDATE', 'heuristic_exact_basename_candidate_v3', ?, NULL
                    WHERE NOT EXISTS (
                        SELECT 1 FROM links WHERE project_id=? AND link_type='REPRESENTATION_OF'
                        AND from_kind='file_version' AND to_kind='file_version'
                        AND ((from_id=? AND to_id=?) OR (from_id=? AND to_id=?))
                    )
                    ON CONFLICT(link_id) DO NOTHING
                    """, (link_id, self.project_id, v_parent, v_child, db._ts(),
                          self.project_id, v_parent, v_child, v_child, v_parent))
                linked_count += max(cur.rowcount, 0)

        return {"status": "success", "linked": linked_count}

    def _determine_hierarchy(self, f1, f2):
        id1, ext1 = f1
        id2, ext2 = f2
        
        rich = {".xer", ".xml", ".mpp", ".dwg", ".dgn", ".rvt", ".ifc", ".xls", ".xlsx"}
        reps = {".pdf", ".png", ".jpg", ".tif"}
        
        # If one is rich and other is rep
        if ext1 in rich and ext2 in reps:
            return id1, id2
        elif ext2 in rich and ext1 in reps:
            return id2, id1
            
        return None, None

    def _get_current_version(self, db, file_id):
        # imported_at alone is not current: a user may restore an older
        # source at the same path. The current document's hash is authoritative.
        rows = db.execute("""
            SELECT DISTINCT fv.file_version_id FROM file_versions fv
            JOIN file_registry fr ON fr.file_id=fv.file_id
            JOIN documents d ON d.project_id=fr.project_id
                AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
            WHERE fr.file_id=? AND fr.project_id=?
            """, (file_id, self.project_id)).fetchall()
        return rows[0][0] if len(rows) == 1 else None
