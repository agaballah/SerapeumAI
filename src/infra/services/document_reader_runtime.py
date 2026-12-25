"""Prepare a private read-only document-worker runtime once per app session.

A build-generated exact file manifest is used so no local configuration,
project data, caches or newly placed files can enter the disposable runtime.
No installed ACL modification or repeated whole-app copy per source.
"""
from __future__ import annotations
import atexit
import hashlib
import json
from pathlib import Path,PurePosixPath
import shutil
import tempfile
import threading

MANIFEST="document_reader_runtime_manifest.json"
SCHEMA="serapeum-document-runtime-v1"
MAX_FILES=50000
MAX_BYTES=4*1024**3
MAX_MANIFEST=16*1024**2
_PRIVATE={".serapeum",".git","__pycache__","working","deliverables","originals","models","logs","cache"}
_cache=None
_lock=threading.Lock()

def sha(path):
    with Path(path).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def safe_relative(name):
    if not isinstance(name,str) or not name or "\\" in name or ":" in name or "\x00" in name:return False
    p=PurePosixPath(name)
    if p.is_absolute() or str(p)!=name or any(x in ("",".","..") or x.casefold() in _PRIVATE for x in p.parts):return False
    if p.suffix.lower() in {".sqlite",".sqlite3",".db",".log",".gguf",".env"} or p.name.startswith("."):return False
    return name=="SerapeumAI.exe" or (len(p.parts)>1 and p.parts[0]=="_internal")

def checked_file(root,relative):
    root=Path(root).resolve();p=root
    for part in PurePosixPath(relative).parts:
        p=p/part;st=p.lstat()
        if p.is_symlink() or getattr(st,"st_file_attributes",0)&0x400:raise ValueError("Reader runtime contains a linked/reparse entry")
    if not p.is_file() or not p.resolve().is_relative_to(root):raise ValueError("Reader runtime member is not a regular file")
    return p

def build_manifest(root):
    root=Path(root).resolve();internal=root/"_internal"
    if not internal.is_dir() or internal.is_symlink():raise ValueError("Expected pristine onedir runtime")
    entries=[];total=0
    for p in [root/"SerapeumAI.exe",*sorted(internal.rglob("*"))]:
        rel=p.relative_to(root).as_posix()
        if p.is_symlink() or getattr(p.lstat(),"st_file_attributes",0)&0x400:raise ValueError("Linked build runtime entry")
        if p.is_dir():continue
        if not safe_relative(rel):raise ValueError("Unexpected private/unsupported build runtime member: "+rel)
        size=p.stat().st_size;total+=size
        if len(entries)>=MAX_FILES or total>MAX_BYTES:raise ValueError("Build reader runtime exceeds budget")
        entries.append({"path":rel,"bytes":size,"sha256":sha(p)})
    if not any(i["path"]=="SerapeumAI.exe" for i in entries) or not any(i["path"].startswith("_internal/") for i in entries):raise ValueError("Incomplete build runtime")
    manifest={"schema":SCHEMA,"entries":entries,"bytes":total}
    out=root/MANIFEST
    with out.open("x",encoding="utf-8") as stream:json.dump(manifest,stream,ensure_ascii=False,separators=(",",":"))
    return manifest

def _stage(root,dest):
    root=Path(root).resolve();dest=Path(dest)
    f=checked_file(root,MANIFEST)
    if f.stat().st_size>MAX_MANIFEST:raise ValueError("Runtime manifest budget exceeded")
    m=json.loads(f.read_text(encoding="utf-8"))
    if m.get("schema")!=SCHEMA or not isinstance(m.get("entries"),list) or not 1<=len(m["entries"])<=MAX_FILES:raise ValueError("Invalid runtime manifest")
    seen=set();total=0
    for e in m["entries"]:
        if set(e)!={"path","bytes","sha256"} or not safe_relative(e["path"]) or e["path"].casefold() in seen or type(e["bytes"]) is not int or e["bytes"]<0:
            raise ValueError("Invalid runtime member receipt")
        seen.add(e["path"].casefold());total+=e["bytes"]
        if total>MAX_BYTES:raise ValueError("Runtime staging budget exceeded")
        source=checked_file(root,e["path"])
        if source.stat().st_size!=e["bytes"]:raise ValueError("Runtime member size mismatch")
        target=dest.joinpath(*PurePosixPath(e["path"]).parts);target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(source,target)
        if sha(target)!=e["sha256"]:raise ValueError("Runtime member digest mismatch")
    if total!=m["bytes"] or "serapeumai.exe" not in seen or not any(p.startswith("_internal/") for p in seen):
        raise ValueError("Incomplete runtime manifest")
    return dest/"SerapeumAI.exe"

def staged_runtime(app_exe,internal):
    global _cache
    app_exe=Path(app_exe).resolve();internal=Path(internal).resolve()
    if app_exe.name!="SerapeumAI.exe" or internal!=app_exe.parent/"_internal":raise ValueError("Unexpected packaged document runtime layout")
    with _lock:
        if _cache is None:
            td=tempfile.TemporaryDirectory(prefix="serapeum-document-runtime-")
            base=Path(td.name);runtime=base/"runtime";runtime.mkdir()
            try:exe=_stage(app_exe.parent,runtime)
            except BaseException:td.cleanup();raise
            if sha(exe)!=sha(app_exe):td.cleanup();raise ValueError("Staged executable differs from running application")
            _cache=(td,app_exe,base,runtime,exe)
            atexit.register(td.cleanup)
        if _cache[1]!=app_exe:raise ValueError("Reader runtime cannot switch installed executable")
        return _cache[2:]
