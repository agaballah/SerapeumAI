"""Build-only reproducible staging of the already qualified RVT/RFA and MPP helpers.

No app installer, no runtime network downloads, and no public artifact delivery.
Stage runtime binaries with notices; separately retain exact corresponding sources.
"""
from __future__ import annotations
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import urllib.request
import zipfile
import tomllib

from stage_ezdgn_crate_notices import stage as stage_crates

ROOT=Path(__file__).resolve().parents[1]

def digest(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def safe_path(name):
    p=PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or "\\" in name or ":" in name or not p.parts:
        raise ValueError("Unsafe archive member: "+name)
    return p

def fetch(spec,cache):
    name=spec["filename"]
    if Path(name).name!=name or not spec["url"].startswith("https://"):
        raise ValueError("Unexpected pinned input")
    target=cache/name
    if not target.exists():
        partial=target.with_suffix(target.suffix+".part")
        try:
            count=0
            with urllib.request.urlopen(spec["url"],timeout=120) as response,partial.open("xb") as f:
                while chunk:=response.read(1024*1024):
                    count+=len(chunk)
                    if count>spec["bytes"]:raise ValueError("Pinned input exceeds declared size: "+name)
                    f.write(chunk)
            if count!=spec["bytes"] or digest(partial)!=spec["sha256"]:
                raise ValueError("Pinned input differs: "+name)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    if target.stat().st_size!=spec["bytes"] or digest(target)!=spec["sha256"]:
        raise ValueError("Cached input differs: "+name)
    return target

def write_member(z,name,dest,expected=None):
    member=z.getinfo(name)
    p=safe_path(name)
    if member.is_dir() or stat.S_ISLNK(member.external_attr>>16) or member.file_size>32*1024*1024:
        raise ValueError("Unexpected archive member: "+name)
    data=z.read(member)
    if expected and (len(data)!=expected["bytes"] or hashlib.sha256(data).hexdigest()!=expected["sha256"]):
        raise ValueError("Publisher file mismatch: "+name)
    out=dest/Path(*p.parts)
    out.parent.mkdir(parents=True,exist_ok=True)
    out.write_bytes(data)

def run(argv,**kwargs):
    subprocess.run([str(x) for x in argv],check=True,**kwargs)

def manifest(path):
    return [{"path":p.relative_to(path).as_posix(),"sha256":digest(p),"bytes":p.stat().st_size}
            for p in sorted(path.rglob("*")) if p.is_file()]

def verify_rvt_candidate_sources(wheel, tag_lock, receipt, version, expected_count):
    """Require exact official Windows wheel SBOM, tagged lock and admitted notice source identities."""
    data=json.loads(receipt.read_text(encoding="utf-8"))
    if digest(tag_lock)!=data["cargo_lock_sha256"]:
        raise ValueError("RVT tagged Cargo lock differs from source receipt")
    lock=tomllib.loads(tag_lock.read_text(encoding="utf-8"))
    lock_sources={(x["name"],x["version"]):x.get("checksum") for x in lock["package"] if x.get("source","").startswith("registry+")}
    prefix=f"rvt-{version}.dist-info/"
    with zipfile.ZipFile(wheel) as z:
        sboms=[n for n in z.namelist() if n.startswith(prefix+"sboms/") and n.endswith(".cyclonedx.json")]
        if len(sboms)!=1 or not {prefix+"licenses/LICENSE",prefix+"licenses/NOTICE"}<=set(z.namelist()):
            raise ValueError("RVT exact wheel SBOM/license/notice absent")
        sbom=json.loads(z.read(sboms[0]))
    items={}
    for component in sbom["components"]:
        if not component.get("bom-ref","").startswith("registry+"):continue
        key=(component["name"],component["version"])
        if key in items:raise ValueError("Duplicate RVT registry component")
        hashes=[h["content"] for h in component.get("hashes",[]) if h.get("alg")=="SHA-256"]
        if len(hashes)!=1 or lock_sources.get(key)!=hashes[0] or not component.get("licenses"):
            raise ValueError("RVT wheel component/tagged-lock source mismatch")
        items[key]=(hashes[0],component["licenses"])
    rows=data["sources"]
    expected={(x["name"],x["version"]):(x["sha256"],x["licenses"]) for x in rows}
    if len(rows)!=expected_count or len(expected)!=expected_count or items!=expected or any(not x.get("notices") or x.get("status")!="SOURCE_HASH_MATCH" for x in rows):
        raise ValueError("RVT wheel SBOM/notice population differs")
    return len(items)


def stage(destination,source_bundle,receipt,cache):
    if os.name!="nt":raise RuntimeError("This staging recipe is for Windows AMD64")
    destination=destination.resolve();cache=cache.resolve()
    cache.mkdir(parents=True,exist_ok=True)
    spec=json.loads((ROOT/"packaging/native-reader-distribution-inputs.json").read_text())
    r,m=spec["rvt"],spec["mpp"]
    rvt_dest=destination/"serapeum-rvt-reader";mpp_dest=destination/"mpp"
    for p in (rvt_dest,mpp_dest,source_bundle,receipt):
        if p.exists():raise ValueError("Refuse to overwrite staging output: "+str(p))
    destination.mkdir(parents=True,exist_ok=True)
    inputs=[r["wheel"],r["source"],r["publisher_tag_lock"],m["release"],m["sparsebitset_license"],m["apache_license"],m["jdk"],m["jdk_source"]]
    inputs+=[a for row in m["maven_artifacts"] for a in row["artifacts"].values()]
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:list(pool.map(lambda row:fetch(row,cache),inputs))
    crate_receipt=ROOT/"packaging/rvt-crate-source-receipt.json"
    verify_rvt_candidate_sources(cache/r["wheel"]["filename"],cache/r["publisher_tag_lock"]["filename"],crate_receipt,r["version"],r["crate_count"])
    # Isolate the RVT builder from application or GUI fixture dependencies.
    venv=cache/"rvt-venv"
    if venv.exists():raise ValueError("Use a fresh build-only cache")
    run([sys.executable,"-m","venv",venv])
    py=venv/"Scripts/python.exe"
    selected={"altgraph","packaging","pefile","pyinstaller","pyinstaller-hooks-contrib","pywin32-ctypes","setuptools"}
    lock=cache/"rvt-builder.lock"
    lines=[line for line in (ROOT/"packaging/distribution-build-win-py312.lock").read_text().splitlines()
           if line.split("==",1)[0] in selected]
    if len(lines)!=len(selected):raise ValueError("RVT build lock incomplete")
    lock.write_text("\n".join(lines)+"\n",encoding="utf-8")
    run([py,"-m","pip","install","--only-binary=:all:","--require-hashes","-r",lock])
    run([py,"-m","pip","install","--no-index","--no-deps",cache/r["wheel"]["filename"]])
    run([py,"-m","pip","check"])
    run([py,"-c",f"import rvt; assert rvt.__version__=={r['version']!r}"])
    run([py,"-m","PyInstaller","--noconfirm","--onedir","--collect-all","rvt","--copy-metadata","rvt",
         "--name","serapeum-rvt-reader","--distpath",destination,"--workpath",cache/"rvt-build",
         "--specpath",cache/"rvt-spec",ROOT/"scripts/native_readers/rvt_reader.py"],cwd=ROOT)
    if not (rvt_dest/"serapeum-rvt-reader.exe").is_file():raise ValueError("RVT helper absent")
    notices=rvt_dest/"notices"
    with zipfile.ZipFile(cache/r["wheel"]["filename"]) as z:
        for n in z.namelist():
            if n.startswith(f"rvt-{r['version']}.dist-info/licenses/") or n.startswith(f"rvt-{r['version']}.dist-info/sboms/"):
                write_member(z,n,notices)
    crate_cache=cache/"rvt-crates"
    crate_result=stage_crates(crate_receipt,crate_cache,notices/"cargo",download_missing=True)
    if crate_result["crate_count"]!=r["crate_count"]:raise ValueError("RVT Cargo notices incomplete")
    shutil.copyfile(Path(sys.base_prefix)/"LICENSE.txt",notices/"Python-LICENSE.txt")
    # Explicit builder notices (including PyInstaller bootloader exception).
    for dist in (venv/"Lib/site-packages").glob("*.dist-info"):
        for file in dist.rglob("*"):
            if file.is_file() and re.match(r"(?i)^(license|copying|notice)([._ -]|$)",file.name):
                target=notices/"builder"/dist.name/file.relative_to(dist)
                target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(file,target)
    # Pinned JDK input, not a machine-wide Java installation or Maven resolution.
    jdk_root=cache/"jdk"
    jdk_root.mkdir()
    with zipfile.ZipFile(cache/m["jdk"]["filename"]) as z:
        total=0
        for member in z.infolist():
            path=safe_path(member.filename)
            if stat.S_ISLNK(member.external_attr>>16):raise ValueError("Unexpected JDK link")
            if member.is_dir():continue
            total+=member.file_size
            if total>800*1024*1024:raise ValueError("JDK extraction budget exceeded")
            out=jdk_root/Path(*path.parts);out.parent.mkdir(parents=True,exist_ok=True)
            with z.open(member) as inp,out.open("xb") as f:shutil.copyfileobj(inp,f)
    jdk=next(p for p in jdk_root.iterdir() if (p/"bin/jlink.exe").is_file())
    if "17.0.21.1" not in (jdk/"release").read_text():raise ValueError("Pinned JDK release mismatch")
    lib=mpp_dest/"lib";classes=mpp_dest/"classes";lib.mkdir(parents=True);classes.mkdir()
    mpp_notices=mpp_dest/"notices";mpp_notices.mkdir()
    for row in m["maven_artifacts"]:
        a=row["artifacts"][".jar"]
        jar=cache/a["filename"];shutil.copyfile(jar,lib/jar.name)
        with zipfile.ZipFile(jar) as z:
            for name in row["notice_entries"]:
                write_member(z,name,mpp_notices/jar.stem)
    with zipfile.ZipFile(cache/m["release"]["filename"]) as z:
        for member in m["release_notices"]:write_member(z,member["path"],mpp_notices/"upstream",member)
    for k in ("sparsebitset_license","apache_license"):
        shutil.copyfile(cache/m[k]["filename"],mpp_notices/m[k]["filename"])
    # Some upstream jars omit embedded notices. Retain exact source-header
    # attributions as well as the full publisher license files above.
    for name,member in [
        ("SparseBitSet-1.3-sources.jar","com/zaxxer/sparsebits/SparseBitSet.java"),
        ("jackcess-4.0.10-sources.jar","com/healthmarketscience/jackcess/BatchUpdateException.java")]:
        with zipfile.ZipFile(cache/name) as z:
            write_member(z,member,mpp_notices/"source-attribution"/name)
    run([jdk/"bin/javac.exe","-cp",str(lib/"*"),"-d",classes,ROOT/"scripts/native_readers/mpp/MppReader.java"])
    run([jdk/"bin/jlink.exe","--add-modules",m["jlink_modules"],"--strip-debug","--no-header-files","--no-man-pages","--output",mpp_dest/"runtime"])
    if not (mpp_dest/"runtime/bin/java.exe").is_file() or not (mpp_dest/"runtime/legal/java.base/LICENSE").is_file():
        raise ValueError("Java runtime or legal notices absent")
    # Corresponding source companion: no embedded sample engineering files,
    # no unrelated publisher binaries or test corpus. Keep exact input receipts.
    source_bundle.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(source_bundle,"x",compression=zipfile.ZIP_STORED,allowZip64=True) as out:
        out.write(ROOT/"packaging/native-reader-distribution-inputs.json","native-reader-distribution-inputs.json")
        out.write(crate_receipt,"rvt-crate-source-receipt.json")
        out.write(lock,"rvt-builder.lock")
        out.write(cache/r["source"]["filename"],"rvt/"+r["source"]["filename"])
        out.write(cache/r["publisher_tag_lock"]["filename"],"rvt/"+r["publisher_tag_lock"]["filename"])
        for row in sorted(json.loads(crate_receipt.read_text(encoding="utf-8"))["sources"],key=lambda x:(x["name"],x["version"])):
            p=crate_cache/f"{row['name']}-{row['version']}.crate"
            if p.stat().st_size!=row["bytes"] or digest(p)!=row["sha256"]:raise ValueError("RVT corresponding crate source changed")
            out.write(p,"rvt/crates/"+p.name)
        for row in m["maven_artifacts"]:
            for suffix in (".pom","-sources.jar"):
                f=row["artifacts"][suffix]["filename"];out.write(cache/f,"mpp/maven/"+f)
        with zipfile.ZipFile(cache/m["release"]["filename"]) as z:
            roots={"mpxj/pom.xml","mpxj/build.xml","mpxj/build.unix.properties","mpxj/build.windows.properties","mpxj/LICENSE","mpxj/readme.md"}
            for n in z.namelist():
                if n.endswith("/") or not (n in roots or n.startswith(("mpxj/src/main/","mpxj/legal/"))):continue
                safe_path(n)
                if z.getinfo(n).file_size>32*1024*1024:raise ValueError("MPXJ source member too large")
                out.writestr("mpp/upstream/"+n,z.read(n))
        out.write(cache/m["jdk_source"]["filename"],"java/"+m["jdk_source"]["filename"])
        for name in ("scripts/stage_rvt_mpp_trial_readers.py","scripts/native_readers/rvt_reader.py","scripts/native_readers/rvt_source_metadata.py","scripts/native_readers/rvt_compound_source.py","scripts/native_readers/rvt_site_source.py","scripts/native_readers/rvt_wall_frame_source.py","scripts/native_readers/mpp/MppReader.java","scripts/native_readers/mpp/pom.xml"):
            out.write(ROOT/name,"serapeum/"+name)
    result={"scope":"Verified build inputs and staged candidate inventory; no independent legal clearance or installed product result",
            "rvt_version":r["version"],"mpp_version":m["mpxj_version"],"jdk_release":(mpp_dest/"runtime/release").read_text(),
            "rvt_crates":crate_result["crate_count"],"mpp_jars":len(m["maven_artifacts"]),
            "rvt_files":manifest(rvt_dest),"mpp_files":manifest(mpp_dest),
            "corresponding_source_sha256":digest(source_bundle),"corresponding_source_bytes":source_bundle.stat().st_size}
    receipt.parent.mkdir(parents=True,exist_ok=True);receipt.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    return result

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("destination","source_bundle","receipt","cache"):p.add_argument(name,type=Path)
    a=p.parse_args();r=stage(a.destination,a.source_bundle,a.receipt,a.cache)
    print("RVT crates",r["rvt_crates"],"MPP jars",r["mpp_jars"],"source bundle bytes",r["corresponding_source_bytes"])
