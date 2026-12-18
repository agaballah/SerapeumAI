"""App-owned IFC reader entry point: parse an archived copy, never the project DB."""
import json
import sys
from dataclasses import asdict
from pathlib import Path
from src.engine.extractors.ifc_extractor import IFCExtractor

def main():
    if len(sys.argv)!=3:
        return 2
    source,output=map(Path,sys.argv[1:])
    if not source.is_file() or source.stat().st_size>256*1024*1024:
        return 3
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
