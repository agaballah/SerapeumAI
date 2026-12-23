"""Filename similarity is not engineering evidence; retain every human decision."""
from pathlib import Path
import pytest

from src.application.jobs.file_linker_job import FileLinkerJob
from src.infra.persistence.database_manager import DatabaseManager


@pytest.fixture
def db(tmp_path):
    db = DatabaseManager(str(tmp_path / ".serapeum"), project_id="p")
    try:
        yield db
    finally:
        db.close_all_connections()


def version(db, fid, path, vid, digest, *, project="p", current=True, at=1):
    db.execute("INSERT OR IGNORE INTO file_registry VALUES(?,?,?,?)", (fid, project, path, at))
    db.execute("""INSERT INTO file_versions(file_version_id,file_id,sha256,size_bytes,file_ext,imported_at,source_path)
                  VALUES(?,?,?,?,?,?,?)""", (vid, fid, digest, 10, Path(path).suffix, at, path))
    if current:
        set_current(db, fid, path, digest, project=project)
    db.commit()


def set_current(db, fid, path, digest, *, project="p"):
    db.execute("""INSERT INTO documents(doc_id,project_id,abs_path,file_hash)
        VALUES(?,?,?,?) ON CONFLICT(doc_id) DO UPDATE SET file_hash=excluded.file_hash""",
        ("doc-" + fid, project, path, digest))
    db.commit()


def run(db, file_id="rich", project="p"):
    return FileLinkerJob("t", project, file_id).run({"db":db})


def test_current_version_candidate_is_not_certified_and_decisions_survive(db, tmp_path):
    rich, pdf = str(tmp_path / "layout.dwg"), str(tmp_path / "layout.pdf")
    version(db, "rich", rich, "sameprefix-a", "hash-a")
    version(db, "pdf", pdf, "sameprefix-b", "hash-b")
    # Same filename but wrong project/directory: not linked.
    version(db, "other", pdf, "other-version", "other-hash", project="other")
    version(db, "different-directory", str(tmp_path/"other"/"layout.pdf"), "other-dir", "other-dir-hash")
    assert run(db)["linked"] == 1
    r = db.execute("SELECT * FROM links").fetchone()
    assert (r["project_id"],r["from_id"],r["to_id"]) == ("p","sameprefix-a","sameprefix-b")
    assert (r["status"],r["confidence_tier"],r["confidence"],r["validated_at"]) == ("CANDIDATE","CANDIDATE",0.0,None)
    assert run(db, "pdf")["linked"] == 0
    db.execute("UPDATE links SET status='REJECTED' WHERE link_id=?", (r["link_id"],))
    db.commit()
    assert run(db)["linked"] == 0
    assert db.execute("SELECT status FROM links").fetchone()[0] == "REJECTED"
    # New version with the same eight-character prefix gets its own link.
    version(db, "rich", rich, "sameprefix-new", "hash-new", at=2)
    assert run(db)["linked"] == 1
    new = db.execute("SELECT link_id,status FROM links WHERE from_id='sameprefix-new'").fetchone()
    assert new[0] != r["link_id"] and new[1] == "CANDIDATE"
    db.execute("UPDATE links SET status='VALIDATED',validated_at=42 WHERE link_id=?", (new[0],))
    db.commit()
    assert run(db)["linked"] == 0
    # Restoring old source must not use latest imported_at or alter its decision.
    set_current(db, "rich", rich, "hash-a")
    assert run(db)["linked"] == 0
    assert dict(db.execute("SELECT from_id,status FROM links").fetchall()) == {"sameprefix-a":"REJECTED","sameprefix-new":"VALIDATED"}
    assert run(db, "other")["status"] == "skipped"
    assert run(db, "rich", "other")["status"] == "skipped"


def test_no_current_document_no_link(db, tmp_path):
    version(db,"rich",str(tmp_path/"b.dwg"),"r","rhash",current=False)
    version(db,"pdf",str(tmp_path/"b.pdf"),"p","phash")
    assert run(db)["linked"] == 0
    assert db.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 0


def test_migration_demotes_only_legacy_heuristics_and_preserves_prior_receipt(db):
    rows = [
        ("old","AUTO_VALIDATED","AUTO_VALIDATED","heuristic_exact_basename_v2"),
        ("approved","VALIDATED","AUTO_VALIDATED","heuristic_exact_basename_v2"),
        ("rejected","REJECTED","AUTO_VALIDATED","heuristic_exact_basename_v2"),
        ("other","AUTO_VALIDATED","AUTO_VALIDATED","independent_evidence"),
        ("certified","AUTO_VALIDATED","MANUAL_CERTIFIED","heuristic_exact_basename_v2"),
    ]
    for lid,status,tier,method in rows:
        db.execute("""INSERT INTO links(link_id,project_id,link_type,from_kind,from_id,to_kind,to_id,
            status,confidence,confidence_tier,method_id,created_at,validated_at)
            VALUES(?, 'p','REPRESENTATION_OF','file_version','r','file_version','p',?,1.0,?,?,1,2)""",
            (lid,status,tier,method))
    db.commit()
    migration = Path(__file__).resolve().parents[1]/"infra"/"persistence"/"migrations"/"036_filename_link_requalification.sql"
    # Reapply to represent an upgraded pre-v36 database, then test idempotency.
    db.execute_script(migration.read_text())
    db.execute_script(migration.read_text())
    state={r[0]:tuple(r[1:]) for r in db.execute("SELECT link_id,status,confidence_tier,confidence,validated_at FROM links")}
    assert state["old"] == ("CANDIDATE","CANDIDATE",0.0,None)
    for lid,status,tier,_ in rows[1:]:
        assert state[lid] == (status,tier,1.0,2)
    history=db.execute("SELECT link_id,prior_status,prior_confidence,prior_validated_at FROM filename_link_requalification_history").fetchall()
    assert [tuple(r) for r in history] == [("old","AUTO_VALIDATED",1.0,2)]
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_ingest_reactivated_revision_queues_link_without_repeat_extraction(db, tmp_path):
    from src.application.jobs.ingest_file_job import IngestFileJob
    from unittest.mock import Mock

    source = tmp_path / "layout.dwg"
    manager=Mock()
    def ingest(payload):
        source.write_bytes(payload)
        manager.submit.reset_mock()
        result=IngestFileJob("ingest","p",str(source)).run({"db":db,"manager":manager})
        return result,[c.args[0].type_name for c in manager.submit.call_args_list]

    orig,jobs=ingest(b"first revision")
    assert jobs == ["EXTRACT","FILE_LINKER"]
    newer,jobs=ingest(b"second revision")
    assert newer["version_id"] != orig["version_id"] and jobs == ["EXTRACT","FILE_LINKER"]
    restored,jobs=ingest(b"first revision")
    assert restored["status"] == "unchanged" and restored["version_id"] == orig["version_id"]
    assert jobs == ["FILE_LINKER"]
    same,jobs=ingest(b"first revision")
    assert same["status"] == "unchanged" and not jobs
