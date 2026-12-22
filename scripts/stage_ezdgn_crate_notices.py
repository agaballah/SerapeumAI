"""Build-time/staging only: verified license texts from the exact ezdgn Cargo lock.
Conservative full lock population includes dependencies not necessarily linked.
Never downloads or installs anything from a user's running application.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def verify_path(value):
    p=PurePosixPath(value)
    if p.is_absolute() or ".." in p.parts or ":" in value or "\\" in value or not p.parts:
        raise ValueError(f"Unexpected path: {value}")
    return p


def stage(receipt, cache, output, *, download_missing=False):
    data=json.loads(receipt.read_text(encoding="utf-8"))
    if output.exists():
        raise ValueError("Expected fresh notice destination")
    rows=data["sources"]
    if not rows or len({(r["name"],r["version"]) for r in rows})!=len(rows):
        raise ValueError("Missing or duplicate crate inputs")
    cache.mkdir(parents=True,exist_ok=True)
    def one(row):
        n,v=row["name"],row["version"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]+",n) or not re.fullmatch(r"[0-9A-Za-z.+-]+",v):
            raise ValueError("Invalid crate identity")
        archive=cache/f"{n}-{v}.crate"
        expected_url=f"https://static.crates.io/crates/{n}/{archive.name}"
        if row["url"]!=expected_url:
            raise ValueError("Unexpected crate origin")
        if not archive.exists():
            if not download_missing:
                raise FileNotFoundError(archive)
            with urllib.request.urlopen(expected_url,timeout=45) as response, archive.open("xb") as f:
                while chunk:=response.read(1024*1024):
                    f.write(chunk)
        if digest(archive)!=row["sha256"] or archive.stat().st_size!=row["bytes"]:
            raise ValueError(f"Crate source mismatch: {archive.name}")
        if row["status"]!="SOURCE_HASH_MATCH" or not row["notices"]:
            raise ValueError(f"Unresolved notice: {archive.name}")
        files=[]
        with tarfile.open(archive,"r:gz") as t:
            for spec in row["notices"]:
                rel=verify_path(spec["path"])
                member=t.getmember(f"{n}-{v}/{rel.as_posix()}")
                if not member.isfile() or member.size!=spec["bytes"]:
                    raise ValueError(f"Unexpected notice member: {member.name}")
                b=t.extractfile(member).read()
                if hashlib.sha256(b).hexdigest()!=spec["sha256"]:
                    raise ValueError(f"Notice hash mismatch: {member.name}")
                dst=output/f"{n}-{v}"/Path(*rel.parts)
                dst.parent.mkdir(parents=True,exist_ok=True)
                dst.write_bytes(b)
                files.append({"path":dst.relative_to(output).as_posix(),"sha256":digest(dst),"bytes":len(b)})
        return files
    with ThreadPoolExecutor(max_workers=4) as pool:
        files=[f for result in pool.map(one,rows) for f in result]
    result={"scope":"Conservative full exact Cargo lock notices; no claim all crates linked",
            "cargo_lock_sha256":data["cargo_lock_sha256"],"crate_count":len(rows),"notices":files}
    (output/"receipt.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("receipt","cache","output"):
        parser.add_argument(name,type=Path)
    parser.add_argument("--download-missing",action="store_true")
    args=parser.parse_args()
    result=stage(args.receipt,args.cache,args.output,download_missing=args.download_missing)
    print("Crates:",result["crate_count"],"verified license paths:",len(result["notices"]))
