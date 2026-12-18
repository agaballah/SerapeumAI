"""Real small GGUF inference through production mounted chat, offline CPU smoke.

Not model selection or engineering qualification; proves the actual runtime
consumes current source and refuses when no evidence exists.
"""
import os
import hashlib
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from src.infra.config.configuration_manager import get_config
from src.infra.adapters.llm_service import LLMService
from src.tests.test_real_legacy_office import run_ingest
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService
from src.application.services.mounted_chat_runtime import run_mounted_chat_query


@pytest.mark.skipif(not os.environ.get("SERAPEUM_TEST_GGUF"),reason="Actual offline model test requires pinned local GGUF")
def test_real_small_model_reads_current_project_and_refuses_without_source(tmp_path):
    model=Path(os.environ["SERAPEUM_TEST_GGUF"])
    assert model.is_file()
    assert hashlib.file_digest(model.open("rb"),"sha256").hexdigest()=="6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
    config=get_config()
    config.set("runtime.selected_provider","legacy_llama_cpp")
    config.set("runtime.selected_chat_model",str(model))
    source=tmp_path/"project_designation.txt"
    source.write_text("The commissioning gate designation is ORBIT-N4. This is an exact project requirement.",encoding="utf-8")
    db=run_ingest(tmp_path,[source])
    class ObservedLLM(LLMService):
        def __init__(self,**kwargs):
            self.responses=[]
            super().__init__(**kwargs)
        def chat(self,**kwargs):
            response=super().chat(**kwargs)
            self.responses.append(response)
            return response
    try:
        llm=ObservedLLM(db=db,model_path=str(model),use_gpu=False)
        orch=AgentOrchestrator(db=db,llm=llm,rag=RAGService(db))
        controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=orch,job_manager=None)
        with patch("socket.socket.connect",side_effect=AssertionError("Network forbidden during inference")):
            start=time.monotonic()
            result=run_mounted_chat_query(controller,"commissioning gate designation")
            elapsed=time.monotonic()-start
            assert result["mode"]=="answered" and result["supporting_only"]
            assert result["source_lanes"]["ai_generated_synthesis"] and len(llm.responses)==1,llm.responses
            response=llm.responses[0]["choices"][0]["message"]["content"]
            assert "ORBIT-N4" in response,response
            assert result["citations"][0]["file_version_id"]==hashlib.sha256(source.read_bytes()).hexdigest()
            absent=run_mounted_chat_query(controller,"ZXQUNKNOWNCLAUSE123")
            assert absent["mode"]=="refused" and len(llm.responses)==1
            print("Actual offline Qwen GGUF synthesis:",response,"elapsed_seconds",round(elapsed,2))
    finally:
        db.close_all_connections()
