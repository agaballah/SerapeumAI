"""Named local backup, integrity validation and restart hold tests."""
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from unittest.mock import patch

import pytest
from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.jobs.manager import JobManager
from src.application.services.project_backup import create_backup, restore_backup, validate_backup
from src.infra.persistence.database_manager import DatabaseManager
from src.tests.test_model_independent_sync import create_manager, completed, until

def test_project_backup_restore_and_corrupt_backup_block(tmp_path):
    root=tmp_path/"job"
    root.mkdir()
    parent=tmp_path/"backups"
    parent.mkdir()
    original=root/"scope.txt"
    original.write_text("RECOVERYMARKER scope.")
    db=DatabaseManager(str(root/".serapeum"),project_id=root.name)
    db.upsert_project(project_id=root.name,name=root.name,root=str(root))
    manager=create_manager(db)
    manager.project_id=root.name
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
        try:
            manager.start()
            manager.submit(IngestFileJob("first",root.name,str(original)))
            until(lambda:completed(db,0) if db.search_current_evidence("RECOVERYMARKER",root.name) else None)
            manager.stop(cancel_incomplete=False)
            name=db.db_path
            count=db.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]
            backup=create_backup(root,name,parent)
            data=validate_backup(backup)
            assert data["files"]["scope.txt"]==hashlib.sha256(original.read_bytes()).hexdigest()
            with pytest.raises(ValueError,match="already exists"):
                restore_backup(backup,root)
            with pytest.raises(ValueError,match="original project path"):
                restore_backup(backup,tmp_path/"wrong")
            assert original.read_text()=="RECOVERYMARKER scope."
            db.close_all_connections()
            def displace():
                try:
                    root.rename(tmp_path/"displaced")
                    return True
                except PermissionError:
                    return False
            until(displace,20)
            restore_backup(backup,root)
            restored=DatabaseManager(str(root/".serapeum"),project_id=root.name)
            try:
                assert restored.search_current_evidence("RECOVERYMARKER",root.name)
                assert restored.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]==count
                assert restored.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            finally:
                restored.close_all_connections()
            assert original.read_text()=="RECOVERYMARKER scope."
            (backup/"scope.txt").write_text("CORRUPT")
            with pytest.raises(ValueError,match="corrupted"):
                validate_backup(backup)
            assert original.read_text()=="RECOVERYMARKER scope."
        finally:
            manager.stop(cancel_incomplete=False)
            db.close_all_connections()

def test_interrupted_running_job_is_held_not_replayed(tmp_path):
    root=tmp_path/"job"
    root.mkdir()
    file=root/"scope.txt"
    file.write_text("NOT PROCESSED")
    db=DatabaseManager(str(root/".serapeum"),project_id=root.name)
    db.upsert_project(project_id=root.name,name=root.name,root=str(root))
    manager=create_manager(db)
    manager.project_id=root.name
    manager.submit(IngestFileJob("interrupted",root.name,str(file)))
    db.execute("UPDATE job_queue SET status='RUNNING' WHERE job_id='interrupted'")
    db.commit()
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
        try:
            manager.start()
            row=db.execute("SELECT status,error_text FROM job_queue WHERE job_id='interrupted'").fetchone()
            assert row[0]=="CANCELLED" and "Interrupted" in row[1]
            assert not db.execute("SELECT 1 FROM file_versions").fetchone()
            manager.stop(cancel_incomplete=False)
            manager.start()
            assert db.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]==1
        finally:
            manager.stop(cancel_incomplete=False)
            db.close_all_connections()
