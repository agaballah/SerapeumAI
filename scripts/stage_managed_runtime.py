"""Stage only exact, previously used internal runtime/model assets; no downloads."""
import argparse
import os
import shutil
import sys
from pathlib import Path
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.infra.services.managed_runtime import (
    RUNTIME_ZIP_SHA,RUNTIME_PINS,MODEL_NAME,MODEL_SHA,LICENSE_PINS,SELECTED_MODEL_NAME,model_profile,_sha,verify_payload,VULKAN_ZIP_SHA,VULKAN_BACKEND_PINS,VULKAN_NOTICE_PINS,
)


def stage(runtime_zip,model,llama_license,model_license,dest,*,profile="legacy",quantization_notice=None,link_model=False,vulkan_notices=None):
    runtime_zip,model,llama_license,model_license,dest=map(Path,(runtime_zip,model,llama_license,model_license,dest))
    if dest.exists():
        raise ValueError("Choose an absent staging directory.")
    if profile=="legacy":
        selected={"name":MODEL_NAME,"sha":MODEL_SHA,"notices":LICENSE_PINS}
    elif profile=="qwen35-9b":
        selected=model_profile(SELECTED_MODEL_NAME)
    else:
        raise ValueError("Unknown offline kit profile.")
    notices={"llama-LICENSE":llama_license,"qwen-LICENSE":model_license}
    if "quantization-README.md" in selected["notices"]:
        if quantization_notice is None:raise ValueError("Exact quantization notice is required.")
        notices["quantization-README.md"]=Path(quantization_notice)
    elif quantization_notice is not None:
        raise ValueError("Unexpected notice for legacy profile.")
    runtime_pins=dict(RUNTIME_PINS)
    runtime_zip_sha=RUNTIME_ZIP_SHA
    notice_pins=dict(selected["notices"])
    if vulkan_notices is not None:
        if profile!="qwen35-9b":raise ValueError("Vulkan is qualified for the exact selected model only.")
        source=Path(vulkan_notices)
        if {p.name for p in source.iterdir() if p.is_file()}!=set(VULKAN_NOTICE_PINS):
            raise ValueError("Exact Vulkan notice inventory required.")
        notices.update({name:source/name for name in VULKAN_NOTICE_PINS})
        notice_pins.update(VULKAN_NOTICE_PINS)
        runtime_pins.update(VULKAN_BACKEND_PINS)
        runtime_zip_sha=VULKAN_ZIP_SHA
    assets=[(runtime_zip,runtime_zip_sha),(model,selected["sha"])]+[(path,notice_pins[name]) for name,path in notices.items()]
    for path,digest in assets:
        if not path.is_file() or _sha(path)!=digest:
            raise ValueError("Pinned source asset missing or altered: "+path.name)
    dest.mkdir(parents=True)
    try:
        with zipfile.ZipFile(runtime_zip) as archive:
            for name in runtime_pins:
                members=[x for x in archive.infolist() if x.filename==name]
                if len(members)!=1:
                    raise ValueError("Exact runtime member missing or duplicated: "+name)
                with archive.open(members[0]) as source,(dest/name).open("xb") as output:
                    shutil.copyfileobj(source,output)
        if link_model:
            # Build-only same-volume hard link avoids a second multi-GB copy.
            # Fail explicitly if linking is unavailable; do not silently copy.
            os.link(model,dest/selected["name"])
        else:
            shutil.copy2(model,dest/selected["name"])
        for name,path in notices.items():shutil.copy2(path,dest/name)
        verify_payload(dest)
        return dest
    except Exception:
        shutil.rmtree(dest)
        raise


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for name in ("runtime_zip","model","llama_license","model_license","dest"):
        parser.add_argument(name,type=Path)
    parser.add_argument("--profile",choices=("legacy","qwen35-9b"),default="legacy")
    parser.add_argument("--quantization-notice",type=Path)
    parser.add_argument("--vulkan-notices",type=Path,help="Exact qualified Vulkan notice inventory")
    parser.add_argument("--link-model",action="store_true",help="Build-only exact same-volume model hard link")
    args=parser.parse_args()
    result=stage(args.runtime_zip,args.model,args.llama_license,args.model_license,args.dest,profile=args.profile,quantization_notice=args.quantization_notice,link_model=args.link_model,vulkan_notices=args.vulkan_notices)
    print(f"Matched pinned runtime/model and source licenses: {result.name}; internal candidate only.")
