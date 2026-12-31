"""Local project backup/restore, preserving absolute source identity.

Only same-path recovery is supported here. Relocation requires a separate
migration because persisted source paths are part of evidence identity.
"""
from contextlib import closing
from datetime import datetime
from pathlib import Path, PurePosixPath
import json
import os
import re
import stat
import sys
import shutil
import sqlite3
import tempfile

from src.application.services.project_intake import is_link
from src.infra.persistence.original_archive import sha256_file, relative_path, fingerprint
from src.infra.persistence.windows_paths import io_path

MANIFEST="serapeum-backup.json"
MAX_MANIFEST_BYTES=16*1024*1024
MAX_ENTRIES=100_000
_RESERVED=re.compile(r"^(?:con|prn|aux|nul|conin\$|conout\$|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)",re.I)
_INVALID_CHARS=frozenset('<>:"|?*\\')
_SIDECARS=("-wal","-shm","-journal")

def _strict_object(pairs):
    data={}
    for key,value in pairs:
        if key in data:raise ValueError("Duplicate backup manifest key")
        data[key]=value
    return data

def _parts(name):
    if not isinstance(name,str) or not name or len(name)>32767:
        raise ValueError("Invalid backup member name")
    parts=name.split("/")
    if any(not x or x in (".","..") or x[-1:] in (" ",".") or _RESERVED.match(x)
           or any(c in _INVALID_CHARS or ord(c)<32 for c in x) for x in parts):
        raise ValueError("Unsafe or noncanonical backup entry")
    return parts

def _entry_index(files):
    if not isinstance(files,dict) or not 1<=len(files)<=MAX_ENTRIES:raise ValueError("Backup entry count outside limit")
    paths=set();dirs=set();dir_names={}
    for name,digest in files.items():
        parts=_parts(name)
        keys=tuple(x.casefold() for x in parts)
        if keys==(MANIFEST.casefold(),) or keys[-1].endswith(_SIDECARS) and keys[0]==".serapeum":
            raise ValueError("Backup manifest contains its own manifest or unsafe database sidecar")
        if not isinstance(digest,str) or not re.fullmatch(r"[0-9a-f]{64}",digest):raise ValueError("Invalid backup entry digest")
        if keys in paths or keys in dirs:raise ValueError("Colliding backup entries")
        paths.add(keys)
        for depth in range(1,len(keys)):
            prefix=keys[:depth];spelling=tuple(parts[:depth])
            if prefix in paths or prefix in dir_names and dir_names[prefix]!=spelling:raise ValueError("Colliding backup paths")
            dirs.add(prefix);dir_names[prefix]=spelling

def _regular(path,*,reject_hardlinks=True,max_bytes=None):
    info=os.lstat(io_path(path))
    if is_link(path) or not stat.S_ISREG(info.st_mode) or reject_hardlinks and info.st_nlink!=1:
        raise ValueError("Linked or nonregular backup file")
    if max_bytes is not None and info.st_size>max_bytes:raise ValueError("Backup manifest exceeds size limit")
    return info

def _absolute_key(value):
    if not isinstance(value,str) or not Path(value).is_absolute() or any(ord(c)<32 for c in value):
        raise ValueError("Backup has invalid origin")
    if value.startswith((chr(92)*2+"?"+chr(92),chr(92)*2+"."+chr(92))):raise ValueError("Device path not accepted")
    return os.path.normcase(os.path.abspath(value))


def _publish_new_directory(source,destination):
    # Windows os.rename is non-replacing. Linux renameat2 is used only for
    # development/local tests so a concurrently created empty directory cannot
    # be replaced by POSIX rename. Never fall back to an overwriting rename.
    if os.name=="nt":
        source.rename(destination);return
    if sys.platform.startswith("linux"):
        import ctypes
        try:rename=ctypes.CDLL(None,use_errno=True).renameat2
        except AttributeError as exc:raise ValueError("Atomic non-replacing restore unavailable") from exc
        rename.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint)
        rename.restype=ctypes.c_int
        if rename(-100,os.fsencode(source),-100,os.fsencode(destination),1)!=0:
            err=ctypes.get_errno();raise OSError(err,"Atomic non-replacing backup/restore failed")
        return
    raise ValueError("Atomic non-replacing restore is unavailable on this platform")

def _snapshot(db_path, target):
    target.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(Path(db_path).as_uri()+"?mode=ro",uri=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise ValueError("Backup database integrity check failed")
        for row in dst.execute("PRAGMA foreign_key_check"):
            raise ValueError("Backup database has foreign key violations")

def _copy_verified(src, dst, *, expected_sha=None):
    before=_regular(src)
    dst.parent.mkdir(parents=True,exist_ok=True)
    digest=sha256_file(src)
    if expected_sha is not None and digest!=expected_sha:raise ValueError("Backup entry digest differs")
    # Both destination and its ancestors are parent-owned staging paths.
    shutil.copy2(src,dst)
    after=_regular(src)
    if fingerprint(before)!=fingerprint(after) or sha256_file(dst)!=digest or sha256_file(src)!=digest:
        raise ValueError("Source changed during backup or restore")
    return digest

def _manifest_path(base, name):
    parts=_parts(name)
    current=base
    # Check existing components with lstat BEFORE following any path, so a
    # declared junction/symlink (including broken links) cannot redirect I/O.
    for idx,part in enumerate(parts):
        current=current/part
        try:info=os.lstat(io_path(current))
        except FileNotFoundError:continue
        if is_link(current):raise ValueError("Linked backup entry")
        if idx<len(parts)-1 and not stat.S_ISDIR(info.st_mode):raise ValueError("Backup entry parent is not a directory")
        if idx==len(parts)-1 and (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1):raise ValueError("Linked or nonregular backup entry")
    return current

def _read_manifest(backup):
    candidate=Path(os.path.abspath(backup))
    if is_link(candidate) or not candidate.is_dir():raise ValueError("Backup folder must be a real directory")
    backup=candidate.resolve(strict=True)
    path=backup/MANIFEST
    before=_regular(path,max_bytes=MAX_MANIFEST_BYTES)
    with open(io_path(path),"rb") as stream:
        raw=stream.read(MAX_MANIFEST_BYTES+1)
    if len(raw)>MAX_MANIFEST_BYTES or fingerprint(before)!=fingerprint(_regular(path,max_bytes=MAX_MANIFEST_BYTES)):
        raise ValueError("Backup manifest changed or exceeds size limit")
    try:data=json.loads(raw.decode("utf-8"),object_pairs_hook=_strict_object)
    except (UnicodeError,ValueError) as exc:raise ValueError("Invalid backup manifest: "+str(exc)) from exc
    if not isinstance(data,dict) or data.get("format")!="serapeum-project-backup-v1":
        raise ValueError("Unsupported backup")
    _entry_index(data.get("files"))
    db=data.get("database")
    if not isinstance(db,str) or db not in data["files"] or len(_parts(db))!=2 or _parts(db)[0]!=".serapeum":
        raise ValueError("Backup database missing")
    _absolute_key(data.get("original_root"))
    excluded=data.get("excluded",[])
    if not isinstance(excluded,list) or len(excluded)>MAX_ENTRIES or any(not isinstance(x,str) for x in excluded):raise ValueError("Invalid backup exclusion register")
    return backup,data

def _validate_manifest_files(base,data):
    for rel,digest in data["files"].items():
        file=_manifest_path(base,rel)
        before=_regular(file)
        if sha256_file(file)!=digest or fingerprint(before)!=fingerprint(_regular(file)):
            raise ValueError("Missing, changed or corrupted backup entry")

def _validate_database(db,data):
    # Validate an isolated copy or parent-created private staging database,
    # not a live untrusted folder with attacker-supplied SQLite sidecars.
    before=_regular(db)
    for suffix in _SIDECARS:
        if os.path.lexists(io_path(str(db)+suffix)):raise ValueError("Untrusted database sidecar present")
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1",uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA query_only=ON")
        if conn.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise ValueError("Corrupt database")
        if conn.execute("PRAGMA foreign_key_check").fetchone():raise ValueError("Backup database foreign key violations")
        from src.infra.persistence.native_payload_codec import verify_compact_rows
        verify_compact_rows(conn)
        projects=conn.execute("SELECT project_id,root FROM projects LIMIT 2").fetchall()
        if len(projects)!=1 or not projects[0][0] or _absolute_key(projects[0][1])!=_absolute_key(data["original_root"]):
            raise ValueError("Backup recorded origin does not match its project database")
        pid=projects[0][0]
        for table in ("documents","file_registry"):
            if conn.execute(f"SELECT 1 FROM {table} WHERE project_id IS NULL OR project_id<>? LIMIT 1",(pid,)).fetchone():
                raise ValueError("Backup database contains a different project")
        for digest,rel,path in conn.execute("SELECT sha256,archive_relpath,source_path FROM file_versions"):
            if not isinstance(path,str) or not Path(_absolute_key(path)).is_relative_to(Path(_absolute_key(data["original_root"]))):
                raise ValueError("Backup source path outside the recorded project")
            if rel is not None:
                expected=relative_path(digest)
                if rel.replace("\\","/")!=expected:raise ValueError("Backup original archive path differs from source digest")
                archive=(PurePosixPath(data["database"]).parent / expected).as_posix()
                if data["files"].get(archive)!=digest:raise ValueError("Missing or inconsistent original archive")
    if fingerprint(before)!=fingerprint(_regular(db)) or sha256_file(db)!=data["files"][data["database"]]:
        raise ValueError("Backup database bytes changed during validation")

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
                if is_link(src) or not stat.S_ISREG(os.lstat(io_path(src)).st_mode):
                    excluded.append(rel)
                    continue
                if rel.startswith(".serapeum/") and (name.casefold().endswith(_SIDECARS) or name.startswith(".capture-")):
                    excluded.append(rel)
                    continue
                if len(files)>=MAX_ENTRIES-1:raise ValueError("Backup entry count outside limit")
                _parts(rel)
                files[rel]=_copy_verified(src,temp/rel)
        _snapshot(db_path,temp/db_rel)
        files[db_rel]=sha256_file(temp/db_rel)
        data={"format":"serapeum-project-backup-v1","original_root":str(root),"database":db_rel,
              "files":files,"excluded":sorted(excluded)}
        (temp/MANIFEST).write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding="utf-8")
        checked,receipt=_read_manifest(temp)
        _validate_manifest_files(checked,receipt)
        _validate_database(_manifest_path(checked,receipt["database"]),receipt)
        _publish_new_directory(temp,final)
        return final
    except Exception:
        shutil.rmtree(temp,ignore_errors=True)
        raise

def validate_backup(backup):
    base,data=_read_manifest(backup)
    # Do not open the database in its untrusted backup directory. Refuse
    # unlisted sidecars and inspect only the verified standalone snapshot.
    source=_manifest_path(base,data["database"])
    for suffix in _SIDECARS:
        if os.path.lexists(io_path(str(source)+suffix)):raise ValueError("Unlisted database sidecar in backup")
    with tempfile.TemporaryDirectory(prefix="serapeum-backup-check-") as scratch:
        db=Path(scratch)/source.name
        _copy_verified(source,db,expected_sha=data["files"][data["database"]])
        _validate_database(db,data)
    _validate_manifest_files(base,data)
    return data

def restore_backup(backup,destination):
    base,data=_read_manifest(backup)
    destination=Path(os.path.abspath(destination))
    if os.path.normcase(str(destination))!=os.path.normcase(data["original_root"]):
        raise ValueError("Restore must use the original project path; relocation is not supported")
    if os.path.lexists(destination):
        raise ValueError("Restore destination already exists; nothing overwritten")
    source_db=_manifest_path(base,data["database"])
    for suffix in _SIDECARS:
        if os.path.lexists(io_path(str(source_db)+suffix)):raise ValueError("Unlisted database sidecar in backup")
    parent=destination.parent.resolve(strict=True)
    if _absolute_key(str(parent))!=_absolute_key(str(destination.parent)):
        raise ValueError("Restore parent changed or is redirected")
    # Preflight the declared files without reading document bodies. Require
    # enough space for the full private staging copy and a modest reserve.
    required=sum(_regular(_manifest_path(base,rel)).st_size for rel in data["files"])
    if required+64*1024**2>shutil.disk_usage(parent).free:
        raise ValueError("Insufficient disk space for complete verified restore")
    temp=Path(tempfile.mkdtemp(prefix=".serapeum-restore-",dir=parent))
    try:
        db_rel=data["database"]
        _copy_verified(source_db,_manifest_path(temp,db_rel),expected_sha=data["files"][db_rel])
        # Reject a forged origin/scope before copying other project content.
        _validate_database(_manifest_path(temp,db_rel),data)
        for rel,digest in data["files"].items():
            if rel!=db_rel:_copy_verified(_manifest_path(base,rel),_manifest_path(temp,rel),expected_sha=digest)
        if os.path.lexists(destination):
            raise ValueError("Restore destination became occupied")
        _publish_new_directory(temp,destination)
        return destination
    except Exception:
        shutil.rmtree(temp,ignore_errors=True)
        raise
