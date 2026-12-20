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
        self.assertIsNone(self.ask("Check other-spec.txt."))
        self.register(changed)
        self.assertIsNone(self.ask("Compare spec.txt."))

    def test_named_discovery_and_unsupported(self):
        pending = self.source("pending.txt")
        other = self.source("other.txt")
        self.register(other,project="B")
        self.assertIn("waiting to be read", self.ask("Check pending.txt.", str(pending)))
        self.assertIsNone(self.ask("Find other.txt."))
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
