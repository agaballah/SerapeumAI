"""Tests for the exact archive and isolated runtime inventory."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

from scripts.package_dependency_inventory import inventory

ROOT = "SerapeumAI_Portable/"
META = ROOT + "native_readers/ifc/packages/example-1.2.dist-info/"
DLL = ROOT + "native_readers/ifc/packages/example/native.pyd"
COPIED = META + "licenses/legal-terms.txt"


def fixture(tmp_path, native=b"packaged native code"):
    archive = tmp_path / "candidate.zip"
    build = tmp_path / "build"
    build.mkdir(exist_ok=True)
    (build / "Analysis-00.toc").write_text("[]", encoding="utf-8")
    items = {"LICENSE": b"project license", "NOTICE": b"project notice",
             "THIRD_PARTY_NOTICES.md": b"third party notice", "SerapeumAI.exe": b"exe"}
    with ZipFile(archive, "w") as out:
        for name, data in items.items():
            out.writestr(ROOT + name, data)
        out.writestr(DLL, native)
        out.writestr(META + "METADATA",
                     "Metadata-Version: 2.4\nName: example\nVersion: 1.2\n"
                     "License-Expression: MIT\nLicense-File: legal-terms.txt\n"
                     "License-File: missing.txt\n\n")
        out.writestr(COPIED, b"terms")
    return archive, build


def test_cli_reports_exact_packaged_metadata_and_notices(tmp_path):
    archive, build = fixture(tmp_path)
    result = tmp_path / "inventory.json"
    subprocess.run([sys.executable, str(Path(__file__).parents[2] / "scripts/package_dependency_inventory.py"),
                    str(archive), "--build-dir", str(build), "--commit", "test",
                    "--output", str(result)], check=True)
    data = json.loads(result.read_text())
    assert data["archive_sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
    entry, = data["packaged_distributions"]
    assert (entry["name"], entry["version"], entry["companion"]) == ("example", "1.2", "ifc")
    assert entry["notice_paths"] == [COPIED]
    assert entry["unmatched_declared_license_files"] == ["missing.txt"]
    assert next(item for item in data["notice_files"] if item["path"] == COPIED)["sha256"] == hashlib.sha256(b"terms").hexdigest()
    assert data["review_required"] is True


def test_binary_change_visible_in_exact_member_receipt(tmp_path):
    archive, build = fixture(tmp_path, native=b"first")
    first = inventory(archive, build, "test")
    archive, build = fixture(tmp_path, native=b"later")
    later = inventory(archive, build, "test")
    hashes = [next(item["sha256"] for item in data["native_members"] if item["path"] == DLL) for data in (first, later)]
    assert hashes == [hashlib.sha256(value).hexdigest() for value in (b"first", b"later")]
