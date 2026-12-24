"""Assemble a candidate source archive from exact manifest inputs (build-time only).
No release, license acceptance, or upload. Missing/corrupt source files fail closed.
"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import zipfile
import urllib.request
import tempfile
import shutil
import time
import sys
import http.client
import urllib.error
from urllib.parse import urlparse
from concurrent.futures import ThreadPoolExecutor

def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def checked_relative(name):
    p=PurePosixPath(name)
    if not p.parts or p.is_absolute() or ".." in p.parts or ":" in name or "\\" in name:
        raise ValueError(f"Unsafe path {name!r}")
    return Path(*p.parts)

def _restore_input_once(row,cache):
    """Restore one immutable source, cleaning partial data on every failure."""
    p=cache/checked_relative(row["path"])
    if p.exists():
        return
    url=row["url"]
    parsed=urlparse(url)
    if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError(f"Unexpected source origin: {url}")
    p.parent.mkdir(parents=True,exist_ok=True)
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=p.parent,prefix=".source-",delete=False) as f:
            temp=Path(f.name)
            count=0
            with urllib.request.urlopen(url,timeout=90) as response:
                if urlparse(response.geturl()).scheme!="https":
                    raise ValueError("Unexpected non-HTTPS source redirect")
                while chunk:=response.read(1024*1024):
                    count+=len(chunk)
                    if count>row["bytes"]:raise ValueError("Source exceeds manifest size")
                    f.write(chunk)
        if temp.stat().st_size!=row["bytes"] or sha(temp)!=row["sha256"]:
            raise ValueError(f"Restored source mismatch: {row['path']}")
        temp.replace(p)
    finally:
        if temp is not None and temp.exists():temp.unlink()


def restore_input(row,cache):
    """Retry only transient transport failures, never integrity or origin failures."""
    for attempt in range(1,4):
        try:
            return _restore_input_once(row,cache)
        except (TimeoutError, ConnectionError, http.client.IncompleteRead, urllib.error.URLError) as error:
            if isinstance(error,urllib.error.HTTPError):
                transient=error.code in (408,502,503,504)
            elif isinstance(error,urllib.error.URLError):
                transient=isinstance(error.reason,(TimeoutError,ConnectionError))
            else:
                transient=True
            if not transient:
                raise RuntimeError(f"Source transport rejected: {row['path']}") from error
            if attempt==3:
                raise RuntimeError(f"Source transport failed after 3 attempts: {row['path']}") from error
            print(f"Transient source transport failure ({attempt}/3): {row['path']}; retrying exact input",file=sys.stderr)
            time.sleep(attempt*2)


def build(manifest,cache,output,*,download_missing=False):
    data=json.loads(manifest.read_text(encoding="utf-8"))
    rows=data["archives"]
    if not rows or len({r["path"] for r in rows})!=len(rows):
        raise ValueError("Empty or duplicate archive manifest")
    if output.exists(): raise FileExistsError(output)
    if download_missing:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda row:restore_input(row,cache),rows))
    for row in rows:
        p=cache/checked_relative(row["path"])
        if not p.is_file() or p.is_symlink() or p.stat().st_size!=row["bytes"] or sha(p)!=row["sha256"]:
            raise ValueError(f"Source archive missing or mismatched: {row['path']}")
    def member(name):
        # Fixed metadata makes rebuilds of identical source inputs deterministic.
        info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
        info.compress_type=zipfile.ZIP_STORED
        info.create_system=3
        info.external_attr=0o100644<<16
        return info
    with zipfile.ZipFile(output,"x",compression=zipfile.ZIP_STORED,allowZip64=True) as archive:
        archive.writestr(member("SOURCE_MANIFEST.json"),manifest.read_bytes())
        archive.writestr(member("README.txt"),"Internal candidate source bundle. Review SOURCE_MANIFEST.json for exact supplier sources, scope, open items and status. Not approved for delivery or distribution.\n")
        for row in rows:
            with archive.open(member(row["path"]),"w",force_zip64=True) as dst,(cache/checked_relative(row["path"])).open("rb") as src:
                shutil.copyfileobj(src,dst,1024*1024)
    # Read back every member's exact bytes, no assumption based on zip success.
    with zipfile.ZipFile(output) as archive:
        for row in rows:
            with archive.open(row["path"]) as f:
                if hashlib.file_digest(f,"sha256").hexdigest()!=row["sha256"]:
                    raise ValueError(f"ZIP member mismatch: {row['path']}")
    return {"source_archive_count":len(rows),"source_bytes":sum(r["bytes"] for r in rows),"bundle_bytes":output.stat().st_size,"bundle_sha256":sha(output),"status":data["status"]}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for v in ("manifest","cache","output"):p.add_argument(v,type=Path)
    p.add_argument("--download-missing",action="store_true",help="Developer/build environment only; reconstruct source cache from manifest")
    args=p.parse_args()
    print(json.dumps(build(args.manifest,args.cache,args.output,download_missing=args.download_missing),indent=2))
