"""Project entry cannot be unlocked by an old, foreign or unsupported source."""
import json
import sqlite3
import unittest

from src.application.services.project_readiness import read_intake_readiness


class IntakeReadinessTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
        CREATE TABLE documents (abs_path TEXT, file_hash TEXT, project_id TEXT);
        CREATE TABLE file_versions (file_version_id TEXT, sha256 TEXT, source_path TEXT);
        CREATE TABLE extraction_runs (
            file_version_id TEXT, extractor_id TEXT, status TEXT, diagnostics_json TEXT
        );
        CREATE TABLE job_queue (project_id TEXT, type_name TEXT, status TEXT, payload_json TEXT);
        """)

    def add_document(self, path, digest, *, project="project", status="SUCCESS", extractor="pdf", meta=None):
        version = path + digest
        self.db.execute("INSERT INTO documents VALUES (?,?,?)", (path, digest, project))
        self.db.execute("INSERT INTO file_versions VALUES (?,?,?)", (version, digest, path))
        self.db.execute("INSERT INTO extraction_runs VALUES (?,?,?,?)",
                        (version, extractor, status, json.dumps(meta or {})))
        return version

    def state(self, paths, *, enumerated=True):
        return read_intake_readiness(self.db, "project", paths, enumerated=enumerated)

    def test_empty_incomplete_and_foreign(self):
        self.add_document("p.pdf", "a", project="different")
        self.assertFalse(self.state({}).chat_ready)
        self.assertFalse(self.state({"p.pdf": "a"}).chat_ready)
        self.add_document("q.pdf", "b")
        self.assertFalse(self.state({"q.pdf": "b"}, enumerated=False).chat_ready)

    def test_unsupported_partial_and_ocr_remain_disclosed(self):
        self.add_document("ok.pdf", "a", meta={"pdf_page_count": 3, "page_count": 3})
        self.add_document("mixed.pdf", "b", meta={"ocr_unverified_pages": [1], "pdf_page_count": 1})
        self.add_document("unreadable.pdf", "c", status="PARTIAL", meta={"ocr_holds": [{"page": 1}]})
        self.add_document("table.pdf", "d", status="PARTIAL")
        self.add_document("cad.exe", "e", status="PARTIAL", extractor="unsupported-format")
        state = self.state({"ok.pdf": "a", "mixed.pdf": "b", "unreadable.pdf": "c",
                            "table.pdf": "d", "cad.exe": "e"})
        self.assertTrue(state.chat_ready)
        self.assertEqual(state.dispositioned, 5)
        results = {s.path: s for s in state.sources}
        self.assertEqual([results[p].state for p in ("ok.pdf", "mixed.pdf", "unreadable.pdf",
                                                   "table.pdf", "cad.exe")],
                         ["extracted", "review_required", "needs_visual", "partial", "unsupported"])
        self.assertEqual(results["ok.pdf"].observed_pages, 3)
        self.assertIsNone(results["mixed.pdf"].observed_pages)
        self.assertFalse(self.state({"mixed.pdf": "b"}).chat_ready)

    def test_exact_revision_and_failed_disposition(self):
        self.add_document("revised.pdf", "old")
        self.add_document("other.pdf", "stable")
        docs = {"revised.pdf": "new", "other.pdf": "stable"}
        self.assertFalse(self.state(docs).chat_ready)
        for status in ("RUNNING", "FAILED"):
            self.db.execute("INSERT INTO job_queue VALUES (?,?,?,?)",
                            ("project", "INGEST_FILE", status, json.dumps({"file_path": "revised.pdf"})))
        state = self.state(docs)
        self.assertTrue(state.chat_ready)
        self.assertEqual({s.path: s.state for s in state.sources}["revised.pdf"], "failed")


if __name__ == "__main__":
    unittest.main()


def test_project_waits_for_fact_builder():
    test=IntakeReadinessTest()
    test.setUp()
    try:
        version=test.add_document("scope.pdf","a")
        test.db.execute("INSERT INTO job_queue VALUES(?,?,?,?)",("project","BUILD_FACTS","PENDING",json.dumps({"builder_type":"source_assertion","snapshot_id":version})))
        assert not test.state({"scope.pdf":"a"}).chat_ready
        assert test.state({"scope.pdf":"a"}).sources[0].state=="building_facts"
        test.db.execute("UPDATE job_queue SET status='COMPLETED'")
        assert test.state({"scope.pdf":"a"}).chat_ready
        test.db.execute("UPDATE job_queue SET status='FAILED'")
        assert test.state({"scope.pdf":"a"}).sources[0].state=="fact_review_required"
    finally:
        test.doCleanups()
