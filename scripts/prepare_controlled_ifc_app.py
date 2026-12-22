"""Pin a disposable source-built app checkout to its qualified IFC reader.
Run in the candidate CI checkout only. Do not merge the resulting source patch
or alter the default production reader version.
"""
import argparse
import re
from pathlib import Path
try:
    from .stage_controlled_ifc_package import verify_parity
except ImportError:
    from stage_controlled_ifc_package import verify_parity

def prepare(engine, parity):
    proof=verify_parity(parity)
    version=proof["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:[a-zA-Z0-9.+-]{0,30})?",version):
        raise ValueError("Unexpected source build version")
    original=engine.read_bytes()
    old=b'get("ifc_reader_version") != "0.8.5"'
    if original.count(old)!=1:raise ValueError("Expected exact incumbent reader version guard")
    patched=original.replace(old,('get("ifc_reader_version") != "'+version+'"').encode(),1)
    compile(patched,str(engine),"exec")
    engine.write_bytes(patched)
    return version

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("parity",type=Path)
    p.add_argument("--engine",type=Path,default=Path("src/engine/extractors/ifc_extractor.py"))
    args=p.parse_args()
    print("Pinned isolated source-built candidate reader:",prepare(args.engine,args.parity))
