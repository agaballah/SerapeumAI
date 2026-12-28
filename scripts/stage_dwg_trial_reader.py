"""Stage the existing pinned DWG helper with its exact corresponding sources.

Only run on Windows build runners. No private project inputs or network calls
from the installed app. The source bundle must accompany any private trial.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
import zipfile

PIN = "efa49d8054bc5de81ad7d025b8f2bba7351def23"
ALLOWED = {"MPL-2.0", "MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "Zlib", "Unicode-3.0", "Unicode-DFS-2016", "CC0-1.0", "0BSD", "BSL-1.0", "Unlicense"}


def accepted_license(expression):
    """Conservative inventory gate, not a legal opinion."""
    ids = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9.-]*", expression or "")) - {"AND", "OR"}
    return bool(ids) and ids <= ALLOWED and "WITH" not in (expression or "")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(args, root, capture=False):
    return subprocess.run(args, cwd=root, check=True, text=True, stdout=subprocess.PIPE if capture else None).stdout


def stage(app, source_zip, receipt_path):
    if os.name != "nt":
        raise RuntimeError("The DWG trial reader is built on Windows only")
    repo=Path(__file__).resolve().parents[1]
    app=app.resolve()
    source_zip=source_zip.resolve()
    receipt_path=receipt_path.resolve()
    source_zip.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    notices=app/"third_party"/"acadrust-dwg-reader"
    binary=app/"_internal"/"native_readers"/"serapeum-dwg-probe.exe"
    if notices.exists() or binary.exists() or source_zip.exists():
        raise RuntimeError("Refusing to overwrite an existing DWG staging target")
    with tempfile.TemporaryDirectory(prefix="serapeum-dwg-") as tmp:
        root=Path(tmp)/"reader"
        shutil.copytree(repo/"scripts/reader_qualification/dwg_probe",root,ignore=shutil.ignore_patterns("target","Cargo.lock"))
        if PIN not in (root/"Cargo.toml").read_text():
            raise ValueError("DWG reader source pin mismatch")
        lock_source=repo/"benchmark/manifests/GENERAL_DWG_EV264_TEST_Cargo.lock"
        if not lock_source.is_file() or sha(lock_source)!="daa79906baca88049e9d8ae35616b830ba8f799a48df8f3c5584944d8e63741d":
            raise ValueError("Exact qualified DWG dependency lock unavailable")
        shutil.copyfile(lock_source,root/"Cargo.lock")
        lock=(root/"Cargo.lock").read_text(encoding="utf-8")
        if PIN not in lock:
            raise ValueError("DWG reader resolved to another revision")
        config=run(["cargo","vendor","--locked","--versioned-dirs","vendor"],root,True)
        (root/".cargo").mkdir()
        (root/".cargo/config.toml").write_text(config,encoding="utf-8")
        # Vendor source config must use portable relative directory, not runner paths.
        if 'directory = "vendor"' not in config:
            raise ValueError("Cargo vendor config is not portable")
        vendor=root/"vendor"
        metadata=json.loads(run(["cargo","metadata","--locked","--offline","--format-version","1","--filter-platform","x86_64-pc-windows-msvc"],root,True))
        packages=[]
        notices.mkdir(parents=True)
        for folder in sorted(vendor.iterdir()):
            manifest=folder/"Cargo.toml"
            if not manifest.is_file():
                raise ValueError(f"Missing vendored manifest: {folder.name}")
            package=tomllib.loads(manifest.read_text(encoding="utf-8"))["package"]
            license_expr=package.get("license","")
            if not accepted_license(license_expr):
                raise ValueError(f"Review unrecognized license for {folder.name}: {license_expr}")
            legal={p for p in folder.iterdir() if p.is_file() and p.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE", "COPYRIGHT", "UNLICENSE", "THIRD_PARTY"))}
            if package.get("license-file"):
                path=(folder/package["license-file"]).resolve()
                if not path.is_relative_to(folder.resolve()) or not path.is_file():
                    raise ValueError(f"Invalid license-file in {folder.name}")
                legal.add(path)
            notice_source=folder.name
            # The separate procedural-macro crate can omit the workspace-root
            # license files. Only inherit the sibling's texts when both crates
            # prove they were published from the identical repository commit
            # with the identical declared licensing and version.
            if not legal and package["name"] == "whichever-macros":
                sibling=vendor/f'whichever-{package["version"]}'
                sibling_package=tomllib.loads((sibling/"Cargo.toml").read_text(encoding="utf-8"))["package"]
                own_vcs=json.loads((folder/".cargo_vcs_info.json").read_text(encoding="utf-8"))
                sibling_vcs=json.loads((sibling/".cargo_vcs_info.json").read_text(encoding="utf-8"))
                revision=own_vcs.get("git",{}).get("sha1")
                if (revision and revision == sibling_vcs.get("git",{}).get("sha1")
                        and not own_vcs.get("git",{}).get("dirty")
                        and not sibling_vcs.get("git",{}).get("dirty")
                        and package.get("repository") and package["repository"] == sibling_package.get("repository")
                        and package["version"] == sibling_package["version"]
                        and license_expr == sibling_package.get("license")):
                    legal={p for p in sibling.iterdir() if p.is_file() and p.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE", "COPYRIGHT", "UNLICENSE", "THIRD_PARTY"))}
                    notice_source=f"{sibling.name} (same upstream commit {revision})"
            if not legal:
                raise ValueError(f"No corresponding license text for {folder.name}")
            out=notices/folder.name
            out.mkdir()
            for file in legal:
                dest=out/file.name
                if dest.exists():
                    raise ValueError("Duplicate notice filename")
                shutil.copy2(file,dest)
            packages.append({"name":package["name"],"version":package["version"],"license":license_expr,
                             "notice_source":notice_source,"notice_files":{f.name:sha(f) for f in sorted(out.iterdir())}})
        if not any(p["name"]=="acadrust" and p["license"]=="MPL-2.0" for p in packages):
            raise ValueError("Expected exact MPL-2.0 source and notices missing")
        run(["cargo","build","--release","--locked","--offline"],root)
        exe=root/"target/release/serapeum-dwg-probe.exe"
        if not exe.is_file():
            raise ValueError("DWG helper binary missing")
        binary.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(exe,binary)
        marker=binary.parent/"dwg-native-source-contract.json"
        marker.write_text(json.dumps({"schema":1,"revision":PIN,"contract":"AC1032_CIRCLE_LWPOLYLINE_V1","helper_sha256":sha(binary)},indent=2),encoding="utf-8")
        shutil.copy2(repo/"LICENSE",root/"SERAPEUM-LICENSE")
        if (repo/"NOTICE").is_file(): shutil.copy2(repo/"NOTICE",root/"SERAPEUM-NOTICE")
        shutil.copy2(Path(__file__),root/"stage_dwg_trial_reader.py")
        (root/"BUILD.txt").write_text("Build on Windows x64 with the included Cargo.lock and vendor directory: cargo build --release --locked --offline\n",encoding="utf-8")
        # Keep complete sources, including hidden Cargo checksum/config files.
        with zipfile.ZipFile(source_zip,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5,strict_timestamps=False) as archive:
            for file in sorted(root.rglob("*")):
                if file.is_file() and file.relative_to(root).parts[0]!="target":
                    if file.is_symlink(): raise ValueError("Symlink in corresponding source bundle")
                    archive.write(file,file.relative_to(root).as_posix())
        with zipfile.ZipFile(source_zip) as archive:
            if archive.testzip() or "Cargo.lock" not in archive.namelist() or ".cargo/config.toml" not in archive.namelist():
                raise ValueError("DWG source archive incomplete")
        receipt={"reader_revision":PIN,"binary_sha256":sha(binary),"binary_bytes":binary.stat().st_size,
                 "source_zip":source_zip.name,"source_sha256":sha(source_zip),"source_bytes":source_zip.stat().st_size,
                 "cargo_lock_sha256":sha(root/"Cargo.lock"),"cargo":run(["cargo","--version"],root,True).strip(),
                 "rustc":run(["rustc","--version"],root,True).strip(),"packages":packages,
                 "resolved_package_count":len(metadata["packages"]),"use":"DERIVATIVE_REVIEW_ONLY_AND_SCOPED_ORIGINAL_NATIVE_REVIEW","native_source_contract":"AC1032_CIRCLE_LWPOLYLINE_V1"}
        receipt_path.write_text(json.dumps(receipt,indent=2),encoding="utf-8")
        shutil.copy2(receipt_path,notices/"DWG-READER-SOURCE-RECEIPT.json")
        print(json.dumps({k:v for k,v in receipt.items() if k!="packages"},indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("app",type=Path)
    p.add_argument("source_zip",type=Path)
    p.add_argument("receipt",type=Path)
    a=p.parse_args()
    stage(a.app,a.source_zip,a.receipt)
