"""Source-only actual managed selected model, never assemble an app installer."""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import re
import socket
import pytest

@pytest.mark.skipif(not os.environ.get("SERAPEUM_SELECTED_RUNTIME_ROOT"),reason="Actual verified selected model payload not staged")
def test_real_selected_managed_cpu_runtime(tmp_path,monkeypatch):
    import psutil
    from src.infra.services import managed_runtime as managed
    from src.infra.config.configuration_manager import get_config
    from src.infra.adapters.llm_service import LLMService
    from src.tests.test_engineering_document_workflow import run_ingest
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.rag_service import RAGService
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    root=Path(os.environ["SERAPEUM_SELECTED_RUNTIME_ROOT"])
    exe,model=managed.verify_payload(root/managed.RUNTIME_DIR)
    assert model.name==managed.SELECTED_MODEL_NAME
    assert managed.model_profile(model.name)["context"]==8192
    holder=managed.ManagedRuntime(root)
    monkeypatch.setattr(managed,"_SESSION",holder)
    before=psutil.virtual_memory().available/1024**3
    print("Selected profile pre-start available GiB",round(before,2),flush=True)
    original=socket.socket.connect
    def local_only(sock,addr):
        assert addr[0]=="127.0.0.1", "Outbound connection forbidden"
        return original(sock,addr)
    try:
        with patch.object(socket.socket,"connect",local_only):
            holder.start(timeout=120)
            if not holder.ready and "Not enough available RAM" in holder.reason:
                assert not holder.process and not holder.token
                assert managed.apply_config({})["runtime"]["selected_provider"]=="local_review_only"
                print("SELECTED_PROFILE_RESOURCE_HOLD_ONLY",holder.reason,flush=True)
                return
            assert holder.is_live(),holder.reason
            assert holder.context_tokens==8192
            cfg=get_config();cfg._dirty=True
            assert cfg.get("runtime.selected_provider")=="lm_studio"
            assert cfg.get("models.n_ctx")==8192
            source=tmp_path/"WaterModelCase.docx"
            source.write_bytes(Path(os.environ["SERAPEUM_PUBLIC_MODEL_DOCX"]).read_bytes())
            digest=hashlib.sha256(source.read_bytes()).hexdigest()
            assert digest=="8bcbc9c9c282cb7467935f8095d4ec1bde5a26e7eb46569dd6f4b7f8edabc121"
            db=run_ingest(tmp_path,[source])
            try:
                llm=LLMService(db=db,use_gpu=False)
                ctl=SimpleNamespace(active_project_id="offline",project_root=str(tmp_path),db=db,
                    orchestrator=AgentOrchestrator(db=db,llm=llm,rag=RAGService(db)),global_db=None,job_manager=None)
                answer=run_mounted_chat_query(ctl,"What wind height was used in the HEAT EXCHANGE Card?")
                assert answer["mode"]=="answered" and answer["supporting_only"],answer
                assert re.search(r"(?<![\d.])10\s*(?:m\b|met(?:er|re)s?\b)",answer["answer"],re.I),answer
                assert any(c.get("file_version_id")==digest and c.get("location")=="Paragraph 31" for c in answer["citations"])
                assert answer["source_lanes"]["ai_generated_synthesis"]
                print("SELECTED_PROFILE_ACTUAL_MANAGED_INFERENCE_PASS",flush=True)
            finally:db.close_all_connections()
    finally:
        holder.stop()
        assert not holder.is_live() and holder.process is None and holder.token is None
        assert holder._private_temp is None
