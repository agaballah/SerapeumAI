"""Verify actual checkout bytes before any hosted private native/helper work.

This does not repair or rewrite source files. Git blob identity and an exact
Windows CRLF projection are distinct; only individually byte-pinned upstream
assets may be used as raw source/runtime notices. The approved IFC cache has
a historical, independently demonstrated CRLF input identity and is retained.
"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import runpy
import subprocess
import sys

CACHE_INPUTS = {
    "packaging/ifc-controlled-source-inputs.json": "4ae4fb72f4e571940c397a59ec60bb39b1027ac448f71890c0a20b93a9ae0c2a",
    "scripts/stage_controlled_ifc_runtime.py": "0828c1fc125b17cf0a070d13bffb9f91617bfa951cb906871f455cb3ee2b3eed",
    ".github/workflows/ifc-controlled-source.yml": "f09d718f082c6f3bcfaaf0b1cdb43df3e70bf2abadcc4daa0c0d63ceee3f41aa",
}
CACHE_KEY = "30dbab7beb254760c4011283b917b03f6ef216b6931fd5b137e25254bdbad663"

def sha(data):
    return hashlib.sha256(data).hexdigest()

def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root)

def byte_pins(root):
    runtime = runpy.run_path(str(root / "src/infra/services/managed_runtime.py"))
    pins = {
        **{"packaging/third_party/managed-runtime-candidate/" + k: v
           for k, v in runtime["LICENSE_PINS"].items()},
        "packaging/third_party/qwen35-9b-candidate/qwen-LICENSE":
            runtime["SELECTED_MODEL_LICENSE_SHA"],
        "packaging/third_party/qwen35-9b-candidate/quantization-README.md":
            runtime["SELECTED_QUANT_NOTICE_SHA"],
        **{"packaging/third_party/managed-vulkan-candidate/" + k: v
           for k, v in runtime["VULKAN_NOTICE_PINS"].items()},
        "packaging/third_party/IfcOpenShell-0.8.5/COPYING":
            "1b3782ccad7b8614100cda30d3faf42fc39f2e97932908c543005053b654ca68",
        "packaging/third_party/IfcOpenShell-0.8.5/COPYING.LESSER":
            "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118",
        "benchmark/manifests/GENERAL_DWG_EV264_TEST_Cargo.lock":
            "daa79906baca88049e9d8ae35616b830ba8f799a48df8f3c5584944d8e63741d",
    }
    if len(pins) != 14:
        raise ValueError("Unexpected exact-byte source pin inventory; review before adding")
    return pins

def verify(root, output, *, windows_cache=True):
    root = Path(root).resolve()
    pins = byte_pins(root)
    records, differences = {}, []
    entries = git(root, "ls-files", "--stage", "-z").split(b"\0")
    seen = set()
    total = 0
    with subprocess.Popen(["git", "cat-file", "--batch"], cwd=root,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as batch:
        for entry in entries:
            if not entry:
                continue
            info, source = entry.split(b"\t", 1)
            mode, oid, stage = info.split()
            name = source.decode("utf-8")
            p = PurePosixPath(name)
            if (mode != b"100644" or stage != b"0" or p.is_absolute()
                or ".." in p.parts or name.casefold() in seen):
                raise ValueError("Unsupported/ambiguous source checkout entry: " + name)
            seen.add(name.casefold())
            batch.stdin.write(oid+b"\n")
            batch.stdin.flush()
            hdr = batch.stdout.readline().split()
            if len(hdr) != 3 or hdr[:2] != [oid, b"blob"]:
                raise ValueError("Git source blob unavailable: " + name)
            size = int(hdr[2])
            total += size
            if size < 0 or total > 512*1024*1024:
                raise ValueError("Unexpected source checkout audit size; review")
            raw = batch.stdout.read(size)
            if len(raw) != size or batch.stdout.read(1) != b"\n":
                raise ValueError("Incomplete Git blob receipt: " + name)
            # Check blob identity independently, not only cat-file metadata.
            if hashlib.sha1(b"blob "+str(size).encode()+b"\0"+raw).hexdigest().encode() != oid:
                raise ValueError("Git blob digest mismatch: " + name)
            path = root.joinpath(*p.parts)
            if not path.is_file() or path.is_symlink():
                differences.append({"path":name,"reason":"MISSING_OR_UNSAFE"})
                continue
            actual = path.read_bytes()
            rsha, asha = sha(raw), sha(actual)
            if actual == raw:
                disposition = "EXACT_BLOB"
            elif b"\0" not in raw and actual == raw.replace(b"\r\n",b"\n").replace(b"\n",b"\r\n"):
                disposition = "WINDOWS_CRLF_PROJECTION"
            else:
                disposition = "UNEXPECTED_BYTES"
            if name in pins and (rsha != pins[name] or asha != pins[name]):
                disposition = "EXACT_PIN_MISMATCH"
            if name in CACHE_INPUTS and windows_cache and asha != CACHE_INPUTS[name]:
                disposition = "IFC_CACHE_INPUT_MISMATCH"
            row = {"path":name,"git_blob":oid.decode(),"raw_bytes":size,
                   "raw_sha256":rsha,"checkout_bytes":len(actual),
                   "checkout_sha256":asha,"disposition":disposition}
            records[name] = row
            if disposition in {"UNEXPECTED_BYTES","EXACT_PIN_MISMATCH","IFC_CACHE_INPUT_MISMATCH"}:
                differences.append(row)
        batch.stdin.close()
        if batch.wait() != 0:
            raise ValueError("Git blob inspection failed")
    for name in set(pins) | set(CACHE_INPUTS):
        if name not in records:
            differences.append({"path":name,"reason":"MISSING_PINNED_PATH"})
    cache_key = None
    if all(k in records for k in CACHE_INPUTS):
        cache_key = sha(b"".join(bytes.fromhex(records[k]["checkout_sha256"]) for k in CACHE_INPUTS))
        if windows_cache and cache_key != CACHE_KEY:
            differences.append({"reason":"IFC_CACHE_KEY_MISMATCH","actual":cache_key})
    # These manifests and lockfiles are also parsed by their incumbent
    # validated tools; file-byte audit proves no altered source semantics.
    result={"status":"HOLD" if differences else "PASS",
            "source_tree":git(root,"write-tree").decode().strip(),
            "git_core_autocrlf":subprocess.run(["git","config","--get","core.autocrlf"],cwd=root,
                    capture_output=True,text=True,check=False).stdout.strip(),
            "tracked_files":len(seen),"raw_bytes":total,
            "exact_blob_count":sum(r["disposition"]=="EXACT_BLOB" for r in records.values()),
            "crlf_projection_count":sum(r["disposition"]=="WINDOWS_CRLF_PROJECTION" for r in records.values()),
            "exact_byte_pins":[records[n] for n in pins if n in records],
            "ifc_cache_inputs":[records[n] for n in CACHE_INPUTS if n in records],
            "ifc_cache_key":cache_key,"differences":differences}
    Path(output).write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    if differences:
        raise ValueError("Private checkout byte preflight failed; no downloads or native compilation")
    return result

if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("receipt", type=Path)
    p.add_argument("--source-host",action="store_true",help="Only source-host no-CRLF cache simulation")
    a=p.parse_args()
    r=verify(a.root,a.receipt,windows_cache=not a.source_host)
    print("Verified source checkout:",r["tracked_files"],"files;",len(r["exact_byte_pins"]),"exact pinned assets; IFC cache key",r["ifc_cache_key"])
