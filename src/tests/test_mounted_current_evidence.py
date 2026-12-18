"""Actual mounted retrieval boundary, including pending revisions and foreign project."""
import hashlib
from types import SimpleNamespace
from src.tests.test_real_legacy_office import run_ingest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.extract_job import ExtractJob
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.rag_service import RAGService


class Recorder:
    def __init__(self): self.prompts=[]
    def chat(self, messages, **kwargs):
        self.prompts.append("\n".join(m["content"] for m in messages))
        return {"choices":[{"message":{"content":"Non-governing synthesis"}}]}


def test_current_bound_source_only_in_mounted_model_prompt(tmp_path):
    root=tmp_path/"project"
    root.mkdir()
    path=root/"scope.txt"
    path.write_text("Engineering gate designation is OLD-ZEBRA. المساحة القديمة.",encoding="utf-8")
    old=hashlib.sha256(path.read_bytes()).hexdigest()
    db=run_ingest(root,[path])
    class Manager:
        def __init__(self): self.jobs=[]
        def submit(self,job): self.jobs.append(job)
    manager=Manager()
    try:
        db.upsert_project(project_id="foreign",name="Foreign",root=str(tmp_path))
        foreign=tmp_path/"foreign.txt"
        foreign.write_text("Engineering gate designation is FOREIGN-BETA.",encoding="utf-8")
        IngestFileJob("foreign","foreign",str(foreign)).run({"db":db,"manager":manager})
        for job in manager.jobs:
            if isinstance(job,ExtractJob): job.run({"db":db,"manager":manager})
        manager.jobs.clear()
        path.write_text("Engineering gate designation is NEW-ORBIT. المساحة الجديدة.",encoding="utf-8")
        new=hashlib.sha256(path.read_bytes()).hexdigest()
        IngestFileJob("new","offline",str(path)).run({"db":db,"manager":manager})
        rag=RAGService(db)
        assert not rag.retrieve_evidence("designation")
        llm=Recorder()
        controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(db=db,llm=llm,rag=rag),job_manager=None)
        result=run_mounted_chat_query(controller,"designation")
        assert result["mode"]=="refused" and not llm.prompts
        for job in list(manager.jobs):
            if isinstance(job,ExtractJob): job.run({"db":db,"manager":manager})
        results=rag.retrieve_evidence("designation")
        assert {r["file_version_id"] for r in results}=={new},results
        assert "NEW-ORBIT" in results[0]["text"]
        assert rag.retrieve_evidence("المساحة")
        result=run_mounted_chat_query(controller,"designation")
        assert result["mode"]=="answered" and result["supporting_only"]
        assert len(llm.prompts)==1
        assert new in llm.prompts[0] and "NEW-ORBIT" in llm.prompts[0]
        assert old not in llm.prompts[0] and "OLD-ZEBRA" not in llm.prompts[0] and "FOREIGN-BETA" not in llm.prompts[0]
        assert result["citations"] and {r["file_version_id"] for r in result["citations"]}=={new}
        assert all(r["authority"]=="support_only" for r in result["citations"])
        print("Mounted model boundary: pending revision refuses; current source + exact version, cross-project excluded; Arabic search")
    finally:
        db.close_all_connections()
