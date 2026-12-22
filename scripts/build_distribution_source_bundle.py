"""Assemble a candidate source archive from exact manifest inputs (build-time only).
No release, license acceptance, or upload. Missing/corrupt source files fail closed.
"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import zipfile

def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def checked_relative(name):
    p=PurePosixPath(name)
    if not p.parts or p.is_absolute() or ".." in p.parts or ":" in name or "\\" in name:
        raise ValueError(f"Unsafe path {name!r}")
    return Path(*p.parts)

def build(manifest,cache,output):
    data=json.loads(manifest.read_text(encoding="utf-8"))
    rows=data["archives"]
    if not rows or len({r["path"] for r in rows})!=len(rows):
        raise ValueError("Empty or duplicate archive manifest")
    if output.exists(): raise FileExistsError(output)
    for row in rows:
        p=cache/checked_relative(row["path"])
        if not p.is_file() or p.is_symlink() or p.stat().st_size!=row["bytes"] or sha(p)!=row["sha256"]:
            raise ValueError(f"Source archive missing or mismatched: {row['path']}")
    with zipfile.ZipFile(output,"x",compression=zipfile.ZIP_STORED,allowZip64=True) as archive:
        archive.writestr("SOURCE_MANIFEST.json",manifest.read_bytes())
        archive.writestr("README.txt","Internal candidate source bundle. Review SOURCE_MANIFEST.json for exact supplier sources, scope, open items and status. Not approved for delivery or distribution.\n")
        for row in rows:
            archive.write(cache/checked_relative(row["path"]),row["path"])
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
    args=p.parse_args()
    print(json.dumps(build(args.manifest,args.cache,args.output),indent=2))
