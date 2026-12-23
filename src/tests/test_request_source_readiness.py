import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.application.services.request_source_readiness import explicit_project_source_hold


class ExactSourceIntakeTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE documents(abs_path,file_hash,project_id);
        CREATE TABLE file_versions(file_version_id,sha256,source_path);
        CREATE TABLE extraction_runs(file_version_id,extractor_id,status,diagnostics_json);
        CREATE TABLE job_queue(project_id,type_name,status,payload_json);
        """)

    def source(self, name, raw=b"initial"):
        path = self.root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path

    def register(self, path, *, project="A"):
        key = str(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.db.execute("DELETE FROM documents WHERE abs_path=? AND project_id=?", (key,project))
        self.db.execute("INSERT INTO documents VALUES (?,?,?)",(key,digest,project))
        version = key+digest
        self.db.execute("INSERT INTO file_versions VALUES (?,?,?)",(version,digest,key))
        self.db.execute("INSERT INTO extraction_runs VALUES (?,'text','SUCCESS','{}')",(version,))

    def ask(self, query, *observe):
        return explicit_project_source_hold(self.db,"A",self.root,query,observe)

    def test_current_changed_file_blocks_only_affected_request(self):
        changed, steady = self.source("spec.txt"),self.source("steady.txt")
        self.register(changed); self.register(steady)
        self.assertIsNone(self.ask('Compare "spec.txt".'))
        changed.write_text("new revision", encoding="utf-8")
        self.assertIn("waiting to be read",self.ask("Compare spec.txt."))
        self.assertIsNone(self.ask("Check steady.txt."))
        self.assertIn("not in the current project",self.ask("Check other-spec.txt."))
        self.register(changed)
        self.assertIsNone(self.ask("Compare spec.txt."))

    def test_named_discovery_and_unsupported(self):
        pending = self.source("pending.txt")
        other = self.source("other.txt")
        self.register(other,project="B")
        self.assertIn("waiting to be read", self.ask("Check pending.txt.", str(pending)))
        self.assertIn("not in the current project",self.ask("Find other.txt."))
        unsupported = self.source("later.xyz")
        self.assertIn("not supported",self.ask("Check later.xyz.",str(unsupported)))

    def test_duplicate_relative_name_and_removed_source(self):
        a = self.source("one/spec.txt")
        b = self.source("two/spec.txt")
        self.register(a); self.register(b)
        self.assertIn("Several project files",self.ask("Open spec.txt."))
        self.assertIsNone(self.ask("Open two/spec.txt."))
        b.unlink()
        self.assertIn("cannot be read",self.ask("Open two/spec.txt."))
        self.assertIsNone(self.ask("Open one/spec.txt."))


if __name__ == "__main__":
    unittest.main()


def test_mounted_named_file_does_not_retrieve_other_files(tmp_path):
    from types import SimpleNamespace
    from src.tests.test_engineering_document_workflow import run_ingest
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.rag_service import RAGService
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    a=tmp_path/"BuildingA.txt";a.write_text("Wind height used is 10 m.")
    b=tmp_path/"BuildingB.txt";b.write_text("Wind height used is 25 m.")
    db=run_ingest(tmp_path,[a,b])
    prompts=[]
    def chat(**kw):
        prompts.append(str(kw["messages"]))
        return {"choices":[{"message":{"content":"Wind height used is 10 m."}}]}
    ctl=SimpleNamespace(active_project_id="offline",project_root=str(tmp_path),db=db,orchestrator=AgentOrchestrator(db=db,llm=SimpleNamespace(chat=chat),rag=RAGService(db)),job_manager=None)
    try:
        result=run_mounted_chat_query(ctl,"What is the wind height in BuildingA.txt?")
        assert result["mode"]=="answered" and result["supporting_only"]
        assert len(prompts)==1 and "25 m" not in prompts[0] and "10 m" in prompts[0]
        assert all(c.get("source_path")==str(a) for c in result["citations"])
        result=run_mounted_chat_query(ctl,"What is the wind height in OtherSite.txt?")
        assert result["mode"]=="refused" and result["compliance_status"]=="PROJECT_SOURCE_NOT_READY"
        assert len(prompts)==1
        result=run_mounted_chat_query(ctl,"Compare BuildingA.txt with OtherSite.txt.")
        assert result["mode"]=="refused" and len(prompts)==1
    finally:db.close_all_connections()


def test_pinned_reference_filename_scope(tmp_path):
    from types import SimpleNamespace
    from src.tests.test_engineering_document_workflow import run_ingest
    from src.infra.persistence.database_manager import DatabaseManager
    from src.compliance.standards_db import StandardsDatabase
    from src.reference_service.reference_manager import ReferenceManager
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.rag_service import RAGService
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    local=tmp_path/"project";local.mkdir()
    p=local/"Design.txt";p.write_text("Wind height is 25 m.")
    db=run_ingest(local,[p]);g=DatabaseManager(str(tmp_path/"shared"),db_name="global.sqlite3")
    ref=tmp_path/"SelectedMethod.txt";ref.write_text("Wind height is 10 m.")
    try:
        record=StandardsDatabase(g.db_path).import_reference_document(str(ref),code="Synthetic method",edition="2025",publisher="Example issuer",region="Test",source_type="TECHNIQUE",share_confirmed=True)
        mgr=ReferenceManager(db);chosen=mgr.create_set("Selected",meta={"project_id":"offline"});mgr.pin_standard("offline",chosen["id"],g,record["standard_id"])
        prompts=[]
        def chat(**kw):
            prompts.append(str(kw["messages"]))
            return {"choices":[{"message":{"content":"Wind height is 10 m."}}]}
        ctl=SimpleNamespace(active_project_id="offline",project_root=str(local),db=db,global_db=g,orchestrator=AgentOrchestrator(db=db,global_db=g,llm=SimpleNamespace(chat=chat),rag=RAGService(db,g)),job_manager=None)
        result=run_mounted_chat_query(ctl,"What is the wind height in SelectedMethod.txt?")
        assert result["mode"]=="answered" and result["supporting_only"]
        assert prompts and "25 m" not in prompts[-1] and "10 m" in prompts[-1]
        assert all(c["source_type"]=="global_reference" and c.get("source_path")==str(ref) for c in result["citations"])
    finally:db.close_all_connections();g.close_all_connections()
