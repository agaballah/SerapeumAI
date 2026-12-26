import logging
import uuid
import json
from typing import Dict, Any, Type, Optional

from src.application.jobs.job_base import Job
from src.domain.facts.repository import FactRepository
from src.engine.builders.schedule_builder import ScheduleBuilder
from src.engine.builders.bim_builder import BIMBuilder
from src.engine.builders.register_builder import RegisterBuilder
from src.engine.builders.completion_builder import SystemCompletionBuilder
from src.engine.builders.document_builder import DocumentBuilder

logger = logging.getLogger(__name__)

class BuildFactsJob(Job):
    """
    Job: BUILD_FACTS
    Domain Agnostic Builder Orchestrator.
    Input: builder_type (e.g. 'schedule'), snapshot_id (file_version_id)
    """
    
    TYPE_NAME = "BUILD_FACTS"
    
    # Registry of builders
    # In a real system, use dependency injection or plugin scanner
    BUILDERS = {
        "schedule": ScheduleBuilder,
        "bim": BIMBuilder,
        "register": RegisterBuilder,
        "completion": SystemCompletionBuilder,
        "document": DocumentBuilder
    }

    def __init__(self, job_id: str, project_id: str, builder_type: str, snapshot_id: str, priority: Optional[int] = None):
        super().__init__(job_id, project_id, priority=priority if priority is not None else 20)
        self.builder_type = builder_type
        self.snapshot_id = snapshot_id

    @property
    def type_name(self) -> str:
        return self.TYPE_NAME

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "builder_type": self.builder_type,
            "snapshot_id": self.snapshot_id,
            "priority": self.priority,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Job':
        return cls(
            job_id=data["job_id"],
            project_id=data["project_id"],
            builder_type=data["builder_type"],
            snapshot_id=data["snapshot_id"],
            priority=data.get("priority"),
        )

    def _build_source_assertions(self, db):
        from src.application.services.fact_source_review import (
            build_numeric_source_assertions, current_numeric_assertion_group,
        )
        from src.domain.intelligence.conflict_detector import detect_and_store_conflicts
        facts = build_numeric_source_assertions(db, self.project_id, self.snapshot_id)
        FactRepository(db).save_facts(facts)
        conflicts = []
        for label,unit in sorted({(f.subject_id,f.unit) for f in facts}):
            group = current_numeric_assertion_group(db,self.project_id,label,unit)
            conflicts.extend(detect_and_store_conflicts(db,self.project_id,group))
        from src.application.services.source_quantity_observations import build as build_written
        row=db.execute("SELECT file_ext FROM file_versions WHERE file_version_id=?",(self.snapshot_id,)).fetchone()
        written,coverage=(build_written(db,self.project_id,self.snapshot_id) if row and row[0].lower()==".pdf" else ([],{"status":"OUTSIDE_NATIVE_PDF_SCOPE"}))
        FactRepository(db).save_facts(written)
        return {"source_assertion_v1":True,"source_assertion_count":len(facts),
                "source_assertion_conflicts":len(conflicts),"source_written_quantity_v1":True,"source_written_quantity_coverage":coverage}

    def run(self, context) -> Any:
        db = context["db"]
        if self.builder_type == "source_assertion":
            return self._build_source_assertions(db)

        # 1. Resolve Builder
        builder_cls = self.BUILDERS.get(self.builder_type)
        if not builder_cls:
            raise ValueError(f"Unknown builder type: {self.builder_type}")
            
        builder = builder_cls(db)
        repo = FactRepository(db)
        
        logger.info(f"[BUILD_FACTS] Building facts using {self.builder_type} for snapshot {self.snapshot_id}")
        
        # 2. Build Facts
        facts = builder.build(self.project_id, self.snapshot_id)
        
        # 3. Persist Facts
        repo.save_facts(facts)
        
        # 4. Post-build conflict detection (failure-isolated)
        try:
            from src.domain.intelligence.conflict_detector import detect_and_store_conflicts
            # Convert Fact objects to dicts for conflict detector
            fact_dicts = []
            for f in facts:
                fact_dicts.append({
                    "fact_id": f.fact_id,
                    "project_id": f.project_id,
                    "fact_type": f.fact_type,
                    "subject_id": f.subject_id,
                    "subject_kind": f.subject_kind,
                    "unit": f.unit,
                    "value": f.value,
                    "status": f.status.value,
                    "confidence": f.confidence,
                    "method_id": f.method_id,
                    "inputs": [{"file_version_id": fi.file_version_id, "location": fi.location} for fi in f.inputs],
                })
            conflicts = detect_and_store_conflicts(db, self.project_id, fact_dicts)
            if conflicts:
                logger.info(f"[BUILD_FACTS] Detected {len(conflicts)} conflict(s) for snapshot {self.snapshot_id}")
        except Exception as e:
            logger.warning(f"[BUILD_FACTS] Conflict detection skipped (non-fatal): {e}")
        
        result = {"count": len(facts)}
        if self.builder_type == "document":
            result.update(self._build_source_assertions(db))
        return result
