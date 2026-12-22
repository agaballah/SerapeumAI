"""Stage only exact, previously used internal runtime/model assets; no downloads."""
import argparse
import shutil
import sys
from pathlib import Path
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.infra.services.managed_runtime import (
    RUNTIME_ZIP_SHA,RUNTIME_PINS,MODEL_NAME,MODEL_SHA,LICENSE_PINS,_sha,verify_payload,
)


def stage(runtime_zip,model,llama_license,model_license,dest):
    runtime_zip,model,llama_license,model_license,dest=map(Path,(runtime_zip,model,llama_license,model_license,dest))
    if dest.exists():
        raise ValueError("Choose an absent staging directory.")
    for path,digest in ((runtime_zip,RUNTIME_ZIP_SHA),(model,MODEL_SHA),
                        (llama_license,LICENSE_PINS["llama-LICENSE"]),(model_license,LICENSE_PINS["qwen-LICENSE"])):
        if not path.is_file() or _sha(path)!=digest:
            raise ValueError("Pinned source asset missing or altered: "+path.name)
    dest.mkdir(parents=True)
    try:
        with zipfile.ZipFile(runtime_zip) as archive:
            for name in RUNTIME_PINS:
                members=[x for x in archive.infolist() if x.filename==name]
                if len(members)!=1:
                    raise ValueError("Exact runtime member missing or duplicated: "+name)
                with archive.open(members[0]) as source,(dest/name).open("xb") as output:
                    shutil.copyfileobj(source,output)
        shutil.copy2(model,dest/MODEL_NAME)
        shutil.copy2(llama_license,dest/"llama-LICENSE")
        shutil.copy2(model_license,dest/"qwen-LICENSE")
        verify_payload(dest)
        return dest
    except Exception:
        shutil.rmtree(dest)
        raise


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("runtime_zip","model","llama_license","model_license","dest"):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    result=stage(args.runtime_zip,args.model,args.llama_license,args.model_license,args.dest)
    print(f"Matched pinned runtime/model and source licenses: {result.name}; internal candidate only.")
