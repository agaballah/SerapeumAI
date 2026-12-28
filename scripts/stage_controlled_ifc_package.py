"""Opt-in packaging-stage copy of a qualified source-built raw IFC package.
The current 0.8.5 product reader remains the default. No candidate selection from
project/user runtime state. Requires a passing comparison produced by the same
fresh source-build lane plus exact native byte inventory and source notices.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil

SCHEMAS={"IFC2X3","IFC4","IFC4X1","IFC4X2","IFC4X3_TC1","IFC4X3_ADD1","IFC4X3","IFC4X3_ADD2"}
REVISION="e1c61d7328bcc5b98282c68d2b0492b5fa415ac1"
FIXTURE_SHA="b347a2c8aa8fff6db896a4417a9c50c22ac0ccd7c5cfc22b99b8d29336c606ed"
FAMILIES={"ifc","boost","eigen","zstd","mvd","simple_spf"}
try:
    from .check_ifc_sidecar_candidate import DUPLEX_TOTAL, DUPLEX_GRAPH
except ImportError:
    from check_ifc_sidecar_candidate import DUPLEX_TOTAL, DUPLEX_GRAPH


def sha(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def safe_path(value):
    p=PurePosixPath(value.replace("\\","/"))
    if p.is_absolute() or ".." in p.parts or ":" in str(p) or not p.parts:
        raise ValueError(f"Unsafe source path: {value}")
    return p


def checked_files(root):
    if root.is_symlink() or not root.is_dir():raise ValueError(f"Missing source directory: {root}")
    files={}
    for p in root.rglob("*"):
        if p.is_symlink():raise ValueError(f"Unexpected symlink in source package: {p}")
        if p.is_file():
            rel=p.relative_to(root).as_posix()
            if rel.casefold() in files:raise ValueError(f"Duplicate source path: {rel}")
            files[rel.casefold()]={"path":rel,"bytes":p.stat().st_size,"sha256":sha(p)}
    return files


def verify_parity(parity):
    proof=json.loads(parity.read_text(encoding="utf-8-sig"))
    if (proof.get("status")!="PASS" or proof.get("records")!=DUPLEX_TOTAL or proof.get("legacy_records")!=2540
        or proof.get("source_graph")!=[DUPLEX_GRAPH,DUPLEX_GRAPH] or proof.get("literal_evidence_matches")!=[396,396] or proof.get("independent_ids")!=94
        or proof.get("publisher_example")!="PASS" or proof.get("fixture_sha256")!=FIXTURE_SHA
        or set(proof.get("schemas",{}))!=SCHEMAS or any(v!=[1.0,2.0,3.0] for v in proof["schemas"].values())
        or not isinstance(proof.get("version"),str) or not proof["version"]):
        raise ValueError("Qualified IFC source-build parity proof required")
    return proof


def stage(candidate, parity, native_inventory, source_inputs, approved_inputs, notices, packages, notice_output):
    proof=verify_parity(parity)
    manifest=json.loads(source_inputs.read_text(encoding="utf-8-sig"))
    expected=json.loads(approved_inputs.read_text(encoding="utf-8-sig"))
    if manifest!=expected or manifest["source_revision"]!=REVISION or set(manifest["archives"])!=FAMILIES:
        raise ValueError("Controlled upstream source inputs differ")
    native=json.loads(native_inventory.read_text(encoding="utf-8-sig"))
    if not isinstance(native,list) or not native:raise ValueError("Missing exact source-build native inventory")
    declared={}
    for r in native:
        p=safe_path(r["path"])
        if p.parts[0].casefold()!="ifcopenshell" or p.suffix.lower() not in (".dll",".pyd"):
            raise ValueError(f"Unexpected native source path: {p}")
        rel=PurePosixPath(*p.parts[1:]).as_posix().casefold()
        if rel in declared:raise ValueError(f"Duplicate native member: {p}")
        declared[rel]=(r["sha256"].casefold(),r["bytes"])
    members=checked_files(candidate/"ifcopenshell")
    actual={n:(v["sha256"],v["bytes"]) for n,v in members.items() if n.endswith((".dll",".pyd"))}
    if actual!=declared or len([n for n in actual if n.split("/")[-1].startswith("_ifcopenshell_wrapper") and n.endswith(".pyd")])!=1:
        raise ValueError("Native source candidate identity differs or wrapper unavailable")
    if not any(n=="__init__.py" for n in members):raise ValueError("Missing Python package entry")
    if (packages/"ifcopenshell").exists() or list(packages.glob("ifcopenshell-*.dist-info")) or (packages/"ifcopenshell.libs").exists():
        raise ValueError("Incumbent package must not be installed in source-build candidate")
    if notice_output.exists():raise ValueError("Expected fresh source notice output")
    notice_files=checked_files(notices)
    if set(p.split("/")[0] for p in notice_files)!=FAMILIES:
        raise ValueError("Missing source notice family")
    for name in ("ifc/copying","ifc/copying.lesser","boost/license_1_0.txt","zstd/license","mvd/license","simple_spf/license"):
        if name not in notice_files:raise ValueError(f"Missing source notice: {name}")
    if not any(n.startswith("eigen/copying.mpl") for n in notice_files):raise ValueError("Missing Eigen MPL notice")
    packages.mkdir(parents=True,exist_ok=True)
    shutil.copytree(candidate/"ifcopenshell",packages/"ifcopenshell")
    shutil.copytree(notices,notice_output)
    if checked_files(packages/"ifcopenshell")!=members or checked_files(notice_output)!=notice_files:
        raise ValueError("Staged source package bytes changed")
    result={"scope":"Qualified source-built raw IFC package; distribution and installed test gates remain",
            "source_revision":REVISION,"reader_version":proof["version"],"parity":proof,
            "source_inputs_sha256":sha(source_inputs),"native_inventory_sha256":sha(native_inventory),
            "parity_sha256":sha(parity),"package_members":list(members.values()),"notices":list(notice_files.values())}
    (notice_output/"source-built-ifc-receipt.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    shutil.copy2(source_inputs,notice_output/"source-inputs.json")
    return result
