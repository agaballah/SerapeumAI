"""Real model interpretation over independently pinned public Primavera files.

This tests model-selected native revision comparison; application owns all
GUID checks, exact field comparison, unknown float and review authority.
No synthetic model output, no invented schedule data.
"""
import hashlib
import os
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
import pytest
from src.tests.test_public_xer_schedule_options import PINNED,raw_fields
from src.tests.test_engineering_document_workflow import run_ingest
from src.tests.test_engineering_schedule_workflow import revise
from src.application.services.engineering_context import set_engineering_context
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.rag_service import RAGService
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.infra.config.configuration_manager import get_config
from src.infra.adapters.llm_service import LLMService

@pytest.mark.skipif(not os.environ.get("SERAPEUM_TEST_MODEL_SERVER"),reason="Actual pinned model server required")
def test_actual_coordinator_native_programme_revisions(tmp_path):
    from src.tests.local_model_test_identity import assert_pinned_test_model
    model=Path(os.environ["SERAPEUM_TEST_GGUF"])
    assert_pinned_test_model(model)
    endpoint=os.environ["SERAPEUM_TEST_MODEL_SERVER"]
    url=urlsplit(endpoint)
    assert url.scheme=="http" and url.hostname=="127.0.0.1" and url.port
    config=get_config()
    config.set("runtime.selected_provider","lm_studio")
    config.set("runtime.selected_chat_model","startup-verified-local-smoke")
    config.set("runtime.selected_analysis_model","startup-verified-local-smoke")
    config.set("lm_studio.url",endpoint)
    config.set("lm_studio.enabled",True)
    versions=[Path(os.environ[k]).read_bytes() for k in ("SERAPEUM_P6_PUBLIC_BEFORE","SERAPEUM_P6_PUBLIC_AFTER")]
    assert tuple(hashlib.sha1(b"blob "+str(len(v)).encode()+bytes([0])+v).hexdigest() for v in versions)==PINNED
    digests=[hashlib.sha256(v).hexdigest() for v in versions]
    basis="sched_calendar_on_relationship_lag"
    options=[raw_fields(v,"SCHEDOPTIONS")[0][basis] for v in versions]
    assert options==["rcal_Predecessor","rcal_Successor"]
    path=tmp_path/"Programme.xer"
    path.write_bytes(versions[0])
    db=run_ingest(tmp_path,[path])
    connect=socket.socket.connect
    def local_only(sock,address):
        assert address==("127.0.0.1",url.port)
        return connect(sock,address)
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate",reason="Public P6 source review")
        llm=LLMService(db=db,model_path=str(model),use_gpu=False)
        ctl=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=llm,rag=RAGService(db)),job_manager=None)
        write_text=Path.write_text
        def exact_write(self,text,*args,**kw):
            if self==path:return self.write_bytes(text.encode("latin-1"))
            return write_text(self,text,*args,**kw)
        def ingest_exact(data):
            with patch.object(Path,"write_text",exact_write):revise(db,path,data.decode("latin-1"))
            assert path.read_bytes()==data
        with patch.object(socket.socket,"connect",local_only):
            ingest_exact(versions[1])
            query="How has Programme.xer evolved over time?"
            answer=run_mounted_chat_query(ctl,query)
            assert answer["task_interpretation"]["basis"]=="MODEL_SELECTED_VALIDATED_ENUM_TOKENS",answer
            receipt=answer["engineering_work_run"]
            assert receipt["state"]=="PROPOSED" and not receipt["can_govern_truth"] and not receipt["tool_results"],receipt
            assert [i["source_sha256"] for i in receipt["inputs"]]==digests
            issues=receipt["result"]["issues"]
            assert [i for i in issues if i["kind"]=="RELATION_LAG_CALENDAR_BASIS_CHANGED"]==[
                {"kind":"RELATION_LAG_CALENDAR_BASIS_CHANGED","location":"SCHEDOPTIONS "+basis,
                 "before":options[0],"after":options[1],"classification":"OBSERVED_NATIVE_CHANGE"}]
            assert any(x["kind"]=="FLOAT_UNKNOWN" and x["location"]=="TASK 1338401" for x in issues)
            assert not receipt["result"]["critical_path_computed"]
            # Same native numerical ID, different GUID: model cannot decide
            # continuity or override independent application authority.
            guid=raw_fields(versions[1],"PROJECT")[0]["guid"].encode("ascii")
            assert versions[1].count(guid)==1
            ingest_exact(versions[1].replace(guid,b"OtherProgrammeGUID",1))
            denied=run_mounted_chat_query(ctl,query)
            assert denied["task_interpretation"]["basis"]=="MODEL_SELECTED_VALIDATED_ENUM_TOKENS",denied
            held=denied["engineering_work_run"]
            assert held["state"]=="HOLD" and held["result"] is None and "project GUID" in held["reason"] and not held["can_govern_truth"]
            assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:db.close_all_connections()
