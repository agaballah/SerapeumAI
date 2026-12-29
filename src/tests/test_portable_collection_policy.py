import hashlib
import json
from pathlib import Path
import pytest
from scripts import verify_portable_collection as policy
from src.infra.services.document_reader_runtime import build_manifest


def _entry(tmp_path, name, data=b"fixture", kind="DATA"):
    path = tmp_path / "source" / str(len(list((tmp_path / "source").glob("*"))))
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return name, str(path), kind


def test_exact_exclusion_and_postbuild_manifest(tmp_path, monkeypatch):
    name = "customtkinter/assets/.DS_Store"
    bad = _entry(tmp_path, name, b"known finder metadata")
    good = _entry(tmp_path, "customtkinter/assets/themes/blue.json")
    monkeypatch.setitem(policy.EXCLUDED, name, (len(b"known finder metadata"), hashlib.sha256(b"known finder metadata").hexdigest()))
    output = tmp_path / "analysis.json"
    kept, receipt = policy.audit_collection([bad, good], [], [], output)
    assert kept == [good]
    assert receipt["status"] == "PASS" and receipt["excluded_count"] == 1
    assert json.loads(output.read_text(encoding="utf-8")) == receipt
    app = tmp_path / "app"
    target = app / "_internal" / good[0]
    target.parent.mkdir(parents=True)
    target.write_bytes(Path(good[1]).read_bytes())
    (app / "SerapeumAI.exe").write_bytes(b"fixture not executable")
    assert len(build_manifest(app)["entries"]) == 2


@pytest.mark.parametrize("name", ["other/.DS_Store", "src/.hidden/x.txt", "working/secret.txt", "data/x.sqlite", "../secret.txt", "x/.env"])
def test_unknown_private_destinations_fail_closed(tmp_path, name):
    output = tmp_path / "analysis.json"
    with pytest.raises(ValueError, match="Unsafe collection"):
        policy.audit_collection([_entry(tmp_path, name)], [], [], output)
    assert json.loads(output.read_text(encoding="utf-8"))["status"] == "HOLD"


def test_known_name_tamper_not_excluded(tmp_path):
    with pytest.raises(ValueError, match="identity changed"):
        policy.audit_collection([_entry(tmp_path, "customtkinter/assets/.DS_Store")], [], [])


def test_duplicate_and_symlink_kind_fail(tmp_path):
    a = _entry(tmp_path, "a.dll", kind="BINARY")
    with pytest.raises(ValueError, match="Duplicate"):
        policy.audit_collection([], [a, a], [])
    with pytest.raises(ValueError, match="Unsupported"):
        policy.audit_collection([], [_entry(tmp_path, "alias.dll", kind="SYMLINK")], [])


def test_docx_duplicate_requires_exact_packed_template(tmp_path, monkeypatch):
    name = "docx/templates/default-docx-template/_rels/.rels"
    entry = _entry(tmp_path, name)
    identity = (7, hashlib.sha256(b"fixture").hexdigest())
    monkeypatch.setitem(policy.EXCLUDED, name, identity)
    with pytest.raises(ValueError, match="packed runtime template"):
        policy.audit_collection([entry], [], [])
    default = _entry(tmp_path, policy.DEFAULT_DOCX)
    monkeypatch.setattr(policy, "DEFAULT_DOCX_ID", identity)
    kept, receipt = policy.audit_collection([entry, default], [], [])
    assert kept == [default] and receipt["excluded_count"] == 1
