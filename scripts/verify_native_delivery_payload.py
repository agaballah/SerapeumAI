"""Verify staged/installed native reader payloads against exact source receipts.

No helper execution, installer build, download or redistribution clearance.
The same relative inventory must verify before packaging and after install.
"""
import argparse,hashlib,json,stat
from pathlib import Path,PurePosixPath
ROOT=Path(__file__).resolve().parents[1]

def digest(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def regular(root,rel):
    if root.is_symlink() or getattr(root.lstat(),"st_file_attributes",0)&0x400:raise ValueError("Unsafe native payload root")
    p=PurePosixPath(rel)
    if p.is_absolute() or not p.parts or any(x in ("",".","..") or ":" in x or "\\" in x for x in p.parts):raise ValueError("Unsafe native payload member")
    target=root
    for x in p.parts:
        target=target/x
        st=target.lstat()
        if target.is_symlink() or getattr(st,"st_file_attributes",0)&0x400:raise ValueError("Unsafe native payload member")
    if not target.is_file():raise ValueError("Required native payload file missing")
    return target

def actual(p):return {"bytes":p.stat().st_size,"sha256":digest(p)}
def verify_source(path,expected_sha,expected_bytes):
    if not path.is_file() or path.is_symlink() or getattr(path.lstat(),"st_file_attributes",0)&0x400 or actual(path)!={"bytes":expected_bytes,"sha256":expected_sha}:raise ValueError("Corresponding source archive missing or changed")
    return actual(path)

def exact_tree(root,rows):
    if not isinstance(rows,list) or len(rows)>20000:raise ValueError("Native reader file budget")
    result={};keys=set();total=0
    for row in rows:
        name=row["path"]
        if name.casefold() in keys:raise ValueError("Duplicate native runtime path")
        keys.add(name.casefold());target=regular(root,name)
        observed=actual(target)
        if observed!={"bytes":row["bytes"],"sha256":row["sha256"]}:raise ValueError("Native runtime file changed: "+name)
        total+=observed["bytes"];result[name]=observed
    if total>512*1024*1024:raise ValueError("Native reader exceeds existing isolated runtime staging budget")
    seen=set()
    for item in root.rglob("*"):
        if item.is_symlink() or getattr(item.lstat(),"st_file_attributes",0)&0x400:raise ValueError("Native payload link")
        if item.is_file():seen.add(item.relative_to(root).as_posix())
    if seen!=set(result):raise ValueError("Staged native file inventory differs")
    return result

def verify(app,dwg_receipt,pair_receipt,dwg_source,pair_source):
    app=Path(app);dwg=json.loads(dwg_receipt.read_text(encoding="utf-8"));pair=json.loads(pair_receipt.read_text(encoding="utf-8"))
    spec=json.loads((ROOT/"packaging/native-reader-distribution-inputs.json").read_text(encoding="utf-8"))
    if dwg.get("reader_revision")!="efa49d8054bc5de81ad7d025b8f2bba7351def23" or dwg.get("native_source_contract")!="AC1032_CIRCLE_LWPOLYLINE_V1" or dwg.get("cargo_lock_sha256")!="daa79906baca88049e9d8ae35616b830ba8f799a48df8f3c5584944d8e63741d":raise ValueError("DWG source pin differs")
    if not str(dwg.get("rustc","")).startswith("rustc 1.91.1 "):raise ValueError("DWG compiler differs")
    if pair.get("rvt_version")!=spec["rvt"]["version"] or pair.get("mpp_version")!=spec["mpp"]["mpxj_version"] or pair.get("rvt_crates")!=spec["rvt"]["crate_count"] or pair.get("mpp_jars")!=len(spec["mpp"]["maven_artifacts"]):raise ValueError("Native dependency source inventory differs")
    d_source=verify_source(dwg_source,dwg["source_sha256"],dwg["source_bytes"])
    p_source=verify_source(pair_source,pair["corresponding_source_sha256"],pair["corresponding_source_bytes"])
    native=app/"native_readers"
    binary=regular(app,"native_readers/serapeum-dwg-probe.exe")
    if actual(binary)!={"bytes":dwg["binary_bytes"],"sha256":dwg["binary_sha256"]}:raise ValueError("DWG binary differs")
    marker=json.loads(regular(app,"native_readers/dwg-native-source-contract.json").read_text(encoding="utf-8"))
    if marker!={"schema":1,"revision":dwg["reader_revision"],"contract":dwg["native_source_contract"],"helper_sha256":dwg["binary_sha256"]}:raise ValueError("DWG native source capability marker differs")
    if (app/"_internal"/"native_readers"/"serapeum-dwg-probe.exe").exists():raise ValueError("Obsolete duplicate DWG runtime path")
    if json.loads(regular(app,"third_party/acadrust-dwg-reader/DWG-READER-SOURCE-RECEIPT.json").read_text(encoding="utf-8"))!=dwg or json.loads(regular(app,"third_party/native-readers/native-rvt-mpp-receipt.json").read_text(encoding="utf-8"))!=pair:raise ValueError("Native reader source receipts not installed")
    notice_root=app/"third_party"/"acadrust-dwg-reader";notice_files={}
    for package in dwg["packages"]:
        # cargo vendor --versioned-dirs has an exact name-version folder.
        folder=package["name"]+"-"+package["version"]
        for name,sha in package["notice_files"].items():
            rel=folder+"/"+name
            if rel in notice_files:raise ValueError("Duplicate DWG notice")
            p=regular(notice_root,rel)
            if digest(p)!=sha:raise ValueError("DWG notice changed")
            notice_files[rel]=actual(p)
    if not notice_files:raise ValueError("No DWG package notices")
    rv=exact_tree(native/"serapeum-rvt-reader",pair["rvt_files"]);mp=exact_tree(native/"mpp",pair["mpp_files"])
    if "serapeum-rvt-reader.exe" not in rv or not {"classes/MppReader.class","runtime/bin/java.exe","runtime/legal/java.base/LICENSE",f"lib/mpxj-{spec['mpp']['mpxj_version']}.jar"}<=set(mp):raise ValueError("Frozen native helper lookup paths unavailable")
    if any(f"lib/{a['artifacts']['.jar']['filename']}" not in mp or mp[f"lib/{a['artifacts']['.jar']['filename']}"]["sha256"]!=a["artifacts"][".jar"]["sha256"] for a in spec["mpp"]["maven_artifacts"]):raise ValueError("MPP exact dependency jars differ")
    return {"scope":"Native reader staged/installed exact bytes; no reader operation or license clearance implied","dwg":{"binary":actual(binary),"contract":marker,"corresponding_source":d_source,"notice_files":notice_files},"rvt":{"version":pair["rvt_version"],"files":rv},"mpp":{"version":pair["mpp_version"],"files":mp},"rvt_mpp_corresponding_source":p_source}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("app","dwg_receipt","pair_receipt","dwg_source","pair_source","output"):p.add_argument(name,type=Path)
    a=p.parse_args();result=verify(a.app,a.dwg_receipt,a.pair_receipt,a.dwg_source,a.pair_source)
    a.output.write_text(json.dumps(result,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    print("Verified exact native lookup paths, source companions and file manifests.")
