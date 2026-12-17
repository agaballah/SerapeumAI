"""Native PDF document-control acceptance probes using real production jobs.

No model calls, fake extraction, or fabricated fact rows. The tiny queue adapter
executes deterministic jobs synchronously, recording model-dependent jobs as
deferred; it does not claim to qualify the mounted runtime or asynchronous UI.
"""
from collections import deque
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import fitz
import pytest

from src.application.api.fact_api import FactQueryAPI
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.build_facts_job import BuildFactsJob
from src.infra.persistence.database_manager import DatabaseManager

def pdf(path, area, revision):
    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((72, 72), f"MECHANICAL SCOPE - REVISION {revision}", fontsize=12)
    p.insert_text((72, 105), "Generator room is in scope.", fontsize=12)
    p.insert_text((72, 135), "Scope includes underground diesel tank.", fontsize=12)
    p.insert_text((72, 165), "This synthetic technical specification has native text only.", fontsize=12)
    p = doc.new_page()
    p.insert_text((72, 72), f"AREA REQUIREMENTS - REVISION {revision}", fontsize=12)
    p.insert_text((72, 105), f"Area is {area} square meters approx.", fontsize=12)
    p.insert_text((72, 135), "Contractor shall consider approved vendor requirements as per Vendor Manual.", fontsize=10)
    p.insert_text((72, 165), "Detailed design required. All measurements require engineering review.", fontsize=10)
    doc.save(path)
    doc.close()

class DeterministicQueue:
    def __init__(self, db):
        self.db = db
        self.pending = deque()
        self.deferred = []
        self.executed = []
    def submit(self, job):
        self.pending.append(job)
    def drain(self):
        while self.pending:
            job = self.pending.popleft()
            if job.type_name in ("EXTRACT", "FILE_LINKER", "BUILD_FACTS"):
                value = job.run({"db": self.db, "manager": self})
                self.executed.append((job.type_name, value))
            elif job.type_name == "ANALYZE_DOC":
                self.deferred.append(job.type_name)
            else:
                raise AssertionError(f"Unexpected job {job.type_name}")

def ingest(db, queue, path, job_id):
    checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    with patch("socket.socket.connect", side_effect=AssertionError("network forbidden in deterministic lane")):
        result = IngestFileJob(job_id, "synthetic", str(path), path.name).run({"db":db,"manager":queue})
        queue.drain()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == checksum, "input file modified by product"
    assert result["version_id"] == checksum
    return result

def areas(db, snapshot):
    result = FactQueryAPI(db).fact_list("document.area_approx", "synthetic", snapshot)
    return result["facts"]

def record(name, **values):
    print(json.dumps({"gate":name, **values}, default=str), flush=True)

@pytest.fixture(scope="module")
def revisions(tmp_path_factory):
    root = tmp_path_factory.mktemp("document-control")
    path = root / "Technical-Scope.pdf"
    db = DatabaseManager(root_dir=str(root / ".serapeum"), project_id="synthetic")
    db.upsert_project(project_id="synthetic", name="Synthetic", root=str(root))
    queue = DeterministicQueue(db)
    try:
        pdf(path,45,"A")
        first_original = path.read_bytes()
        first = ingest(db,queue,path,"ingest-a")
        v1 = first["version_id"]
        before = areas(db,v1)
        unchanged = ingest(db,queue,path,"unchanged-a")
        assert path.read_bytes() == first_original

        # A revised external document intentionally replaces the fixture at the
        # same path. The app must not change it or misattribute its contents.
        path.unlink()
        pdf(path,125,"B")
        second = ingest(db,queue,path,"ingest-b")
        v2 = second["version_id"]
        assert v1 != v2
        record("executed-production-jobs", jobs=queue.executed, deferred=queue.deferred)
        yield db, path, v1, v2, before, unchanged
    finally:
        db.close_all_connections()

def test_registry_hashes_and_preserved_page_text(revisions):
    db,path,v1,v2,before,unchanged = revisions
    assert unchanged["status"] == "unchanged"
    versions = db.execute("SELECT file_version_id,sha256,source_path FROM file_versions").fetchall()
    assert len(versions) == 2
    assert {r[0] for r in versions} == {v1,v2}
    assert all(r[0] == r[1] and Path(r[2]) == path for r in versions)
    for v, expected, wrong in [(v1,"45","125"),(v2,"125","45")]:
        pages = db.execute("SELECT page_no,text_content FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(v,)).fetchall()
        assert [p[0] for p in pages] == [1,2]
        assert f"Area is {expected} square meters approx." in pages[1][1]
        assert f"Area is {wrong} square meters approx." not in pages[1][1]
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    record("registry-and-native-page-evidence", versions=2,pages=4,duplicate_skipped=True,integrity="ok")

def test_first_ingestion_fact_provenance(revisions):
    db,path,v1,v2,before,unchanged = revisions
    assert len(before) == 1, before
    fact = before[0]
    assert fact["value"] == {"area":45.0,"approx":True}, fact
    assert fact["status"] == "VALIDATED"
    assert len(fact["lineage"]) == 1
    lineage = fact["lineage"][0]
    assert lineage["file_version_id"] == v1
    assert Path(lineage["source_path"]) == path
    assert lineage["location"]["page_or_slide"] == 2
    assert "45 square meters" in lineage["location"]["snippet"]
    record("first-ingestion-fact", value=fact["value"],page=2,version=v1)

def test_historical_snapshot_query_is_exact(revisions):
    db,path,v1,v2,before,unchanged = revisions
    expected = {v1:45.0,v2:125.0}
    observations = {}
    for v in (v1,v2):
        facts = areas(db,v)
        observations[v] = [{"value":f["value"],"lineage":f["lineage"]} for f in facts]
    record("snapshot-query-observed",observations=observations)
    for v in (v1,v2):
        facts = observations[v]
        assert len(facts) == 1, f"Snapshot {v} is mixed: {facts}"
        assert facts[0]["value"] == {"area":expected[v],"approx":True}
        assert len(facts[0]["lineage"]) == 1
        assert facts[0]["lineage"][0]["file_version_id"] == v

def test_rebuild_previous_version_never_uses_new_revision(revisions):
    db,path,v1,v2,before,unchanged = revisions
    from src.engine.builders.document_builder import DocumentBuilder
    facts = DocumentBuilder(db).build("synthetic",v1)
    values = [f.value for f in facts if f.fact_type == "document.area_approx"]
    record("historical-rebuild-observed", version=v1, values=values)
    assert values == [{"area":45.0,"approx":True}], f"Wrong revision was read: {values}"

def test_current_revision_document_registry_hash(revisions):
    db,path,v1,v2,before,unchanged = revisions
    row = db.execute("SELECT file_hash FROM documents WHERE abs_path=?",(str(path),)).fetchone()
    record("document-registry-current-hash",actual=row[0] if row else None,expected=v2)
    assert row and row[0] == v2, "Document row retained stale content hash"

def test_live_view_and_single_fact_use_only_current_revision(revisions):
    db,path,v1,v2,before,unchanged = revisions
    api = FactQueryAPI(db)
    facts = areas(db,None)
    assert len(facts) == 1 and facts[0]["value"] == {"area":125.0,"approx":True}
    assert facts[0]["lineage"][0]["file_version_id"] == v2
    single = api.fact_get("document.area_approx", facts[0]["subject_id"])["facts"]
    assert len(single) == 1 and single[0]["lineage"][0]["file_version_id"] == v2
    assert areas(db, "unknown-snapshot") == []
    record("live-and-unknown-snapshot", current=v2, unknown_returns_no_facts=True)

def test_common_unchanged_fact_preserves_both_revision_identities(revisions):
    db,path,v1,v2,before,unchanged = revisions
    api = FactQueryAPI(db)
    f1 = api.fact_list("document.scope_item", "synthetic", v1)["facts"]
    f2 = api.fact_list("document.scope_item", "synthetic", v2)["facts"]
    assert len(f1) == len(f2) == 1
    assert f1[0]["fact_id"] != f2[0]["fact_id"]
    assert f1[0]["lineage"][0]["file_version_id"] == v1
    assert f2[0]["lineage"][0]["file_version_id"] == v2
    record("common-fact-version-identity", first=f1[0]["fact_id"], second=f2[0]["fact_id"])
