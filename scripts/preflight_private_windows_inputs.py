"""Pinned compiler and pre-EXE Windows OS-copy checks for the private trial."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess
import sys
import zipfile

NSIS_BYTES = 2361546
NSIS_SHA = "c7d27f780ddb6cffb4730138cd1591e841f4b7edb155856901cdf5f214394fa1"
NSIS_MEMBERS = {
    "makensis.exe": "f497e92deb9f179f7b8f7553fcb3bd04f511bb2949e5e4a2aee80a10f7b20431",
    "Bin/makensis.exe": "42850802704ecb11163f7e0329d35ee54bd288953200d4966e226d572848cfc5",
    "Docs/Modern UI 2/License.txt": "d5957bd99460eb21148bd2695eeb5a3718abae6b118040a4678926da3f4cfbc0",
    "COPYING": "e7dd514003ab96cb3ddccbc028fe5c795fccf57dc41f21cfb9d4dd16ead23bf5",
    "Plugins/x86-unicode/nsExec.dll": "b121689861b506dbc9c3797b49bc8a90d555cb7db58cb959165cc758391c00bb",
    "Plugins/x86-unicode/System.dll": "8b4c47c4cf5e76ec57dd5a050d5acd832a0d532ee875d7b44f6cdaf68f90d37c",
}

def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def stage_nsis(archive, destination):
    archive, destination = Path(archive), Path(destination)
    if archive.stat().st_size != NSIS_BYTES or digest(archive) != NSIS_SHA:
        raise ValueError("Pinned NSIS archive identity changed")
    if destination.exists():
        raise ValueError("NSIS extraction destination must be new")
    with zipfile.ZipFile(archive) as z:
        infos = z.infolist()
        if len(infos) != 441 or sum(i.file_size for i in infos) > 20 * 1024 * 1024:
            raise ValueError("Unexpected NSIS archive inventory")
        seen = set()
        for i in infos:
            p = PurePosixPath(i.filename)
            if (not p.parts or p.parts[0] != "nsis-3.11" or p.is_absolute()
                or any(part in {".", ".."} or ":" in part or "\\" in part for part in p.parts)
                or i.filename.casefold().rstrip("/") in seen
                or stat.S_ISLNK(i.external_attr >> 16)):
                raise ValueError("Unsafe or duplicate NSIS archive member")
            seen.add(i.filename.casefold().rstrip("/"))
        if z.testzip() is not None:
            raise ValueError("NSIS archive CRC failure")
        destination.mkdir(parents=True)
        z.extractall(destination)
    root = destination / "nsis-3.11"
    verify_nsis(root, execute=False)
    return root

def verify_nsis(root, *, execute=True):
    root = Path(root)
    checked = {}
    for name, sha in NSIS_MEMBERS.items():
        path = root / name
        if not path.is_file() or path.is_symlink() or digest(path) != sha:
            raise ValueError(f"NSIS member identity changed: {name}")
        checked[name] = {"bytes": path.stat().st_size, "sha256": sha}
    version = None
    if execute:
        r = subprocess.run([str(root / "makensis.exe"), "/VERSION"], check=True,
                           capture_output=True, text=True, timeout=30)
        version = r.stdout.strip()
        if version not in {"v3.11", "3.11"}:
            raise ValueError(f"Unexpected NSIS version: {version!r}")
    return {"archive_sha256": NSIS_SHA, "archive_bytes": NSIS_BYTES,
            "version": version, "members": checked}

def verify_dll_analysis(binaries, receipt, output):
    """Check actual Analysis TOC source bytes before creating PYZ/EXE, not a host guess."""
    rows = json.loads(Path(receipt).read_text(encoding="utf-8"))["sdk_runtime_members"]
    expected = {r["basename"].casefold(): r for r in rows}
    if len(rows) != 44 or len(expected) != 44:
        raise ValueError("Expected exact 44 prior OS-copy identities")
    observed = {}
    for name, source, _kind in binaries:
        target = str(name).replace("\\", "/")
        base = PurePosixPath(target).name.casefold()
        if not (base == "ucrtbase.dll" or base.startswith("api-ms-win-") and base.endswith(".dll")):
            continue
        # No unreviewed OS-copy paths may leak through; the existing downstream
        # removal is scoped to root _internal only.
        if target.casefold() != base or base in observed:
            raise ValueError(f"Unexpected/duplicate OS copy destination: {target}")
        f = Path(source)
        observed[base] = {"bytes": f.stat().st_size, "sha256": digest(f)}
    differences = []
    for name in sorted(set(expected) | set(observed)):
        old, new = expected.get(name), observed.get(name)
        if old is None or new is None or new != {"bytes": old["bytes"], "sha256": old["sha256"]}:
            differences.append({"name": name, "expected": old, "observed": new})
    result = {"status": "HOLD" if differences else "PASS", "expected_count": 44,
              "observed_count": len(observed), "observed": observed, "differences": differences,
              "scope": "Actual Analysis binary source identities; downstream frozen identities still required"}
    Path(output).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if differences:
        raise ValueError("OS-copy source identities differ before PYZ/EXE; inspect receipt, no compile")
    return result

def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["stage", "verify"])
    p.add_argument("root", type=Path)
    p.add_argument("receipt", type=Path)
    p.add_argument("--archive", type=Path)
    a = p.parse_args()
    root = stage_nsis(a.archive, a.root) if a.mode == "stage" else a.root
    result = verify_nsis(root)
    a.receipt.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")

if __name__ == "__main__":
    main()
