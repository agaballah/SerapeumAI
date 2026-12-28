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

    def __init__(self, job_id: str, project_id: str, builder_type: str, snapshot_id: str, priority: Optional[int] = None, statement_only: bool=False, source_run_id: Optional[str]=None):
        super().__init__(job_id, project_id, priority=priority if priority is not None else 20)
        self.builder_type = builder_type
        self.snapshot_id = snapshot_id
        self.statement_only=bool(statement_only)
        self.source_run_id=source_run_id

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
            "statement_only":self.statement_only,
            "source_run_id":self.source_run_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Job':
        return cls(
            job_id=data["job_id"],
            project_id=data["project_id"],
            builder_type=data["builder_type"],
            snapshot_id=data["snapshot_id"],
            priority=data.get("priority"),
            statement_only=data.get("statement_only",False),
            source_run_id=data.get("source_run_id"),
        )

    def _build_source_assertions(self, db):
        row=db.execute("SELECT file_ext FROM file_versions WHERE file_version_id=?",(self.snapshot_id,)).fetchone()
        if self.statement_only:
            latest=db.execute("SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(self.snapshot_id,)).fetchone()
            prior=None
            for rec in db.execute("""SELECT result_json FROM job_queue WHERE project_id=? AND type_name='BUILD_FACTS'
                    AND status='COMPLETED' AND json_extract(payload_json,'$.snapshot_id')=? ORDER BY rowid DESC""",
                    (self.project_id,self.snapshot_id)):
                v=json.loads(rec[0] or "{}")
                if (latest and v.get("source_assertion_v1") and v.get("source_written_quantity_v1")
                    and ((v.get("source_written_quantity_coverage") or {}).get("source_run_id")==latest[0]
                         or row and row[0].lower()==".docx" and (v.get("source_written_quantity_coverage") or {}).get("status")=="OUTSIDE_NATIVE_PDF_SCOPE"
                         and db.execute("SELECT count(*) FROM extraction_runs WHERE file_version_id=?",(self.snapshot_id,)).fetchone()[0]==1)):
                    prior={k:v[k] for k in ("source_assertion_v1","source_assertion_count","source_assertion_conflicts","source_written_quantity_v1","source_written_quantity_coverage")};break
            if not prior:raise ValueError("Exact prior native assertion result unavailable for statement-only backfill.")
            base={**prior,"statement_only_backfill":True}
        else:
            from src.application.services.fact_source_review import build_numeric_source_assertions,current_numeric_assertion_group
            from src.domain.intelligence.conflict_detector import detect_and_store_conflicts
            facts=build_numeric_source_assertions(db,self.project_id,self.snapshot_id)
            FactRepository(db).save_facts(facts);conflicts=[]
            for label,unit in sorted({(f.subject_id,f.unit) for f in facts}):
                group=current_numeric_assertion_group(db,self.project_id,label,unit)
                conflicts.extend(detect_and_store_conflicts(db,self.project_id,group))
            from src.application.services.source_quantity_observations import build as build_written
            written,coverage=(build_written(db,self.project_id,self.snapshot_id) if row and row[0].lower()==".pdf" else ([],{"status":"OUTSIDE_NATIVE_PDF_SCOPE"}))
            FactRepository(db).save_facts(written)
            base={"source_assertion_v1":True,"source_assertion_count":len(facts),"source_assertion_conflicts":len(conflicts),
                  "source_written_quantity_v1":True,"source_written_quantity_coverage":coverage}
        from src.application.services.document_statement_observations import build as build_statements
        from pathlib import Path
        ext=row[0].lower() if row else ""
        statements,statement_coverage=(build_statements(db,self.project_id,self.snapshot_id) if ext==".pdf" or ext==".docx" and Path(getattr(db,"root_dir","")).name==".serapeum" else ([],{"status":"LITERAL_SOURCE_ONLY_NO_NATIVE_DOCUMENT_STATEMENT_QUALIFICATION" if ext in (".txt",".md",".log") else "OUTSIDE_NATIVE_PDF_SCOPE"}))
        FactRepository(db).save_facts(statements)
        if statement_coverage.get("status") in ("EXACT_NATIVE_SOURCE_GROUP_OBSERVATIONS_REVIEW_ONLY","EXACT_NATIVE_WORD_GROUP_OBSERVATIONS_REVIEW_ONLY"):
            from src.application.services.document_statement_observations import METHOD,WORD_METHOD
            if ext==".docx":METHOD=WORD_METHOD
            db.execute("""UPDATE facts SET status='SUPERSEDED',updated_at=?
                WHERE project_id=? AND method_id=? AND status='CANDIDATE' AND EXISTS(
                  SELECT 1 FROM fact_inputs i JOIN file_versions old ON old.file_version_id=i.file_version_id
                  JOIN file_versions cur ON cur.file_id=old.file_id
                  WHERE i.fact_id=facts.fact_id AND cur.file_version_id=? AND old.file_version_id<>cur.file_version_id)""",
                  (db._ts(),self.project_id,METHOD,self.snapshot_id));db.commit()
        if ext==".pdf":
            # Only automatic recovered-source candidates whose exact current
            # recovery disposition is no longer active are superseded. Prior
            # independent/human decisions and primary-source records untouched.
            from src.application.services.source_recovery import fact_stage
            stage=fact_stage(db,self.snapshot_id)
            active=set(stage.get("receipt_ids") or [])
            emitted={f.fact_id for f in statements}|{f.fact_id for f in locals().get("written",[])}
            if stage.get("status")=="SOURCE_RECOVERY_DISPOSITION_RECORDED":
                for fid,rid,method in db.execute("""SELECT f.fact_id,json_extract(i.location_json,'$.native_recovery.disposition_receipt_id'),f.method_id
                  FROM facts f JOIN fact_inputs i ON i.fact_id=f.fact_id WHERE f.project_id=? AND i.file_version_id=?
                  AND f.status='CANDIDATE' AND f.method_id IN ('native_layout_statement_observation.v1','source_written_quantity_occurrence.v1')
                  AND json_valid(i.location_json) AND json_extract(i.location_json,'$.native_recovery.disposition_receipt_id') IS NOT NULL""",(self.project_id,self.snapshot_id)):
                    if rid not in active or (fid not in emitted and (not self.statement_only or method=='native_layout_statement_observation.v1')):db.execute("UPDATE facts SET status='SUPERSEDED',updated_at=? WHERE fact_id=? AND status='CANDIDATE'",(db._ts(),fid))
                db.commit()
        return {**base,"document_statement_observations_v1":True,"document_statement_coverage":statement_coverage}

    def run(self, context) -> Any:
        db = context["db"]
        recovery_stage={"status":"NOT_ASSESSED"}
        from pathlib import Path
        mounted_scope=Path(getattr(db,"root_dir","")).name==".serapeum"
        if mounted_scope and db.project_id!=self.project_id:raise ValueError("Fact project scope mismatch.")
        binding=None
        if self.builder_type in ("source_assertion","document","bim","schedule","register") and mounted_scope:
            live=db.execute("SELECT run_id,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(self.snapshot_id,)).fetchone()
            if not live or live[1] not in ("SUCCESS","PARTIAL") or self.source_run_id is not None and self.source_run_id!=live[0]:raise ValueError("Current fact source extraction run required.")
            binding={"file_version_id":self.snapshot_id,"extraction_run_id":live[0],"builder_type":self.builder_type}
        def bind(result):
            if binding:
                live=db.execute("SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(self.snapshot_id,)).fetchone()
                if not live or live[0]!=binding["extraction_run_id"]:raise ValueError("Fact source extraction changed during the build.")
                result["fact_stage_binding"]=binding
            return result
        if binding:
            from src.application.services.source_recovery import fact_stage
            row=db.execute("SELECT file_ext,source_path FROM file_versions WHERE file_version_id=?",(self.snapshot_id,)).fetchone()
            source_statement_backfill=bool(row and row[0].lower() in (".pdf",".docx") and self.builder_type in ("source_assertion","document"))
            if source_statement_backfill and not db.execute("""SELECT 1 FROM documents d JOIN file_versions v
                    ON d.abs_path=v.source_path AND d.file_hash=v.sha256 WHERE d.project_id=? AND v.file_version_id=?""",
                    (self.project_id,self.snapshot_id)).fetchone():
                return {"count":0,"source_recovery_stage":{"status":"HISTORICAL_SOURCE_FACT_BUILD_HELD"},
                        "document_statement_coverage":{"status":"HISTORICAL_SOURCE_FACT_BUILD_HELD"}}
            legacy_workbook_recovery=bool(row and row[0].lower() in (".xlsx",".xlsm") and self.builder_type=="register" and not json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(self.snapshot_id,)).fetchone()[0] or "{}").get("workbook_native_definitions"))
            refresh=False
            try:recovery_stage=fact_stage(db,self.snapshot_id)
            except ValueError as exc:
                if not (source_statement_backfill or legacy_workbook_recovery) or str(exc) not in ("Current source evidence differs from the recorded recovery assessment.","Current native source capability inventory differs from recorded assessment."):raise
                refresh=True
            if (source_statement_backfill or legacy_workbook_recovery) and (refresh or recovery_stage.get("status")=="LEGACY_NO_RECOVERY_ASSESSMENT"):
                from src.application.services.source_recovery import record_intake_assessment
                manager=context.get("manager")
                decision=record_intake_assessment(db,self.snapshot_id,bool(getattr(manager,"can_schedule_source_recovery",getattr(manager,"is_model_ready",lambda:False))()))
                if decision["status"]=="PENDING_APPROVED_RECOVERY":
                    # A newly current source assessment may discover an
                    # eligible unresolved repair. Existing recovery job, not
                    # a premature source-assertion or model statement.
                    if manager is not None:
                        from src.application.jobs.analyze_doc_job import AnalyzeDocJob
                        doc=db.execute("SELECT doc_id FROM documents WHERE project_id=? AND abs_path=?",(self.project_id,row[1])).fetchone()
                        exists=db.execute("""SELECT 1 FROM job_queue WHERE project_id=? AND type_name='ANALYZE_DOC'
                          AND status IN ('PENDING','RUNNING','DEFERRED') AND json_extract(payload_json,'$.file_version_id')=?""",(self.project_id,self.snapshot_id)).fetchone()
                        if exists and getattr(manager,"managed_recovery_mode",lambda:False)():
                            manager.queue.qualify_pending_source_recovery(self.project_id,self.snapshot_id)
                        if doc and not exists:manager.submit(AnalyzeDocJob("recover_refresh_"+uuid.uuid4().hex,self.project_id,doc[0],file_version_id=self.snapshot_id,source_recovery_only=legacy_workbook_recovery or getattr(manager,"managed_recovery_mode",lambda:False)()))
                    return {"source_recovery_stage":decision,"document_statement_coverage":{"status":"PENDING_APPROVED_RECOVERY","source_run_id":None}}
                if legacy_workbook_recovery:
                    from src.application.services.source_recovery import automatic_recovery
                    automatic_recovery(db,self.snapshot_id,None,continue_native=True)
                recovery_stage=fact_stage(db,self.snapshot_id)
            native_mspdi=bool(self.builder_type=="schedule" and row and row[0].lower()==".xml")
            if native_mspdi and recovery_stage.get("status")=="LEGACY_NO_RECOVERY_ASSESSMENT":
                from src.application.services.source_recovery import record_intake_assessment
                record_intake_assessment(db,self.snapshot_id,False)
                recovery_stage=fact_stage(db,self.snapshot_id)
            if native_mspdi and recovery_stage.get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED":
                raise ValueError("MSPDI source disposition must precede source candidates.")
            if recovery_stage.get("status")=="LEGACY_NO_RECOVERY_ASSESSMENT":
                from src.application.services.source_recovery import record_intake_assessment
                record_intake_assessment(db,self.snapshot_id,False)
                recovery_stage=fact_stage(db,self.snapshot_id)
            if recovery_stage.get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED":
                raise ValueError("Source disposition must precede candidate facts.")
        if self.builder_type == "source_assertion":
            return bind({**self._build_source_assertions(db),"source_recovery_stage":recovery_stage})

        # 1. Resolve Builder
        builder_cls = self.BUILDERS.get(self.builder_type)
        if not builder_cls:
            raise ValueError(f"Unknown builder type: {self.builder_type}")
            
        builder = builder_cls(db)
        repo = FactRepository(db)
        
        logger.info(f"[BUILD_FACTS] Building facts using {self.builder_type} for snapshot {self.snapshot_id}")
        
        # No recovered OCR candidate is admitted to existing native-only
        # fact builder. Its immutable receipt is separately reviewable.
        # 2. Build Facts
        facts = builder.build(self.project_id, self.snapshot_id)
        
        # 3. Persist Facts
        repo.save_facts(facts)
        if self.builder_type=="register":
            # Old authored register candidates remain in immutable lineage,
            # but cannot be active candidates after the same file's revision.
            from src.engine.builders.register_builder import VERSION
            db.execute("""UPDATE facts SET status='SUPERSEDED',updated_at=?
              WHERE project_id=? AND method_id=? AND status='CANDIDATE' AND EXISTS(
                SELECT 1 FROM fact_inputs i JOIN file_versions old ON old.file_version_id=i.file_version_id
                JOIN file_versions cur ON cur.file_id=old.file_id
                WHERE i.fact_id=facts.fact_id AND cur.file_version_id=? AND old.file_version_id<>cur.file_version_id)""",
              (db._ts(),self.project_id,VERSION,self.snapshot_id));db.commit()
        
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
        
        result = {"count": len(facts),"source_recovery_stage":recovery_stage}
        if self.builder_type=="register":
            result.update({"register_builder_v2":True,"register_source_review":builder.last_report})
        if self.builder_type=="schedule" and getattr(builder,"last_mspdi_report",None):
            from src.engine.builders.mspdi_source_facts import METHOD
            db.execute("""UPDATE facts SET status='SUPERSEDED',updated_at=?
             WHERE project_id=? AND method_id=? AND status='CANDIDATE' AND EXISTS(
                SELECT 1 FROM fact_inputs i JOIN file_versions old ON old.file_version_id=i.file_version_id
                JOIN file_versions cur ON cur.file_id=old.file_id
                WHERE i.fact_id=facts.fact_id AND cur.file_version_id=? AND
                 (old.file_version_id<>cur.file_version_id OR (old.file_version_id=cur.file_version_id AND json_extract(i.location_json,'$.extraction_run_id')<>?)))""",
                (db._ts(),self.project_id,METHOD,self.snapshot_id,builder.last_mspdi_report["extraction_run_id"]));db.commit()
            result.update(native_mspdi_fact_stage_v1=True,native_mspdi_source_review=builder.last_mspdi_report)
        if self.builder_type == "document" and mounted_scope:
            result.update(self._build_source_assertions(db))
        return bind(result)
