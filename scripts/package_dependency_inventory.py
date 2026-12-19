"""Produce evidence from the exact ZIP, not a legal redistribution clearance."""
from __future__ import annotations
import argparse
import ast
import hashlib
from email.parser import BytesParser
from email.policy import compat32
from importlib import metadata
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile


def digest(stream):
    return hashlib.file_digest(stream,"sha256").hexdigest()


def iter_toc(node):
    if not isinstance(node,(tuple,list)):return
    if len(node)==3 and all(isinstance(part,str) for part in node):
        dest,source,kind=node
        if kind in {"PYMODULE","EXTENSION","BINARY","DATA","ZIPFILE","PYZ","PYSOURCE"}:
            yield dest,source,kind
    for part in node:
        if isinstance(part,(tuple,list)):yield from iter_toc(part)


def inventory(path,build,commit):
    with path.open("rb") as fn:sha=digest(fn)
    with ZipFile(path) as z:
        entries=[i for i in z.infolist() if not i.is_dir()]
        names=[PurePosixPath(i.filename.replace("\\","/")) for i in entries]
        if not entries or any(n.is_absolute() or ".." in n.parts or ":" in n.parts[0] for n in names):
            raise ValueError("Unsafe or empty package member inventory")
        if len({str(n).casefold() for n in names})!=len(names):
            raise ValueError("Duplicate case-insensitive package paths")
        prohibited=[str(n) for n in names if any(s.casefold() in {".serapeum","project_data"} for s in n.parts)
                    or n.suffix.casefold() in {".gguf",".ggml",".safetensors",".sqlite3",".sqlite",".db-wal",".db-shm"}]
        if prohibited:raise ValueError("Package contains local project state/model artifacts: "+str(prohibited))
        root="SerapeumAI_Portable"
        notices=[root+"/"+n for n in ("LICENSE","NOTICE","THIRD_PARTY_NOTICES.md")]
        for document in notices:
            if not z.read(document).strip():raise ValueError("Missing notice contents: "+document)
        with z.open(root+"/SerapeumAI.exe") as exe:exe_hash=digest(exe)
        def member_receipt(info,name):
            with z.open(info) as binary:
                return {"path":str(name),"bytes":info.file_size,"sha256":digest(binary)}
        native=[member_receipt(i,n) for i,n in zip(entries,names)
                if n.suffix.casefold() in {".exe",".dll",".pyd"}]
        notice_files=[member_receipt(i,n) for i,n in zip(entries,names)
                      if n.name.casefold().startswith(("license","licence","copying","notice","third_party_notices"))]
        by_notice={item["path"]:item for item in notice_files}
        by_path={str(n):i for i,n in zip(entries,names)}
        packaged_distributions=[]
        for info,name in zip(entries,names):
            if name.name!="METADATA" or not name.parent.name.casefold().endswith(".dist-info"):
                continue
            # Read actual wheel metadata in the archive, including app-local runtimes
            # copied outside the PyInstaller TOC. Build-environment metadata is separate.
            if info.file_size>4*1024*1024:
                raise ValueError("Packaged distribution metadata too large: "+str(name))
            with z.open(info) as stream:
                meta=BytesParser(policy=compat32).parsebytes(stream.read(),headersonly=True)
            declared=meta.get_all("License-File",[])
            siblings=[p for p in by_notice if PurePosixPath(p).is_relative_to(name.parent)]
            missing=[]
            for item in declared:
                relative=PurePosixPath(item)
                if relative.is_absolute() or ".." in relative.parts or not relative.parts or ":" in relative.parts[0]:
                    missing.append(item)
                    continue
                matches=[name.parent/base/relative for base in ("licenses",".")
                         if str(name.parent/base/relative) in by_path]
                if not matches:
                    missing.append(item)
                for candidate in matches:
                    path_key=str(candidate)
                    if path_key not in by_notice:
                        by_notice[path_key]=member_receipt(by_path[path_key],candidate)
                    if path_key not in siblings:
                        siblings.append(path_key)
            prefix=PurePosixPath(root,"native_readers")
            companion=name.parts[len(prefix.parts)] if name.is_relative_to(prefix) and len(name.parts)>len(prefix.parts)+1 else None
            packaged_distributions.append({"name":meta.get("Name"),"version":meta.get("Version"),
                "metadata":member_receipt(info,name),"companion":companion,
                "declared_expression":meta.get("License-Expression"),"declared_license_files":declared,
                "notice_paths":sorted(siblings),"unmatched_declared_license_files":missing})
        notice_files=sorted(by_notice.values(),key=lambda x:x["path"])
        physically_named=[item["path"] for item in notice_files]
    distributions=[];by_file={}
    for dist in metadata.distributions():
        m=dist.metadata;name=m.get("Name")
        if not name:continue
        row={"name":name,"version":dist.version,"declared_expression":m.get("License-Expression"),
             "declared_classifiers":[v for v in m.get_all("Classifier",[]) if v.startswith("License ::")],
             "license_files":m.get_all("License-File",[])}
        distributions.append(row)
        for f in dist.files or ():
            by_file.setdefault(str(Path(dist.locate_file(f)).absolute()).casefold(),set()).add(name)
    observed={};unmapped=set();toc_files=sorted(build.rglob("Analysis-*.toc"))
    if not toc_files:raise ValueError("PyInstaller analysis inputs unavailable")
    for toc in toc_files:
        for dest,source,kind in iter_toc(ast.literal_eval(toc.read_text(encoding="utf-8"))):
            src=Path(source)
            owner=by_file.get(str(src.absolute()).casefold(),())
            for name in owner:observed.setdefault(name,set()).add(kind)
            if not owner and "site-packages" in str(src).casefold():unmapped.add(src.name)
    for item in distributions:item["observed_analysis_kinds"]=sorted(observed.get(item["name"],()))
    return {"scope":"Build analysis and exact archive members only; not a completed legal SBOM.",
            "commit":commit,"archive_sha256":sha,"executable_sha256":exe_hash,"member_count":len(entries),
            "toolchain_analysis_files":[x.name for x in toc_files],"native_members":native,
            "notice_members":physically_named,"notice_files":notice_files,
            "packaged_distributions":sorted(packaged_distributions,key=lambda x:x["metadata"]["path"]),"build_distributions":sorted(distributions,key=lambda x:x["name"].casefold()),
            "unmapped_site_package_names":sorted(unmapped),"review_required":True}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("archive",type=Path);parser.add_argument("--build-dir",required=True,type=Path)
    parser.add_argument("--commit",required=True);parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    out=inventory(args.archive,args.build_dir,args.commit)
    args.output.write_text(json.dumps(out,ensure_ascii=True,indent=2)+"\n",encoding="utf-8")
    print("Package dependency evidence:",out["member_count"],"members;",len(out["native_members"]),"native members;",len(out["build_distributions"]),"build distributions; redistribution review open.")


if __name__=="__main__":main()
