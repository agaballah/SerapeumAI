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


def test_original_bytes_preserved_for_both_revisions(revisions):
    from src.infra.persistence.original_archive import resolve_archive, sha256_file
    db,path,v1,v2,before,unchanged = revisions
    archives = []
    for version,area in [(v1,45),(v2,125)]:
        row = db.execute("SELECT sha256,archive_relpath FROM file_versions WHERE file_version_id=?", (version,)).fetchone()
        archived = resolve_archive(db.root_dir,row[0],row[1])
        assert sha256_file(archived) == row[0]
        with fitz.open(stream=archived.read_bytes(),filetype="pdf") as doc:
            assert f"Area is {area} square meters approx." in doc[1].get_text()
        facts = areas(db,version)
        assert facts[0]["lineage"][0]["archived_source_path"] == str(archived)
        archives.append(str(archived))
    assert len(set(archives)) == 2
    record("preserved-originals", verified=2, archived_paths=archives)

@pytest.fixture
def archive_db(tmp_path):
    db = DatabaseManager(root_dir=str(tmp_path / ".serapeum"),project_id="synthetic")
    db.upsert_project(project_id="synthetic",name="Synthetic",root=str(tmp_path))
    try:
        yield db
    finally:
        db.close_all_connections()

def test_queued_extraction_reads_captured_version_not_changed_working_path(tmp_path,archive_db):
    db=archive_db
    queue=DeterministicQueue(db)
    path=tmp_path/"Queued-Revision.pdf"
    pdf(path,31,"A")
    first=IngestFileJob("queued-a","synthetic",str(path),path.name).run({"db":db,"manager":queue})
    path.unlink()
    pdf(path,72,"B")
    current_bytes=path.read_bytes()
    second=IngestFileJob("queued-b","synthetic",str(path),path.name).run({"db":db,"manager":queue})
    queue.drain()
    for result,area in [(first,31),(second,72)]:
        pages=db.execute("SELECT text_content FROM pdf_pages WHERE file_version_id=? AND page_no=2",(result["version_id"],)).fetchone()
        assert pages and f"Area is {area} square meters approx." in pages[0]
        assert [f["value"]["area"] for f in areas(db,result["version_id"])] == [float(area)]
    assert path.read_bytes()==current_bytes
    assert len(queue.deferred)==1, queue.deferred
    assert "72 square meters" in " ".join(r[0] for r in db.execute("SELECT text FROM doc_blocks").fetchall())
    assert "31 square meters" not in " ".join(r[0] for r in db.execute("SELECT text FROM doc_blocks").fetchall())
    record("queued-revisions-isolated",old=31,new=72,original_unchanged=True)

def test_identical_bytes_two_paths_keep_identity_and_share_archive(tmp_path,archive_db):
    db=archive_db
    queue=DeterministicQueue(db)
    path=tmp_path/"Same-A.pdf"
    pdf(path,45,"A")
    second=tmp_path/"Same-B.pdf"
    second.write_bytes(path.read_bytes())
    a=IngestFileJob("same-a","synthetic",str(path),path.name).run({"db":db,"manager":queue})
    b=IngestFileJob("same-b","synthetic",str(second),second.name).run({"db":db,"manager":queue})
    assert a["version_id"] != b["version_id"]
    assert a["file_id"] != b["file_id"]
    rows=db.execute("SELECT file_id,sha256,source_path,archive_relpath FROM file_versions").fetchall()
    assert len(rows)==2 and len({r[0] for r in rows})==2 and len({r[2] for r in rows})==2
    assert len({r[1] for r in rows})==1 and len({r[3] for r in rows})==1
    queue.drain()
    for result,source in [(a,path),(b,second)]:
        facts=areas(db,result["version_id"])
        assert len(facts)==1 and Path(facts[0]["lineage"][0]["source_path"])==source
    record("identical-bytes-dedup",logical_versions=2,archived_blobs=1)

def test_same_size_and_restored_mtime_change_is_not_skipped(tmp_path,archive_db):
    import os
    db=archive_db
    queue=DeterministicQueue(db)
    path=tmp_path/"mutable.txt"
    path.write_bytes(b"same size A")
    first=IngestFileJob("a","synthetic",str(path)).run({"db":db,"manager":queue})
    old=path.stat()
    path.write_bytes(b"same size B")
    os.utime(path,ns=(old.st_atime_ns,old.st_mtime_ns))
    second=IngestFileJob("b","synthetic",str(path)).run({"db":db,"manager":queue})
    assert first["version_id"]!=second["version_id"] and second["status"]=="ingested"
    record("metadata-collision-detected",old=first["version_id"],new=second["version_id"])

def test_corrupt_archive_fails_before_persisting_evidence(tmp_path,archive_db):
    from src.infra.persistence.original_archive import resolve_archive
    from src.application.jobs.extract_job import ExtractJob
    db=archive_db
    queue=DeterministicQueue(db)
    path=tmp_path/"Corruption.pdf"
    pdf(path,60,"A")
    result=IngestFileJob("c","synthetic",str(path)).run({"db":db,"manager":queue})
    row=db.execute("SELECT sha256,archive_relpath FROM file_versions").fetchone()
    archive=resolve_archive(db.root_dir,row[0],row[1])
    archive.write_bytes(b"corruption deliberately introduced by synthetic test")
    with pytest.raises(RuntimeError,match="archive missing or failed"):
        ExtractJob("bad","synthetic",result["version_id"],"pdf").run({"db":db,"manager":queue})
    assert db.execute("SELECT count(*) FROM pdf_pages").fetchone()[0]==0
    assert db.execute("SELECT status FROM extraction_runs").fetchone()[0]=="FAILED"
    record("corruption-fails-closed",no_evidence=True)

def test_legacy_unavailable_version_is_not_reconstructed_from_new_bytes(tmp_path,archive_db):
    from src.infra.persistence.original_archive import resolve_archive
    from src.application.jobs.extract_job import ExtractJob
    db=archive_db
    queue=DeterministicQueue(db)
    path=tmp_path/"Legacy.pdf"
    pdf(path,61,"A")
    result=IngestFileJob("old","synthetic",str(path)).run({"db":db,"manager":queue})
    row=db.execute("SELECT sha256,archive_relpath FROM file_versions").fetchone()
    archive=resolve_archive(db.root_dir,row[0],row[1])
    archive.unlink()
    db.execute("UPDATE file_versions SET archive_relpath=NULL")
    db.commit()
    path.unlink()
    pdf(path,99,"B")
    with pytest.raises(RuntimeError,match="no longer match"):
        ExtractJob("legacy","synthetic",result["version_id"],"pdf").run({"db":db,"manager":queue})
    assert db.execute("SELECT count(*) FROM pdf_pages").fetchone()[0]==0
    assert db.execute("SELECT archive_relpath FROM file_versions").fetchone()[0] is None
    record("legacy-missing-source-not-invented",no_evidence=True)

def test_capture_rejects_replacement_during_capture(tmp_path):
    from src.infra.persistence.original_archive import capture_original, sha256_file
    source = tmp_path / "racing.txt"
    source.write_bytes(b"initial contents")
    root = tmp_path / ".serapeum"
    def change_after_capture(temp):
        digest = sha256_file(temp)
        source.write_bytes(b"changed contents")
        return digest
    with pytest.raises(RuntimeError, match="changed during capture"):
        capture_original(source, root, hash_file=change_after_capture)
    assert not any(p.is_file() for p in (root / "originals").rglob("*"))
    record("replacement-during-capture-rejected", published_archive=False)


def test_external_inch_dxf_area_against_explicit_workbook_item(tmp_path):
    """20Vision public concept geometry; workbook/spec are controlled fixtures."""
    import os
    from types import SimpleNamespace
    from openpyxl import Workbook, load_workbook
    from src.tests.test_engineering_document_workflow import run_ingest
    from src.application.services.engineering_context import set_engineering_context
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    from src.application.services.rag_service import RAGService
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.engineering_boq_workflow import review_boq_workflow

    sample=os.environ.get("SERAPEUM_PUBLIC_INCH_DXF")
    if not sample:
        pytest.skip("Requires pinned public inch DXF")
    raw=Path(sample).read_bytes()
    assert hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()=="a7bc04c63c92a8a4b237dcb07f636f32389e028a"
    # Independent native group-code oracle, without using ezdxf or the app.
    lines=raw.decode("latin-1").splitlines()
    groups=[(k.strip(),v.strip()) for k,v in zip(lines[::2],lines[1::2])]
    n=groups.index(("9","$INSUNITS"));assert groups[n+1]==("70","1")
    entity_pos=groups.index(("5","BA"))
    start=max(k for k in range(entity_pos) if groups[k][0]=="0")
    end=next(k for k in range(entity_pos+1,len(groups)) if groups[k][0]=="0")
    entity=groups[start:end]
    assert entity[0]==("0","LWPOLYLINE") and ("8","A-SITE-PAVE") in entity and ("70","1") in entity
    assert [v for k,v in entity if k=="10"]==["145.6693","259.8425","259.8425","145.6693"]
    assert [v for k,v in entity if k=="20"]==["0.0","0.0","39.3701","39.3701"]
    # Independent exact conversion: (114.1732 in × 39.3701 in) × 0.0254².
    expected=("2.9000008459996112","2.7870912","0.1129096459996112")

    dxf=tmp_path/"Concept.dxf";dxf.write_bytes(raw)
    boq=tmp_path/"Fixture.xlsx"
    book=Workbook();sheet=book.active;sheet.title="BOQ"
    sheet.append(["Item","Description","Unit","Quantity"])
    sheet.append(["A-SITE-PAVE","Concept paving outline","ft2",30]);book.save(boq);book.close()
    spec=tmp_path/"Scope.txt";spec.write_text("ITEM A-SITE-PAVE: Concept paving outline\n",encoding="utf-8")
    sources=(boq,spec,dxf)
    hashes=[hashlib.sha256(p.read_bytes()).hexdigest() for p in sources]
    with patch("socket.socket.connect",side_effect=AssertionError("Network forbidden during local comparison")):
        db=run_ingest(tmp_path,list(sources))
        try:
            set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",
                                    substage="Concept estimate",reason="Public concept and synthetic scope only")
            controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(
                db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
            query='Compare BOQ item "A-SITE-PAVE" in "Fixture.xlsx" sheet "BOQ" against "Concept.dxf" handle BA and specification "Scope.txt".'
            work=run_mounted_chat_query(controller,query)["engineering_work_run"]
            assert work["state"]=="PROPOSED",work
            result=work["result"]
            assert tuple(result[k] for k in ("measured_m2","issued_m2","difference_m2"))==expected
            assert [i["source_sha256"] for i in work["inputs"]]==hashes
            assert result["classification"]=="POTENTIAL_QUANTITY_DIFFERENCE" and not work["can_govern_truth"]
            assert len(work["request_envelope"]["attempts"])==5
            assert review_boq_workflow(db,"offline",work["run_id"],"APPROVE","Test concept review only")["decision"]=="APPROVE"
            output=Path(db.root_dir)/result["workbook"]["relative_path"]
            wb=load_workbook(output,read_only=True,data_only=False)
            try:assert tuple(list(wb["BOQ review"].values)[1][2:5])==expected
            finally:wb.close()
        finally:db.close_all_connections()
        db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
        try:
            saved=db.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(work["run_id"],)).fetchone()
            assert json.loads(saved[0])==work
            assert hashlib.sha256(output.read_bytes()).hexdigest()==result["workbook"]["sha256"]
            for evidence,original in zip(work["inputs"],sources):
                assert (Path(db.root_dir)/evidence["archive_relpath"]).read_bytes()==original.read_bytes()
            assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
        finally:db.close_all_connections()


def test_published_door_width_excerpt_is_pinned_review_only(tmp_path):
    """U01 external published one-sentence excerpt, not a compliance verdict."""
    from types import SimpleNamespace
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.engineering_context import set_engineering_context
    from src.application.services.engineering_document_workflow import review_requirement_workflow
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    from src.application.services.rag_service import RAGService
    from src.compliance.standards_db import StandardsDatabase
    from src.reference_service.reference_manager import ReferenceManager
    from src.tests.test_engineering_document_workflow import run_ingest, replace

    # US Department of Justice public text, 2010 ADA Standards, §404.2.3.
    # https://www.ada.gov/law-and-regs/design-standards/2010-stds/
    # Only the opening sentence is used in this unit of evidence; conditions
    # and exceptions are deliberately not inferred from the excerpt.
    sentence="Door openings shall provide a clear width of 32 inches (815 mm) minimum."
    excerpt=tmp_path/"reference"/"ADA-2010-404.2.3-excerpt.txt"
    excerpt.parent.mkdir()
    excerpt.write_text("404.2.3 Clear Width\n"+sentence+"\n",encoding="utf-8")
    sha_ref=hashlib.sha256(excerpt.read_bytes()).hexdigest()
    project=tmp_path/"Door-schedule.txt"
    project.write_text("Door openings: D01 scheduled clear width 800 mm.\n",encoding="utf-8")
    sha_old=hashlib.sha256(project.read_bytes()).hexdigest()
    query="Find the applicable requirement in the project and selected code: door openings"
    with patch("socket.socket.connect",side_effect=AssertionError("Network forbidden during local requirement review")):
        db=run_ingest(tmp_path,[project])
        global_db=DatabaseManager(str(tmp_path/"global"/".serapeum"),db_name="global.sqlite3")
        try:
            reference=StandardsDatabase(global_db.db_path).import_reference_document(
                excerpt,code="ADA Standards for Accessible Design",edition="2010",region="US",
                publisher="US Department of Justice",source_type="STANDARD",share_confirmed=True)
            refs=ReferenceManager(db)
            set_engineering_context(db,"offline",role="Contractor",discipline="Arch",
                                    stage="TENDER",substage="Concept estimate",reason="Public excerpt comparison only")
            controller=SimpleNamespace(active_project_id="offline",db=db,
                orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,global_db),global_db=global_db),job_manager=None)
            unpinned=run_mounted_chat_query(controller,query)["engineering_work_run"]
            assert unpinned["state"]=="HOLD" and not unpinned["references"] and not unpinned["result"]
            selection=refs.create_set("Public source fixture",meta={"project_id":"offline"})
            refs.pin_standard("offline",selection["id"],global_db,reference["standard_id"])
            run=run_mounted_chat_query(controller,query)["engineering_work_run"]
            assert run["state"]=="PROPOSED" and not run["can_govern_truth"], run
            assert run["references"][0]["edition"]=="2010"
            assert run["references"][0]["source_sha256"]==sha_ref and sentence in run["references"][0]["method_quote"]
            assert run["inputs"][0]["source_sha256"]==sha_old
            assert run["result"]["issues"]==[{"unit":"mm","project_value":"800","reference_value":"815",
                                              "classification":"POTENTIAL_NUMERIC_CONFLICT_REVIEW_ONLY"}]
            assert run["result"]["decision"]=="UNRESOLVED"
            assert review_requirement_workflow(db,global_db,"offline",run["run_id"],"APPROVE",
                                               "Excerpt review only, not project compliance")["decision"]=="APPROVE"
            stale=run_mounted_chat_query(controller,query)["engineering_work_run"]
            assert stale["state"]=="PROPOSED"
            replace(db,project,"Door openings: D01 scheduled clear width 900 mm.\n")
            with pytest.raises(ValueError,match="changed|not current|not eligible|not selected"):
                review_requirement_workflow(db,global_db,"offline",stale["run_id"],"APPROVE","Superseded input")
            newer=run_mounted_chat_query(controller,query)["engineering_work_run"]
            assert newer["state"]=="PROPOSED",newer
            assert newer["inputs"][0]["source_sha256"]==hashlib.sha256(project.read_bytes()).hexdigest()
            assert newer["result"]["decision"]=="UNRESOLVED" and not newer["can_govern_truth"]
            assert newer["result"]["issues"][0]["project_value"]=="900"
            assert hashlib.sha256(excerpt.read_bytes()).hexdigest()==sha_ref
        finally:
            db.close_all_connections()
            global_db.close_all_connections()


def test_published_faa_revision_cover_text_keeps_both_sources(tmp_path):
    """U02 real public FAA memorandum pages; not a full-document assessment."""
    import os
    from types import SimpleNamespace
    from uuid import uuid4
    from pypdf import PdfReader
    from src.application.jobs.extract_job import ExtractJob
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.engineering_context import set_engineering_context
    from src.application.services.engineering_document_workflow import review_revision_workflow
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    from src.application.services.rag_service import RAGService
    from src.tests.test_engineering_document_workflow import run_ingest

    urls=(
        "https://aviacionlinecdn.eleco.com.ar/media/2022/09/eb-105-vertiports.pdf",
        os.environ.get("SERAPEUM_FAA_PUBLIC_2024_URL","https://www.faa.gov/airports/engineering/engineering_briefs/eb_105a_vertiports"),
    )
    variables=("SERAPEUM_FAA_PUBLIC_2022","SERAPEUM_FAA_PUBLIC_2024")
    if not all(os.environ.get(k) for k in variables):
        pytest.skip("Requires official public records fixture paths")
    originals=[Path(os.environ[k]) for k in variables]
    assert all(p.stat().st_size<30*1024**2 for p in originals)
    originals_sha=[hashlib.sha256(p.read_bytes()).hexdigest() for p in originals]
    anchors=("September 21, 2022","December 27, 2024")
    edition_tokens=("Engineering Brief No. 105","Engineering Brief No. 105A")
    slices=[]
    for src,date,token in zip(originals,anchors,edition_tokens):
        # Independent first-page textual oracle uses pypdf, not U02/PyMuPDF.
        text=" ".join((PdfReader(src).pages[0].extract_text() or "").split())
        assert date in text and token in text, text[:350]
        with fitz.open(src) as complete, fitz.open() as cover:
            cover.insert_pdf(complete,from_page=0,to_page=0)
            slices.append(cover.tobytes())
    assert slices[0]!=slices[1]
    scan=Path(os.environ["SERAPEUM_FAA_SCAN_2022"])
    assert not (PdfReader(scan).pages[0].extract_text() or "").strip()
    with fitz.open(scan) as complete, fitz.open() as cover:
        cover.insert_pdf(complete,from_page=0,to_page=0)
        scanned_cover=cover.tobytes()
    scan_path=tmp_path/"FAA-105-scan-comparison.pdf"
    scan_path.write_bytes(scanned_cover)
    path=tmp_path/"FAA-105-cover-review.pdf"
    path.write_bytes(slices[0])
    hashes=[hashlib.sha256(x).hexdigest() for x in slices]

    with patch("socket.socket.connect",side_effect=AssertionError("Network forbidden during local revision review")):
        db=run_ingest(tmp_path,[path,scan_path])
        try:
            set_engineering_context(db,"offline",role="Contractor",discipline="Arch",stage="TENDER",
                                    substage="Concept estimate",reason="Published cover text only")
            controller=SimpleNamespace(active_project_id="offline",db=db,orchestrator=AgentOrchestrator(
                db=db,llm=None,rag=RAGService(db,None),global_db=None),job_manager=None)
            prompt="Compare latest and prior revisions of FAA-105-cover-review.pdf."
            hold=run_mounted_chat_query(controller,prompt)["engineering_work_run"]
            assert hold["state"]=="HOLD" and not hold["result"] and "Prior revision unavailable" in hold["reason"],hold
            path.write_bytes(slices[1])
            jobs=[]
            manager=SimpleNamespace(submit=jobs.append)
            IngestFileJob(uuid4().hex,"offline",str(path)).run({"db":db,"manager":manager})
            for job in list(jobs):
                if isinstance(job,ExtractJob):job.run({"db":db,"manager":manager})
            run=run_mounted_chat_query(controller,prompt)["engineering_work_run"]
            assert run["state"]=="PROPOSED" and not run["can_govern_truth"],run
            assert [v["source_sha256"] for v in run["inputs"]]==hashes
            result=run["result"]
            assert result["comparison_scope"]=="NATIVE_TEXT_ONLY" and result["issues"]
            for side,date in zip(("prior","current"),anchors):
                snippets=[s for issue in result["issues"] for s in issue[side]]
                assert all(s["location"].startswith("PDF page 1, native text line ") for s in snippets)
                assert any(date in " ".join(s["text"].split()) for s in snippets), snippets
            assert all(i["decision"]=="UNRESOLVED" for i in result["issues"])
            stage=review_revision_workflow(db,"offline",run["run_id"],"APPROVE","Cover text reviewed only")
            assert stage["decision"]=="APPROVE" and not stage["can_govern_truth"]
            for inp,expected in zip(run["inputs"],slices):
                assert (Path(db.root_dir)/inp["archive_relpath"]).read_bytes()==expected
            assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in originals]==originals_sha
            assert path.read_bytes()==slices[1]
            scan_path.write_bytes(slices[1])
            scan_jobs=[]
            scan_manager=SimpleNamespace(submit=scan_jobs.append)
            IngestFileJob(uuid4().hex,"offline",str(scan_path)).run({"db":db,"manager":scan_manager})
            for job in list(scan_jobs):
                if isinstance(job,ExtractJob):job.run({"db":db,"manager":scan_manager})
            scanned=run_mounted_chat_query(controller,"Compare latest and prior revisions of FAA-105-scan-comparison.pdf.")["engineering_work_run"]
            assert scanned["state"]=="HOLD" and scanned["result"] is None and not scanned["can_govern_truth"],scanned
            assert any(t in scanned["reason"].lower() for t in ("text-free","partial native extraction")),scanned
            db.close_all_connections()
            db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
            row=db.execute("SELECT w.payload_json,r.decision,r.note FROM engineering_work_runs w JOIN engineering_work_reviews r ON r.run_id=w.run_id WHERE w.run_id=?",(run["run_id"],)).fetchone()
            assert json.loads(row[0])==run and tuple(row[1:])==("APPROVE","Cover text reviewed only")
            assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok" and not db.execute("PRAGMA foreign_key_check").fetchall()
            print(json.dumps({"gate":"external-faa-native-cover-revisions","sources":urls,"original_sha256":originals_sha,
                              "cover_sha256":hashes,"issues":len(result["issues"]),"scope":"NATIVE_TEXT_ONLY","scanned_prior_held":True,"certified":False}))
        finally:db.close_all_connections()
