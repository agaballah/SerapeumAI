"""App-owned IFC reader entry point: parse an archived copy, never the project DB."""
import json
import hashlib
import sys
from dataclasses import asdict
from pathlib import Path
from src.engine.extractors.ifc_extractor import IFCExtractor

def main():
    if len(sys.argv) not in (3,5) or len(sys.argv)==5 and sys.argv[3]!="--rvt-materials":
        return 2
    source,output=map(Path,sys.argv[1:3])
    if not source.is_file() or source.stat().st_size>256*1024*1024:
        return 3
    if len(sys.argv)==5:
        limit=int(sys.argv[4])
        if not 0<=limit<=50000:return 3
        from src.engine.extractors.rvt_derivative_material_evidence import capture_associations
        with source.open("rb") as f:digest=hashlib.file_digest(f,"sha256").hexdigest()
        rows=capture_associations(source,set(),limit)
        with source.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=digest:return 3
        encoded=json.dumps({"source_sha256":digest,"rows":rows},ensure_ascii=False,allow_nan=False).encode("utf-8")
        if len(encoded)>128*1024*1024:return 5
        with output.open("xb") as stream:stream.write(encoded)
        return 0
    result=IFCExtractor()._extract_in_process(str(source))
    if len(result.records)>100_000:
        return 4
    encoded=json.dumps(asdict(result),ensure_ascii=False,allow_nan=False,default=str).encode("utf-8")
    if len(encoded)>128*1024*1024:
        return 5
    with output.open("xb") as stream:
        stream.write(encoded)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
