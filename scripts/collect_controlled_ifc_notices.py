"""Collect exact root source notices from the six already hash-verified build trees."""
import argparse
from pathlib import Path
import shutil
import hashlib
import json

FAMILIES=("ifc","boost","eigen","zstd","mvd","simple_spf")

def collect(roots, output):
    if output.exists(): raise ValueError("Expected fresh notice directory")
    receipt=[]
    for name in FAMILIES:
        root=roots[name];target=output/name
        files=[p for p in root.iterdir() if p.is_file() and not p.is_symlink() and p.name.casefold().startswith(("license","licence","copying","notice","copyright","authors"))]
        if not files:raise ValueError(f"Missing source notices: {name}")
        target.mkdir(parents=True)
        for p in sorted(files):
            dst=target/p.name;shutil.copy2(p,dst)
            receipt.append({"path":dst.relative_to(output).as_posix(),"sha256":hashlib.sha256(dst.read_bytes()).hexdigest(),"bytes":dst.stat().st_size})
    return receipt

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("output",type=Path)
    for name in FAMILIES:p.add_argument("--"+name,required=True,type=Path)
    args=p.parse_args()
    print(json.dumps(collect({name:getattr(args,name) for name in FAMILIES},args.output),indent=2))
