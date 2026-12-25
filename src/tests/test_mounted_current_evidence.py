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
        from pathlib import Path
        assert Path(db.root_dir).name==".serapeum"
        assert not RAGService(db).retrieve_evidence("designation")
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
        authority=result["output_classification"]
        assert authority["category"]=="SOURCE_EVIDENCE_REVIEW" and not authority["model_output_is_authority"]
        assert any("non-governing" in x for x in authority["assumptions"])
        assert len(llm.prompts)==1
        assert new in llm.prompts[0] and "NEW-ORBIT" in llm.prompts[0]
        assert old not in llm.prompts[0] and "OLD-ZEBRA" not in llm.prompts[0] and "FOREIGN-BETA" not in llm.prompts[0]
        assert result["citations"] and {r["file_version_id"] for r in result["citations"]}=={new}
        assert all(r["authority"]=="support_only" for r in result["citations"])
        # A fabricated derived record carrying a genuine version must not
        # cross the deterministic evidence boundary.  The real FTS index is used.
        row=results[0]
        db.execute("""INSERT INTO doc_blocks(doc_id,block_id,page_index,heading_title,level,text,source_type,created_at,file_version_id)
            VALUES (?,?,?,?,?,?,?,?,?)""",(row["doc_id"],"poison-derived",0,"AI only",0,"designation POISON-AI","ai_summary",db._ts(),new))
        db.commit()
        assert all("POISON-AI" not in r["text"] for r in db.search_current_evidence("designation"))
        assert "POISON-AI" not in rag.retrieve_context("designation")
        from src.infra.persistence.original_archive import resolve_archive
        reg=db.execute("SELECT sha256,archive_relpath FROM file_versions WHERE file_version_id=?",(new,)).fetchone()
        archive=resolve_archive(db.root_dir,reg[0],reg[1])
        preserved=archive.read_bytes()
        archive.write_bytes(b"Synthetic deliberate corruption")
        assert not db.search_current_evidence("designation")
        assert not rag.retrieve_context("designation")
        archive.write_bytes(preserved)
        assert any("NEW-ORBIT" in r["text"] for r in db.search_current_evidence("designation"))
        archive.unlink()
        assert not db.search_current_evidence("designation")
        archive.write_bytes(preserved)
        assert any("NEW-ORBIT" in r["text"] for r in db.search_current_evidence("designation"))
        print("Mounted model boundary: pending revision refuses; current source + exact version, cross-project excluded; Arabic search; poisoned AI and missing/corrupt archive held")
    finally:
        db.close_all_connections()
