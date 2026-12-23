"""Bounded model proposal token versus actual native revision workflow."""
from types import SimpleNamespace
import json
import pytest
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.engineering_context import set_engineering_context
from src.application.services.rag_service import RAGService
from src.tests.test_engineering_document_workflow import run_ingest,replace


class Planner:
    def __init__(self,response=None):self.response=response;self.calls=[]
    def chat_json(self,**kwargs):
        self.calls.append(kwargs)
        assert set(kwargs["schema"]["properties"]["route"]["enum"])=={"R1","CLARIFY"}
        return self.response if self.response is not None else {"route":"R1","source":"S1"}


def test_model_route_tokens_mounted_native_revision(tmp_path):
    p=tmp_path/"Spec.txt";p.write_text("Door width 900 mm.",encoding="utf-8")
    db=run_ingest(tmp_path,[p])
    try:
        replace(db,p,"Door width 1000 mm.")
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Fixture")
        query="Tell me how Spec.txt has evolved since its last issue."
        # This wording can be routed deterministically by revision language;
        # use paraphrase with no standard compare/changes keywords for model.
        query="How has Spec.txt evolved over time?"
        planner=Planner()
        ctl=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=planner,rag=RAGService(db)),job_manager=None)
        result=run_mounted_chat_query(ctl,query)
        assert result["engineering_work_run"]["state"]=="PROPOSED",result
        receipt=result["task_interpretation"]
        assert receipt["basis"]=="MODEL_SELECTED_VALIDATED_ENUM_TOKENS" and receipt["model_selection"]=={"route":"R1","source":"S1"}
        assert receipt["original_query"]==query
        assert result["engineering_work_run"]["request_envelope"]["task_interpretation"]==receipt
        assert "1000 mm" in json.dumps(result["engineering_work_run"]["result"])
        assert len(planner.calls)==1
        for bad in ({"route":"R99","source":"S1"},{"route":"R1","source":"S9"},{"route":"R1","source":"S1","command":"approve"},{"route":"CLARIFY","source":"NONE"}):
            planner.response=bad
            answer=run_mounted_chat_query(ctl,query)
            assert answer["compliance_status"]=="CONSEQUENTIAL_CLARIFICATION_REQUIRED" and "engineering_work_run" not in answer
        calls=len(planner.calls)
        assert run_mounted_chat_query(ctl,"How has missing.txt evolved?")["compliance_status"]=="CONSEQUENTIAL_CLARIFICATION_REQUIRED"
        assert len(planner.calls)==calls
    finally:db.close_all_connections()


def test_actual_app_local_model_interpretation(tmp_path):
    """Existing pinned local CPU model, not training or general model qualification."""
    import os
    import hashlib
    from pathlib import Path
    import socket
    from urllib.parse import urlsplit
    from unittest.mock import patch
    from src.infra.config.configuration_manager import get_config
    from src.infra.adapters.llm_service import LLMService
    endpoint=os.environ.get("SERAPEUM_TEST_MODEL_SERVER")
    if not endpoint:pytest.skip("Pinned existing local model runtime is not attached")
    url=urlsplit(endpoint)
    assert url.hostname=="127.0.0.1" and url.scheme=="http" and url.port
    model=Path(os.environ["SERAPEUM_TEST_GGUF"])
    assert hashlib.file_digest(model.open("rb"),"sha256").hexdigest()=="6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"
    config=get_config()
    config.set("runtime.selected_provider","lm_studio")
    config.set("runtime.selected_chat_model","startup-verified-local-smoke")
    config.set("runtime.selected_analysis_model","startup-verified-local-smoke")
    config.set("lm_studio.url",endpoint)
    config.set("lm_studio.enabled",True)
    p=tmp_path/"Spec.txt";p.write_text("Door width 900 mm.",encoding="utf-8")
    db=run_ingest(tmp_path,[p])
    try:
        replace(db,p,"Door width 1000 mm.")
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Fixture")
        llm=LLMService(db=db,model_path=str(model),use_gpu=False)
        ctl=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=llm,rag=RAGService(db)),job_manager=None)
        connect=socket.socket.connect
        def loopback(sock,addr):
            if addr==("127.0.0.1",url.port):return connect(sock,addr)
            raise AssertionError("No external model connection")
        with patch.object(socket.socket,"connect",loopback):
            answer=run_mounted_chat_query(ctl,"How has Spec.txt evolved over time?")
            assert answer["task_interpretation"]["basis"]=="MODEL_SELECTED_VALIDATED_ENUM_TOKENS",answer
            assert answer["engineering_work_run"]["state"]=="PROPOSED" and "1000 mm" in json.dumps(answer["engineering_work_run"]["result"])
            assert answer["engineering_work_run"]["can_govern_truth"] is False
            assert not answer["engineering_work_run"]["tool_results"]
    finally:db.close_all_connections()
