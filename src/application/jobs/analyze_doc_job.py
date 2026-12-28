import logging
import uuid
from typing import Dict, Any
from src.application.jobs.job_base import Job, RuntimeNotReady
from src.analysis_engine.page_analysis import PageAnalyzer
from src.infra.adapters.llm_service import LLMService
from src.infra.config.configuration_manager import get_config
from src.infra.adapters.cancellation import CancellationError

logger = logging.getLogger(__name__)


def LocalRuntimeSetupService(config):
    """Resolve the optional model runtime only when an analysis job runs.
    Keep the ordinary ingestion handlers importable and preserve the
    existing injectable runtime-service constructor seam."""
    from src.infra.services.runtime_setup_service import LocalRuntimeSetupService as service
    return service(config)

class AnalyzeDocJob(Job):
    """
    Job: ANALYZE_DOC
    Performs heavy page-by-page analysis (VLM + Adaptive Logic) for a document.
    """
    
    TYPE_NAME = "ANALYZE_DOC"
    
    def __init__(self, job_id: str, project_id: str, doc_id: str, fast_mode: bool = False, file_version_id: str = None, source_recovery_only: bool = False):
        super().__init__(job_id, project_id, priority=50) # Higher priority than extraction? No, lower (50).
        self.doc_id = doc_id
        self.fast_mode = fast_mode
        self.file_version_id = file_version_id
        self.source_recovery_only = source_recovery_only

    @property
    def type_name(self) -> str:
        return self.TYPE_NAME

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "doc_id": self.doc_id,
            "fast_mode": self.fast_mode,
            "file_version_id": self.file_version_id,
            "source_recovery_only": self.source_recovery_only
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Job':
        return cls(
            job_id=data["job_id"],
            project_id=data["project_id"],
            doc_id=data["doc_id"],
            fast_mode=data.get("fast_mode", False),
            file_version_id=data.get("file_version_id"),
            source_recovery_only=bool(data.get("source_recovery_only",False))
        )

    def run(self, context) -> Any:
        db = context["db"]
        stop_event = context.get("stop_event")
        interactive_event = context.get("interactive_event")

        def _check_cancel():
            if stop_event is not None and hasattr(stop_event, "is_set") and stop_event.is_set():
                raise CancellationError("Analysis cancelled because the app session is closing.")
        # Never analyze a different revision, including legacy unbound jobs.
        snapshot_id = self.file_version_id
        current = db.execute(
            """SELECT 1 FROM documents d JOIN file_versions fv ON d.abs_path=fv.source_path
               WHERE d.doc_id=? AND fv.file_version_id=? AND d.file_hash=fv.sha256""",
            (self.doc_id, snapshot_id),
        ).fetchone()
        if not current:
            raise CancellationError("Analysis revision is superseded or unbound; no model call made.")
        if not self.source_recovery_only:
            expected = [(r[0]-1, r[1]) for r in db.execute(
                "SELECT page_no,text_content FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",
                (snapshot_id,)).fetchall()]
            actual = [(r["page_index"], r["py_text"]) for r in db.list_pages(self.doc_id)]
            if not expected or expected != actual:
                raise CancellationError("Current page projection does not match the queued revision.")
        global_db = context.get("global_db")

        logger.info(f"Starting AnalyzeDocJob for doc_id={self.doc_id}")
        _check_cancel()

        from src.application.services.source_recovery import automatic_recovery,queue_current_fact_builder
        def _hold_unavailable():
            # Record an explicit source-stage hold before permitting a
            # scoped native fact build. The deferred analysis may recover
            # later under the same current source and rebuild affected facts.
            automatic_recovery(db,snapshot_id,None,cancel=stop_event,continue_native=True)
            queue_current_fact_builder(db,context.get("manager"),snapshot_id)
        
        # Fail fast before page-by-page analysis if the local runtime is not ready.
        try:
            from src.infra.services.managed_runtime import session
            if not (self.source_recovery_only and session() is not None):
                runtime_service = LocalRuntimeSetupService(get_config())
                runtime_service.verify_ready()
        except Exception as e:
            _hold_unavailable()
            raise RuntimeNotReady(f"Local runtime not ready before analysis: {e}") from e

        llm = context.get("llm") or LLMService(db=db, global_db=global_db)
        model_receipt={}
        if hasattr(llm, "verify_runtime_ready"):
            try:
                model_receipt=llm.verify_runtime_ready(task_type="analysis") or {}
            except Exception as e:
                _hold_unavailable()
                raise RuntimeNotReady(f"Local runtime preflight failed: {e}") from e

        # Literal source recovery is a separate approved deterministic
        # stage, not the model-generated semantic analysis below.
        recovery_stage=automatic_recovery(db,snapshot_id,llm,cancel=stop_event,continue_native=True)
        _check_cancel()
        if recovery_stage.get("pending_native_continuation"):
            manager=context.get("manager")
            if not manager:raise RuntimeError("Native source continuation requires the existing mounted job manager.")
            prior=db.execute("""SELECT 1 FROM job_queue WHERE project_id=? AND type_name='ANALYZE_DOC'
                AND status IN ('PENDING','DEFERRED') AND json_extract(payload_json,'$.file_version_id')=? LIMIT 1""",(self.project_id,snapshot_id)).fetchone()
            if not prior:
                manager.submit(AnalyzeDocJob(job_id="recover_continue_"+uuid.uuid4().hex[:8],project_id=self.project_id,
                    doc_id=self.doc_id,fast_mode=self.fast_mode,file_version_id=snapshot_id,source_recovery_only=self.source_recovery_only))
            return {"source_recovery_stage":recovery_stage,"native_source_only":True}
        if self.source_recovery_only:
            queued=queue_current_fact_builder(db,context.get("manager"),snapshot_id)
            return {"source_recovery_stage":recovery_stage,"native_source_only":True,"affected_fact_builder_queued":queued}
        # Separate native fact stage follows completed raw recovery, even if optional semantic analysis later fails
        try:
            manager = context.get("manager")
            _check_cancel()
            if snapshot_id and manager:
                queue_current_fact_builder(db,manager,snapshot_id)
            else:
                logger.warning(
                    "Skipped document fact build for doc_id=%s; snapshot_id=%s manager=%s",
                    self.doc_id, snapshot_id, bool(manager)
                )
        except Exception as e:
            logger.error(f"Document fact build trigger failed for doc_id={self.doc_id}: {e}")
        
        analyzer = PageAnalyzer(db, llm)
        analyzer.bind_source(self.project_id,self.doc_id,snapshot_id,model_receipt)
        analyzer.analyze_document_pages(
            self.doc_id,
            fast_mode=self.fast_mode,
            cancellation_token=stop_event,
            interactive_event=interactive_event,
        )
        _check_cancel()

        # After analysis, trigger vision indexing into vector store
        try:
            _check_cancel()
            from src.application.services.vision_vector_service import VisionVectorService
            vvs = VisionVectorService(db)
            vvs.index_vision_for_document(self.doc_id)
            logger.info(f"Triggered vision indexing for doc_id={self.doc_id}")
        except Exception as e:
            logger.error(f"Vision indexing failed for doc_id={self.doc_id}: {e}")
            
        return {"doc_id": self.doc_id, "status": "COMPLETED","source_recovery_stage":recovery_stage}
