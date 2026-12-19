"""Automatic intake uses the same actual persistent worker as manual sync."""
import hashlib
import json
from unittest.mock import patch

import pytest

from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.services.project_intake import ProjectIntake, authorized_source, project_output_folders
from src.infra.persistence.database_manager import DatabaseManager
from src.reference_service.reference_manager import ReferenceManager
from src.tests.test_model_independent_sync import create_manager, completed, until, statuses

def mount(root):
    db = DatabaseManager(str(root / ".serapeum"), project_id=root.name)
    db.upsert_project(project_id=root.name, name=root.name, root=str(root))
    manager = create_manager(db)
    manager.project_id = root.name
    manager.start()
    return db, manager, ProjectIntake(root, root.name, manager)

def wait_text(db, path):
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return until(lambda: completed(db,0) if db.execute(
        "SELECT 1 FROM pdf_pages WHERE file_version_id IN (SELECT file_version_id FROM file_versions WHERE sha256=?)",
        (digest,)).fetchone() else None)

def test_incremental_intake_reopen_rename_missing_and_project_isolation(tmp_path):
    a,b = tmp_path/"a"/"SameName",tmp_path/"b"/"SameName"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    first,other = a/"scope.txt", b/"scope.txt"
    first.write_text("Synthetic scope record TURQUOISEALPHA.")
    other.write_text("Synthetic scope record AMBERBETA.")
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), \
         patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
        db,m,scanner=mount(a)
        try:
            assert scanner.scan()["queued"]==1
            wait_text(db,first)
            saved = statuses(db)
            assert scanner.scan()["queued"]==0 and statuses(db)==saved
            new=a/"new.txt"
            new.write_text("SECONDNOTE")
            assert scanner.scan()["queued"]==1
            wait_text(db,new)
            original=first.read_bytes()
            first.write_text("Synthetic scope revised TURQUOISEGAMMA.")
            assert scanner.scan()["queued"]==1
            wait_text(db,first)
            assert not db.search_current_evidence("TURQUOISEALPHA",a.name)
            assert db.search_current_evidence("TURQUOISEGAMMA",a.name)
            renamed=a/"renamed.txt"
            new.rename(renamed)
            result=scanner.scan()
            assert result["queued"]==1 and str(new) in result["missing"]
            wait_text(db,renamed)
            archive=db.execute("SELECT archive_relpath FROM file_versions WHERE sha256=?",(hashlib.sha256(original).hexdigest(),)).fetchone()[0]
            assert (a/".serapeum"/archive).read_bytes()==original
            assert scanner.scan()["queued"]==0
            saved_count=len(statuses(db))
            scanner.close()
            m.stop()
            db.close_all_connections()
            db,m,scanner=mount(a)
            assert scanner.scan()["queued"]==0
            assert len(statuses(db))==saved_count
            assert str(new) in scanner.scan()["missing"]
            assert not db.search_current_evidence("AMBERBETA",a.name)
            with pytest.raises(ValueError,match="another project"):
                m.submit(IngestFileJob("bad","different",str(other)))
            with pytest.raises(ValueError):
                authorized_source(a,other)
            # A queued path is checked again by the actual worker.
            m.submit(IngestFileJob("outside",a.name,str(other),authorized_root=str(a)))
            until(lambda: db.execute("SELECT status FROM job_queue WHERE job_id='outside'").fetchone()[0]=="FAILED")
            assert not db.search_current_evidence("AMBERBETA",a.name)
            refs = ReferenceManager(db)
            ref = refs.create_set('Selected only in A')
            refs.set_active(a.name, ref['id'])
            a_result = db.execute("SELECT job_id,result_json FROM job_queue WHERE type_name='INGEST_FILE' AND status='COMPLETED' LIMIT 1").fetchone()
            assert json.loads(a_result[1])['status'] == 'ingested'
            db2,m2,s2=mount(b)
            try:
                assert ReferenceManager(db2).get_active(b.name) is None
                assert db2.execute("SELECT 1 FROM job_queue WHERE job_id=?", (a_result[0],)).fetchone() is None
                assert s2.scan()["queued"]==1
                wait_text(db2,other)
                assert db2.search_current_evidence("AMBERBETA",b.name)
                assert db2.execute("SELECT 1 FROM job_queue WHERE job_id=?", (a_result[0],)).fetchone() is None
                assert refs.get_active(a.name)["id"] == ref["id"]
                assert not db2.search_current_evidence("TURQUOISEGAMMA",b.name)
                assert first.read_text()=="Synthetic scope revised TURQUOISEGAMMA." and other.read_text()=="Synthetic scope record AMBERBETA."
            finally:
                s2.close()
                m2.stop()
                db2.close_all_connections()
        finally:
            scanner.close()
            m.stop()
            db.close_all_connections()

def test_discovery_excludes_separate_workspaces_internal_and_links(tmp_path):
    root=tmp_path/"root"
    root.mkdir()
    nested=root/"nested"
    nested.mkdir()
    (nested/".serapeum").mkdir()
    (nested/"private.txt").write_text("NOTAUTH")
    outside=tmp_path/"outside.txt"
    outside.write_text("NOTAUTH")
    try:
        (root/"linked.txt").symlink_to(outside)
    except OSError:
        # Windows hosted runner may prohibit symlinks; nested and outside
        # controls still run and actual symlink is tested when supported.
        pass
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
        db,m,s=mount(root)
        try:
            (root/".serapeum"/"hidden.txt").write_text("INTERNAL")
            result=s.scan()
            assert result["queued"]==0
            assert any("separate workspace" in x for x in result["blocked"])
            if (root/"linked.txt").is_symlink():
                assert any("Linked source" in x for x in result["blocked"])
            assert not statuses(db)
        finally:
            s.close()
            m.stop()
            db.close_all_connections()

def test_output_folders_keep_originals_and_never_feed_intake(tmp_path):
    original = tmp_path / "Issued.txt"
    original.write_bytes(b"ISSUED ONLY")
    old_working = tmp_path / "working"
    old_working.mkdir()
    old_draft = old_working / "Draft.txt"
    old_draft.write_bytes(b"KEEP EXISTING")
    folders = project_output_folders(tmp_path)
    assert folders["Working"] == old_working
    assert folders["Deliverables"] == tmp_path / "Deliverables"
    assert project_output_folders(tmp_path) == folders
    new_product = folders["Deliverables"] / "Reviewed.txt"
    new_product.write_bytes(b"OUTPUT ONLY")
    # Only the project-root output directories are reserved.
    nested = tmp_path / "Contract" / "Working"
    nested.mkdir(parents=True)
    nested_source = nested / "Client_Issued.txt"
    nested_source.write_bytes(b"CLIENT ISSUED")
    assert authorized_source(tmp_path, nested_source) == nested_source
    for file in (old_draft,new_product):
        with pytest.raises(ValueError,match="outputs"):
            authorized_source(tmp_path,file)
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
        db,m,s=mount(tmp_path)
        try:
            assert s.scan()["queued"]==2
            wait_text(db,nested_source)
            wait_text(db,original)
            result=db.execute("SELECT abs_path FROM documents WHERE project_id=?",(tmp_path.name,)).fetchall()
            assert {row[0] for row in result}=={str(original),str(nested_source)}
        finally:
            s.close()
            m.stop()
            db.close_all_connections()
    assert original.read_bytes()==b"ISSUED ONLY"
    assert old_draft.read_bytes()==b"KEEP EXISTING"


def test_output_name_collision_does_not_change_project(tmp_path):
    collision=tmp_path/"Deliverables"
    collision.write_bytes(b"keep untouched")
    with pytest.raises(ValueError,match="occupied or unsafe"):
        project_output_folders(tmp_path)
    assert collision.read_bytes()==b"keep untouched"
    assert not (tmp_path/"Working").exists()


def test_output_link_is_never_followed(tmp_path):
    project=tmp_path/"project"
    outside=tmp_path/"outside"
    project.mkdir()
    outside.mkdir()
    try:
        (project/"Working").symlink_to(outside,target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(ValueError,match="occupied or unsafe"):
        project_output_folders(project)
    assert list(outside.iterdir())==[]
    assert not (project/"Deliverables").exists()
