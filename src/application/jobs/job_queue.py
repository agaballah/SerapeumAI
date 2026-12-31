import sqlite3
import json
import logging
from typing import Optional, List, Type
from datetime import datetime
import uuid

from src.application.jobs.job_base import Job, JobStatus

logger = logging.getLogger(__name__)

class SQLiteJobQueue:
    """
    Persistent Job Queue backed by the Project SQLite DB.
    Handles enqueue, dequeue, and status updates.
    """

    def __init__(self, db_manager):
        self.db_manager = db_manager
        self._ensure_table()
        # Registry of known job types for deserialization
        self._job_registry: dict[str, Type[Job]] = {}

    def register_job_type(self, job_cls: Type[Job]):
        # Use the class constant TYPE_NAME, as type_name is an instance property
        if hasattr(job_cls, "TYPE_NAME"):
            self._job_registry[job_cls.TYPE_NAME] = job_cls
        else:
             # Fallback or error? For now assume V02 convention
             pass

    def _ensure_table(self):
        # We might move this to a migration later, but safe to ensure existence here for now
        sql = """
        CREATE TABLE IF NOT EXISTS job_queue (
            job_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            type_name TEXT NOT NULL,
            priority INTEGER DEFAULT 10,
            status TEXT DEFAULT 'PENDING',
            payload_json TEXT,
            result_json TEXT,
            error_text TEXT,
            created_at TIMESTAMP,
            updated_at TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_status_priority ON job_queue(status, priority DESC);
        """
        self.db_manager.execute_script(sql)

    def enqueue(self, job: Job, *, model_ready: bool = True):
        payload = json.dumps(job.to_dict())
        sql = """
        INSERT INTO job_queue (job_id, project_id, type_name, priority, status, payload_json, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """
        now = datetime.utcnow()
        deferred = not model_ready and job.type_name in ("ANALYZE_DOC", "VISION_INDEX")
        self.db_manager.execute(
            sql,
            (job.job_id, job.project_id, job.type_name, job.priority,
             JobStatus.DEFERRED if deferred else JobStatus.PENDING, payload, now, now)
        )
        if deferred:
            self.db_manager.execute("UPDATE job_queue SET error_text=? WHERE job_id=?",
                                    ("Awaiting verified local model runtime", job.job_id))
        self.db_manager.commit()

    def pick_next(self, project_id: str, *, model_ready: bool = True, managed_recovery: bool = False, managed_recovery_ready: bool = False) -> Optional[Job]:
        """
        Atomic pick of the next highest priority PENDING job.
        """
        if not model_ready:
            self.db_manager.execute(
                """UPDATE job_queue SET status='DEFERRED', error_text=?,
                   updated_at=? WHERE project_id=? AND status='PENDING'
                   AND type_name IN ('ANALYZE_DOC','VISION_INDEX')""",
                ("Awaiting verified local model runtime", datetime.utcnow(), project_id),
            )
            self.db_manager.commit()
        sql_find = """
        SELECT job_id, type_name, payload_json FROM job_queue
        WHERE project_id = ? AND (status = 'PENDING' OR
            (status = 'DEFERRED' AND ? AND type_name IN ('ANALYZE_DOC','VISION_INDEX')) OR
            (status = 'DEFERRED' AND ? AND type_name='ANALYZE_DOC'
             AND (? OR error_text='Awaiting verified local model runtime')
             AND CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.source_recovery_only') ELSE 0 END=1))
          AND (? OR type_name NOT IN ('ANALYZE_DOC','VISION_INDEX') OR
            (? AND type_name='ANALYZE_DOC' AND CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.source_recovery_only') ELSE 0 END=1))
        ORDER BY CASE WHEN ? AND type_name NOT IN ('ANALYZE_DOC','VISION_INDEX') THEN 0 ELSE 1 END,
                 priority DESC, created_at ASC LIMIT 1
        """
        row = self.db_manager.execute(sql_find, (project_id, model_ready, managed_recovery, managed_recovery_ready,
                    model_ready, managed_recovery, managed_recovery)).fetchone()

        if not row:
            return None
            
        job_id, type_name, payload_str = row
        
        # 2. Mark RUNNING
        sql_update = """
        UPDATE job_queue 
        SET status = 'RUNNING', error_text=NULL, updated_at = ?
        WHERE job_id = ? AND status IN ('PENDING','DEFERRED')
        """
        now = datetime.utcnow()
        cursor = self.db_manager.execute(sql_update, (now, job_id))
        self.db_manager.commit()
        
        if cursor.rowcount == 0:
            # Race condition lost
            return None
            
        # 3. Deserialize
        if type_name not in self._job_registry:
            logger.error(f"Unknown job type {type_name} for job {job_id}")
            # Mark failed to avoid infinite loop
            self.mark_failed(job_id, Exception(f"Unknown job type: {type_name}"))
            return None
            
        job_cls = self._job_registry[type_name]
        try:
            data = json.loads(payload_str)
            job = job_cls.from_dict(data)
            # Ensure runtime state matches DB
            job.job_id = job_id
            job.status = JobStatus.RUNNING
            return job
        except Exception as e:
            logger.error(f"Failed to deserialize job {job_id}: {e}")
            self.mark_failed(job_id, e)
            return None

    def qualify_pending_source_recovery(self, project_id: str, version: str) -> bool:
        """Re-purpose one existing *unstarted* current source recovery job.

        Caller has verified pending eligible source disposition. Never modify
        completed/historical/running jobs, nor automatically promote semantic
        analysis. The existing persistent job identity is retained.
        """
        row=self.db_manager.execute("""SELECT job_id,status,payload_json FROM job_queue
           WHERE project_id=? AND type_name='ANALYZE_DOC' AND status IN ('PENDING','DEFERRED','RUNNING')
           AND CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.file_version_id') ELSE NULL END=?
           ORDER BY CASE WHEN status='RUNNING' THEN 0 ELSE 1 END,created_at LIMIT 1""",(project_id,version)).fetchone()
        if not row:return False
        jid,status,payload=row
        if status=='RUNNING':return True
        data=json.loads(payload)
        if not data.get("source_recovery_only"):
            data["source_recovery_only"]=True
            self.db_manager.execute("""UPDATE job_queue SET payload_json=?,error_text=?,updated_at=?
                WHERE job_id=? AND status IN ('PENDING','DEFERRED')""",(json.dumps(data),"Awaiting verified local model runtime",datetime.utcnow(),jid))
            self.db_manager.commit()
        return True

    def mark_completed(self, job_id: str, result: dict):
        sql = """
        UPDATE job_queue 
        SET status = 'COMPLETED', result_json = ?, updated_at = ? 
        WHERE job_id = ?
        """
        self.db_manager.execute(sql, (json.dumps(result), datetime.utcnow(), job_id))
        self.db_manager.commit()

    def mark_failed(self, job_id: str, error: Exception):
        sql = """
        UPDATE job_queue 
        SET status = 'FAILED', error_text = ?, updated_at = ? 
        WHERE job_id = ?
        """
        self.db_manager.execute(sql, (str(error), datetime.utcnow(), job_id))
        self.db_manager.commit()

    def mark_deferred(self, job_id: str, reason: str):
        self.db_manager.execute(
            "UPDATE job_queue SET status='DEFERRED', error_text=?, updated_at=? WHERE job_id=? AND status='RUNNING'",
            (reason, datetime.utcnow(), job_id),
        )
        self.db_manager.commit()

    def mark_pending(self, job_id: str):
        sql = """
        UPDATE job_queue
        SET status = 'PENDING', updated_at = ?
        WHERE job_id = ? AND status = 'RUNNING'
        """
        self.db_manager.execute(sql, (datetime.utcnow(), job_id))
        self.db_manager.commit()

    def mark_cancelled(self, job_id: str, reason: str = "Cancelled"):
        sql = """
        UPDATE job_queue
        SET status = 'CANCELLED', error_text = ?, updated_at = ?
        WHERE job_id = ? AND status IN ('PENDING', 'RUNNING')
        """
        self.db_manager.execute(sql, (reason, datetime.utcnow(), job_id))
        self.db_manager.commit()

    def hold_interrupted_for_project(self, project_id: str):
        """A previous process died mid-job; never blindly replay a partial write."""
        cursor=self.db_manager.execute(
            "UPDATE job_queue SET status='CANCELLED', error_text=?, updated_at=? WHERE project_id=? AND status='RUNNING'",
            ("Interrupted during previous session; review and retry explicitly", datetime.utcnow(), project_id))
        count=cursor.rowcount
        # Before the single project worker starts, give interrupted extraction
        # runs an honest terminal state as well as their queue jobs. Keep
        # earlier diagnostics and all archived source/evidence rows intact.
        columns={r[1] for r in self.db_manager.execute("PRAGMA table_info(extraction_runs)")}
        if {"run_id","file_version_id","status","ended_at","diagnostics_json"}<=columns:
            unfinished=self.db_manager.execute("""SELECT er.run_id,er.status,er.diagnostics_json
                FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id
                JOIN file_registry fr ON fr.file_id=fv.file_id
                WHERE fr.project_id=? AND (er.status='RUNNING' OR er.status LIKE 'RUNNING:%')""",(project_id,)).fetchall()
            for run,stage,raw in unfinished:
                try: prior=json.loads(raw or "{}")
                except (ValueError,TypeError):prior={"prior_diagnostics_raw":raw}
                if not isinstance(prior,dict):prior={"prior_diagnostics":prior}
                prior.update(interrupted=True,interrupted_stage=stage,
                             hold_reason="Interrupted during previous session; review and retry explicitly")
                self.db_manager.execute("UPDATE extraction_runs SET status='CANCELLED',ended_at=?,diagnostics_json=? WHERE run_id=? AND (status='RUNNING' OR status LIKE 'RUNNING:%')",(self.db_manager._ts(),json.dumps(prior,ensure_ascii=False,default=str),run))
        self.db_manager.commit()
        return count

    def cancel_incomplete_for_project(self, project_id: str, reason: str = "Cancelled by operator"):
        sql = """
        UPDATE job_queue
        SET status = 'CANCELLED', error_text = ?, updated_at = ?
        WHERE project_id = ? AND status IN ('PENDING', 'RUNNING')
        """
        self.db_manager.execute(sql, (reason, datetime.utcnow(), project_id))
        self.db_manager.commit()
