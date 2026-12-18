"""Local project backup/restore, preserving absolute source identity.

Only same-path recovery is supported here. Relocation requires a separate
migration because persisted source paths are part of evidence identity.
"""
from contextlib import closing
from datetime import datetime
from pathlib import Path, PurePosixPath
import json
import os
import shutil
import sqlite3
import tempfile

from src.application.services.project_intake import is_link
from src.infra.persistence.original_archive import sha256_file

MANIFEST="serapeum-backup.json"

def _snapshot(db_path, target):
    target.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(Path(db_path).as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise ValueError("Backup database integrity check failed")
        for row in dst.execute("PRAGMA foreign_key_check"):
            raise ValueError("Backup database has foreign key violations")

def _copy_verified(src, dst):
    if is_link(src):
        raise ValueError("Linked file not accepted: "+str(src))
    dst.parent.mkdir(parents=True,exist_ok=True)
    before=sha256_file(src)
    shutil.copy2(src,dst)
    if sha256_file(dst)!=before or sha256_file(src)!=before:
        raise ValueError("Source changed during backup: "+str(src))
    return before

def _manifest_path(base, name):
    p=PurePosixPath(name)
    if p.is_absolute() or not p.parts or any(x in (".","..") or ":" in x or "\\" in x for x in p.parts):
        raise ValueError("Unsafe backup entry")
    out=base.joinpath(*p.parts)
    if not out.resolve().is_relative_to(base.resolve()):
        raise ValueError("Backup entry escapes root")
    current=base
    for part in p.parts:
        current=current/part
        if current.exists() and is_link(current):
            raise ValueError("Linked backup entry")
    return out

def _read_manifest(backup):
    backup=Path(backup).resolve(strict=True)
    path=backup/MANIFEST
    if is_link(path):
        raise ValueError("Linked manifest")
    data=json.loads(path.read_text(encoding="utf-8"))
    if data.get("format")!="serapeum-project-backup-v1" or not isinstance(data.get("files"),dict):
        raise ValueError("Unsupported backup")
    if data.get("database") not in data["files"] or not data["database"].startswith(".serapeum/"):
        raise ValueError("Backup database missing")
    original=Path(data["original_root"])
    if not original.is_absolute():
        raise ValueError("Backup has invalid origin")
    return backup,data

def backup_origin(backup):
    return Path(_read_manifest(backup)[1]["original_root"])

def create_backup(root, db_path, destination_parent):
    root=Path(root).resolve(strict=True)
    db_path=Path(db_path).resolve(strict=True)
    parent=Path(destination_parent).resolve(strict=True)
    if parent.is_relative_to(root) or not parent.is_dir():
        raise ValueError("Choose a backup folder outside the active project")
    db_rel=db_path.relative_to(root).as_posix()
    if not db_rel.startswith(".serapeum/"):
        raise ValueError("Database is outside active project state")
    final=parent/(root.name+"-backup-"+datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    temp=Path(tempfile.mkdtemp(prefix=".serapeum-backup-",dir=parent))
    files,excluded={},[]
    try:
        for current,dirs,names in os.walk(root,followlinks=False):
            curr=Path(current)
            for name in dirs[:]:
                path=curr/name
                rel=path.relative_to(root)
                # State logs and caches are not engineering evidence; keep DB,
                # originals, configuration, and generated artifacts.
                if is_link(path) or (path!=root/".serapeum" and (path/".serapeum").exists()) or (rel.parts[0]==".serapeum" and (name in ("logs","cache") or name.startswith(".extract-"))):
                    excluded.append(rel.as_posix())
                    dirs.remove(name)
            for name in names:
                src=curr/name
                rel=src.relative_to(root).as_posix()
                if rel==db_rel or rel in (db_rel+"-wal",db_rel+"-shm") or rel==MANIFEST:
                    continue
                if is_link(src):
                    excluded.append(rel)
                    continue
                if rel.startswith(".serapeum/") and (name.endswith((".sqlite3-wal",".sqlite3-shm","-wal","-shm")) or name.startswith(".capture-")):
                    excluded.append(rel)
                    continue
                files[rel]=_copy_verified(src,temp/rel)
        _snapshot(db_path,temp/db_rel)
        files[db_rel]=sha256_file(temp/db_rel)
        data={"format":"serapeum-project-backup-v1","original_root":str(root),"database":db_rel,
              "files":files,"excluded":sorted(excluded)}
        (temp/MANIFEST).write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding="utf-8")
        validate_backup(temp)
        temp.rename(final)
        return final
    except Exception:
        shutil.rmtree(temp,ignore_errors=True)
        raise

def validate_backup(backup):
    base,data=_read_manifest(backup)
    for rel,digest in data["files"].items():
        file=_manifest_path(base,rel)
        if not file.is_file() or sha256_file(file)!=digest:
            raise ValueError("Missing or corrupted backup entry: "+rel)
    db=_manifest_path(base,data["database"])
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        if conn.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise ValueError("Corrupt database")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Backup database foreign key violations")
        # Each referenced original must have a matching archived digest.
        for digest,rel in conn.execute("SELECT sha256,archive_relpath FROM file_versions WHERE archive_relpath IS NOT NULL"):
            archive=(PurePosixPath(data["database"]).parent / PurePosixPath(rel)).as_posix()
            if data["files"].get(archive)!=digest:
                raise ValueError("Missing or inconsistent original archive: "+archive)
    return data

def restore_backup(backup,destination):
    base,data=_read_manifest(backup)
    destination=Path(os.path.abspath(destination))
    if os.path.normcase(str(destination))!=os.path.normcase(data["original_root"]):
        raise ValueError("Restore must use the original project path; relocation is not supported")
    if os.path.lexists(destination):
        raise ValueError("Restore destination already exists; nothing overwritten")
    validate_backup(base)
    parent=destination.parent.resolve(strict=True)
    temp=Path(tempfile.mkdtemp(prefix=".serapeum-restore-",dir=parent))
    try:
        for rel,digest in data["files"].items():
            if _copy_verified(_manifest_path(base,rel),_manifest_path(temp,rel))!=digest:
                raise ValueError("Backup changed during restore")
        if os.path.lexists(destination):
            raise ValueError("Restore destination became occupied")
        temp.rename(destination)
        return destination
    except Exception:
        shutil.rmtree(temp,ignore_errors=True)
        raise
