"""Distribution-candidate staging only.

Microsoft documents that Windows 10/11 load the system Universal CRT even when an
app-local UCRT is present. Avoid distributing unmatched system/SDK copies from
the prior package in a separately scoped modern-Windows candidate. Preserve
VC runtime DLLs and the original successful portable package.
No changes are made on the engineer's machine. Requires subsequent installed
and offline tests; no older-Windows support claim or release permission.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path, PurePosixPath

def _reconcile_worker_manifest(app,pending):
    # The portable builder freezes the worker manifest BEFORE the deliberate
    # removal of the unmatched OS DLL copies. Reuse every original retained
    # entry, never rescan or admit newly placed files into the trust manifest.
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from src.infra.services.document_reader_runtime import MANIFEST,SCHEMA,safe_relative,MAX_MANIFEST,MAX_FILES,MAX_BYTES
    path=app/MANIFEST
    if not path.exists():
        raise ValueError("Missing pre-removal document-reader manifest")
    if not path.is_file() or path.is_symlink() or path.stat().st_size>MAX_MANIFEST:
        raise ValueError("Invalid pre-removal document-reader manifest")
    manifest=json.loads(path.read_text(encoding="utf-8"))
    entries=manifest.get("entries")
    if manifest.get("schema")!=SCHEMA or not isinstance(entries,list) or not 1<=len(entries)<=MAX_FILES:
        raise ValueError("Invalid pre-removal document-reader manifest")
    expected={f.relative_to(app).as_posix():r for f,r in pending}
    seen=set();removed=set();retained=[];total=0
    for e in entries:
        if (set(e)!={"path","bytes","sha256"} or not safe_relative(e["path"])
            or e["path"].casefold() in seen or type(e["bytes"]) is not int or e["bytes"]<0):
            raise ValueError("Invalid pre-removal document-reader manifest entry")
        seen.add(e["path"].casefold());total+=e["bytes"]
        if e["path"] in expected:
            r=expected[e["path"]]
            if e["sha256"]!=r["sha256"] or e["bytes"]!=r["bytes"]:
                raise ValueError("Worker manifest system copy identity changed")
            removed.add(e["path"])
        else:
            retained.append(e)
    if (total!=manifest.get("bytes") or total>MAX_BYTES or removed!=set(expected)
        or not any(e["path"]=="SerapeumAI.exe" for e in retained)
        or not any(e["path"].startswith("_internal/") for e in retained)):
        raise ValueError("Worker manifest does not match exact system copies")
    result={**manifest,"entries":retained,"bytes":sum(e["bytes"] for e in retained)}
    return path,result


def stage(app,receipt):
    data=json.loads(receipt.read_text(encoding="utf-8"))
    rows=data["sdk_runtime_members"]
    if len({r["path"] for r in rows})!=len(rows) or not rows:
        raise ValueError("Missing or duplicate Windows system DLL inputs")
    pending=[]
    for r in rows:
        path=PurePosixPath(r["path"])
        if len(path.parts)!=3 or path.parts[:2]!=("SerapeumAI_Portable","_internal"):
            raise ValueError(f"Unexpected path: {path}")
        name=path.name.casefold()
        if not(name.startswith("api-ms-win-") and name.endswith(".dll") or name=="ucrtbase.dll"):
            raise ValueError(f"Not app-local system UCRT/API-set: {name}")
        f=app/"_internal"/path.name
        if not f.is_file() or f.is_symlink():
            raise ValueError(f"Missing or unexpected symlink: {path}")
        with f.open("rb") as stream:h=hashlib.file_digest(stream,"sha256").hexdigest()
        if h!=r["sha256"] or f.stat().st_size!=r["bytes"]:
            raise ValueError(f"System/runtime byte identity changed: {path}")
        pending.append((f,r))
    # Require every prior file and frozen-manifest removal to match before
    # changing staging output. The app is never built or run by this script.
    update=_reconcile_worker_manifest(app,pending)
    for f,_ in pending:f.unlink()
    path,manifest=update
    temp=path.with_suffix(".staging")
    with temp.open("x",encoding="utf-8") as stream:
        json.dump(manifest,stream,ensure_ascii=False,separators=(",",":"))
    temp.replace(path)
    return {"scope":"Separate modern Windows 10/11 distribution candidate; hosted/clean offline proof pending",
            "removed_system_copies":[r for _,r in pending],
            "retained":"VCRUNTIME/MSVCP and all other native app dependencies unaffected",
            "document_worker_manifest_entries":len(manifest["entries"]),
            "reason":"System UCRT/API-set OS dependencies, exact prior copies not matched to examined redist roots",
            "reference":"https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment",
            "legal_clearance":"OPEN"}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("app","receipt","output"):p.add_argument(k,type=Path)
    args=p.parse_args()
    result=stage(args.app,args.receipt)
    args.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print("Removed exact system copies:",len(result["removed_system_copies"]))
