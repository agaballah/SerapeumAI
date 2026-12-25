"""Bundle a private non-frozen Python runtime for the pinned IFC reader.

Run only in the Windows build environment, using the already selected CPython
distribution. No runtime installation, PATH lookup or dependency downloads in
the engineer's app.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

def main():
    if sys.platform != "win32":
        raise RuntimeError("Windows portable reader build required")
    root=Path(__file__).resolve().parents[1]
    dest=root/"dist"/"SerapeumAI_Portable"/"native_readers"/"ifc"
    if dest.exists():
        raise RuntimeError("Expected fresh build output")
    dest.mkdir(parents=True)
    base=Path(sys.base_prefix)
    shutil.copy2(base/"python.exe",dest/"python.exe")
    for f in base.glob("*.dll"):
        shutil.copy2(f,dest/f.name)
    for name in ("LICENSE.txt","NEWS.txt"):
        if (base/name).is_file():
            shutil.copy2(base/name,dest/name)
    shutil.copytree(base/"DLLs",dest/"DLLs")
    shutil.copytree(base/"Lib",dest/"Lib",ignore=shutil.ignore_patterns(
        "site-packages","__pycache__","test","tests","idlelib","ensurepip","tkinter","turtledemo"))
    # The private _pth is an allowlist: no system/site/user/project imports.
    tag=f"python{sys.version_info.major}{sys.version_info.minor}"
    (dest/(tag+"._pth")).write_text(".\nLib\nDLLs\npackages\nimport site\n",encoding="utf-8")
    lock=os.environ.get("SERAPEUM_IFC_HASH_LOCK")
    source=os.environ.get("SERAPEUM_IFC_SOURCE_PACKAGE")
    if source:
        if not lock or Path(lock).read_bytes()!=(root/"packaging"/"distribution-ifc-source-win-py312.lock").read_bytes():
            raise RuntimeError("Controlled IFC source build requires the exact non-incumbent dependency lock")
        for env in ("SERAPEUM_IFC_SOURCE_PARITY","SERAPEUM_IFC_SOURCE_NATIVE_INVENTORY","SERAPEUM_IFC_SOURCE_INPUTS","SERAPEUM_IFC_SOURCE_NOTICES"):
            if not os.environ.get(env):raise RuntimeError(f"Missing source build evidence: {env}")
    if lock:
        subprocess.run([sys.executable,"-m","pip","install","--only-binary=:all:","--require-hashes","--target",str(dest/"packages"),"-r",lock],check=True)
    else:
        subprocess.run([sys.executable,"-m","pip","install","--only-binary=:all:","--target",str(dest/"packages"),"ifcopenshell==0.8.5"],check=True)
    source_version=None
    if source:
        from scripts.stage_controlled_ifc_package import stage
        result=stage(Path(source),Path(os.environ["SERAPEUM_IFC_SOURCE_PARITY"]),
                     Path(os.environ["SERAPEUM_IFC_SOURCE_NATIVE_INVENTORY"]),Path(os.environ["SERAPEUM_IFC_SOURCE_INPUTS"]),
                     root/"packaging"/"ifc-controlled-source-inputs.json",Path(os.environ["SERAPEUM_IFC_SOURCE_NOTICES"]),
                     dest/"packages",dest.parents[1]/"third_party"/"IfcOpenShell-e1c61d7")
        source_version=result["reader_version"]
    for path in ("src/engine/extractors/base.py","src/engine/extractors/ifc_extractor.py","src/engine/extractors/rvt_derivative_material_evidence.py"):
        target=dest/path
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(root/path,target)
    shutil.copy2(root/"scripts"/"read_ifc.py",dest/"read_ifc.py")
    if source_version:
        subprocess.run([str(dest/"python.exe"),"-I","-c",
            "import sys, ifcopenshell, ifcopenshell.util.element; assert ifcopenshell.version == sys.argv[1]; from src.engine.extractors.ifc_extractor import IFCExtractor; from src.engine.extractors.rvt_derivative_material_evidence import capture_associations; print('ISOLATED_IFC_SOURCE_RUNTIME_READY', ifcopenshell.version)",source_version],cwd=dest,check=True)
    else:
        subprocess.run([str(dest/"python.exe"),"-I","-c",
            "import ifcopenshell, ifcopenshell.util.element; assert ifcopenshell.version == '0.8.5'; from src.engine.extractors.ifc_extractor import IFCExtractor; from src.engine.extractors.rvt_derivative_material_evidence import capture_associations; print('ISOLATED_IFC_RUNTIME_READY', ifcopenshell.version)"],cwd=dest,check=True)

if __name__=="__main__":
    main()
