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
from pathlib import Path, PurePosixPath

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
    # Require every prior file to match, then remove only the explicit list.
    for f,_ in pending:f.unlink()
    return {"scope":"Separate modern Windows 10/11 distribution candidate; hosted/clean offline proof pending",
            "removed_system_copies":[r for _,r in pending],
            "retained":"VCRUNTIME/MSVCP and all other native app dependencies unaffected",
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
