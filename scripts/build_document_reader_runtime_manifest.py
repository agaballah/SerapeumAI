"""Emit exact reader runtime manifest from pristine packaged app output."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.infra.services.document_reader_runtime import build_manifest

if __name__=="__main__":
    if len(sys.argv)!=2:raise SystemExit("Usage: build_document_reader_runtime_manifest.py PACKAGE_ROOT")
    result=build_manifest(Path(sys.argv[1]))
    print("Document reader runtime manifest:",len(result["entries"]),"files",result["bytes"],"bytes")
