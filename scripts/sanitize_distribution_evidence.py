"""Copy only small report/screenshot evidence, never runtime/model archives.

Used only by the internal distribution CI, including containment of the one
known previous evidence artifact. Do not include installer bytes in Actions.
"""
import argparse, hashlib, json, shutil, zipfile
from pathlib import Path, PurePosixPath

MAX_BYTES=25*1024*1024
SUFFIXES={".json",".txt",".png",".csv",".md",".log",".yml",".yaml",".rst",".html",".xml"}
NAMES=("license","licence","copying","notice","copyright","authors","readme")
# Complete source graph packets retain literal original STEP statements. The
# distribution artifact may contain independent summary/receipt only, never
# the whole authored source corpus or raw reader output.
RAW_SOURCE_OUTPUTS={"installed-ifc-raw.json","source-build.json","baseline.json"}

def safe_name(name):
    p=PurePosixPath(name)
    if p.is_absolute() or not p.parts or ".." in p.parts or ":" in name or "\\" in name:
        raise ValueError(f"Unsafe evidence path: {name!r}")
    return p

def eligible(path,size):
    n=path.name.casefold()
    return n not in RAW_SOURCE_OUTPUTS and not any(part.startswith(".") for part in path.parts) and size<=MAX_BYTES and (path.suffix.casefold() in SUFFIXES or n.startswith(NAMES)) and not any(
        n.endswith(ext) for ext in (".exe",".dll",".pyd",".gguf",".zip",".whl",".7z",".tar",".gz",".zst",".crate")
    )

def copy_evidence(source,dest,expected_zip_sha=None):
    dest.mkdir(parents=True,exist_ok=False)
    accepted=[];omitted=[]
    def copy(name,size,opener):
        p=safe_name(name)
        if not eligible(p,size):
            omitted.append({"path":name,"bytes":size});return
        target=dest.joinpath(*p.parts)
        if target.exists():raise ValueError(f"Duplicate evidence path: {name}")
        target.parent.mkdir(parents=True,exist_ok=True)
        with opener() as src,target.open("xb") as dst:shutil.copyfileobj(src,dst)
        if target.stat().st_size!=size:raise ValueError(f"Evidence size changed: {name}")
        with target.open("rb") as f:h=hashlib.file_digest(f,"sha256").hexdigest()
        accepted.append({"path":name,"bytes":size,"sha256":h})
    if source.is_file():
        if not expected_zip_sha:raise ValueError("Previous ZIP requires exact SHA")
        with source.open("rb") as f:h=hashlib.file_digest(f,"sha256").hexdigest()
        if h!=expected_zip_sha:raise ValueError("Previous artifact digest mismatch")
        with zipfile.ZipFile(source) as z:
            for row in z.infolist():
                if not row.is_dir():copy(row.filename,row.file_size,lambda r=row:z.open(r))
    else:
        for file in sorted(source.rglob("*")):
            if file.is_symlink():raise ValueError("Unexpected evidence symlink")
            if file.is_file():copy(file.relative_to(source).as_posix(),file.stat().st_size,lambda f=file:f.open("rb"))
    receipt={"scope":"Report and screenshot evidence only; no installer/model binary","accepted":accepted,"omitted":omitted}
    (dest/"evidence-filter-receipt.json").write_text(json.dumps(receipt,indent=2)+"\n",encoding="utf-8")
    print(f"Safe evidence files: {len(accepted)}; omitted: {len(omitted)}")
    return receipt

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("source",type=Path);p.add_argument("dest",type=Path);p.add_argument("--expected-zip-sha")
    args=p.parse_args();copy_evidence(args.source,args.dest,args.expected_zip_sha)
