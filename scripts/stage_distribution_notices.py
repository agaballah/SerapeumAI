"""Stage actual Python distribution notices selected from PyInstaller analysis.

Evidence about component identity and included notice bytes; not legal approval.
Do not infer that a wheel version, a notice, or a successful build clears
corresponding-source, native dependency or redistribution requirements.
"""
from __future__ import annotations
import argparse
import ast
import hashlib
from importlib import metadata
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sys

try:
    from .package_dependency_inventory import iter_toc
except ImportError:
    from package_dependency_inventory import iter_toc


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def safe_path(value):
    path = PurePosixPath(str(value).replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or not path.parts or ":" in path.parts[0]:
        raise ValueError(f"Unsafe notice path: {value}")
    return path


def name_key(text):
    return re.sub(r"[-_.]+", "-", text).casefold()


def notice_name(path):
    n = path.name.casefold()
    return n.startswith(("license", "licence", "copying", "notice", "copyright", "authors")) or path.as_posix() == "fpdf/data/color_profiles/sRGB2014.icc.LICENSE"


def rows_for(dist, target, scope):
    meta=dist.metadata
    name=meta.get("Name")
    if not name: raise ValueError("Distribution metadata missing name")
    version=dist.version
    folder=target/safe_path(scope)/safe_path(name_key(name)+"-"+version)
    folder.mkdir(parents=True, exist_ok=False)
    declared=list(meta.get_all("License-File",[]))
    files=[]
    for path in dist.files or ():
        try: relative=safe_path(path)
        except ValueError: continue
        # Some packages bundle nested dependency licenses and authors in the wheel.
        if notice_name(relative) or any(part.casefold() in ("licenses","license","licences") for part in relative.parts[:-1]) or (relative.name=="METADATA" and relative.parent.name.endswith(".dist-info")):
            source=Path(dist.locate_file(path))
            if not source.is_file() or source.is_symlink(): continue
            if source.stat().st_size>8*1024*1024: raise ValueError(f"Notice too large: {relative}")
            dst=folder.joinpath(*relative.parts)
            dst.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,dst)
            files.append({"path":relative.as_posix(),"sha256":sha(dst),"bytes":dst.stat().st_size})
    copied={row["path"].casefold() for row in files}
    missing=[x for x in declared if not any(p.endswith("/"+str(safe_path(x)).casefold()) or p==str(safe_path(x)).casefold() for p in copied)]
    actual_notices=[f for f in files if not f["path"].endswith("/METADATA")]
    return {"scope":scope,"name":name,"version":version,
            "license_expression":meta.get("License-Expression"),"license":meta.get("License"),
            "license_classifiers":[x for x in meta.get_all("Classifier",[]) if x.startswith("License ::")],
            "declared_license_files":declared,"files":sorted(files,key=lambda r:r["path"]),
            "unmatched_declared":missing,"notice_missing":not bool(actual_notices)}


def stage(build, app, output, receipt_path, *, builder=None, sidecar=None, python_root=None):
    if output.exists(): raise ValueError("Notices destination must be new")
    output.mkdir(parents=True)
    builder=list(metadata.distributions() if builder is None else builder)
    by_file={}
    for d in builder:
        for f in d.files or ():
            by_file.setdefault(str(Path(d.locate_file(f)).absolute()).casefold(),[]).append(d)
    toc_files=sorted(build.rglob("Analysis-*.toc"))
    if not toc_files: raise ValueError("Missing PyInstaller TOC")
    selected={}
    unmapped=set()
    for toc in toc_files:
        for _,source,kind in iter_toc(ast.literal_eval(toc.read_text(encoding="utf-8"))):
            p=Path(source).absolute()
            for d in by_file.get(str(p).casefold(),[]):
                key=(name_key(d.metadata["Name"]),d.version)
                selected.setdefault(key,(d,set()))[1].add(kind)
            if str(p).casefold() not in by_file and "site-packages" in str(p).casefold():
                unmapped.add(p.name)
    # The bootloader itself is linked into the executable even if no module is listed.
    for d in builder:
        if name_key(d.metadata["Name"])=="pyinstaller":
            selected.setdefault(("pyinstaller",d.version),(d,set()))[1].add("BOOTLOADER")
    rows=[]
    for _,(d,kinds) in sorted(selected.items()):
        r=rows_for(d,output,"frozen-app")
        r["analysis_kinds"]=sorted(kinds)
        rows.append(r)
    if sidecar is None:
        sidecar=metadata.distributions(path=[str(app/"native_readers"/"ifc"/"packages")])
    for d in sorted(sidecar,key=lambda x:name_key(x.metadata.get("Name",""))):
        rows.append(rows_for(d,output,"ifc-sidecar"))
    # IfcOpenShell 0.8.5 wheel has no embedded license files; the build
    # separately includes the exact pinned upstream core notices. Verify
    # their bytes instead of pretending the wheel supplied them.
    ifc_core_hashes={
        "COPYING":"1b3782ccad7b8614100cda30d3faf42fc39f2e97932908c543005053b654ca68",
        "COPYING.LESSER":"e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118"}
    for r in rows:
        if r["scope"]!="ifc-sidecar" or name_key(r["name"])!="ifcopenshell" or r["version"]!="0.8.5":
            continue
        upstream=[]
        for filename,digest in ifc_core_hashes.items():
            rel=Path("third_party")/"IfcOpenShell-0.8.5"/filename
            source=app/rel
            if source.is_file() and sha(source)==digest:
                upstream.append({"path":rel.as_posix(),"sha256":digest,"bytes":source.stat().st_size})
        r["verified_separate_core_notices"]=upstream
        if len(upstream)==len(ifc_core_hashes):
            r["notice_missing"]=False
        r["corresponding_source_status"]="OPEN"
    # Exact installed CPython's bundled license (includes vendor notices),
    # independent of the builder's wheel metadata.
    python_root=Path(sys.base_prefix) if python_root is None else python_root
    python_notice=python_root/"LICENSE.txt"
    python_receipt=None
    if python_notice.is_file():
        dst=output/"CPython-LICENSE.txt"
        shutil.copyfile(python_notice,dst)
        python_receipt={"path":dst.name,"sha256":sha(dst),"bytes":dst.stat().st_size}
    result={"scope":"Observed Python package notice bytes, not distribution clearance",
        "python_notice":python_receipt,"unmapped_analysis_inputs":sorted(unmapped),
        "distributions":rows,"missing_notice_or_declaration":[
            {"scope":r["scope"],"name":r["name"],"version":r["version"],"notice_missing":r["notice_missing"],
             "unmatched_declared":r["unmatched_declared"]} for r in rows if r["notice_missing"] or r["unmatched_declared"]],
        "open":["Native binary corresponding source and link provenance",
                "Microsoft redistribution eligibility", "Exact dependency lock and any license-specific obligations"]}
    receipt_path.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("build","app","output","receipt"):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    result=stage(args.build,args.app,args.output,args.receipt)
    print("Observed distributions:",len(result["distributions"]),
          "unresolved notices:",len(result["missing_notice_or_declaration"]),
          "unmapped analysis inputs:",len(result["unmapped_analysis_inputs"]))
