import hashlib
import io
import json
from pathlib import Path
import tarfile
import zipfile
import pytest
from scripts.build_distribution_source_bundle import build
from scripts.stage_ezdgn_crate_notices import stage


def sha(b):
    return hashlib.sha256(b).hexdigest()


def test_source_bundle_exact_and_rejects_changed_input(tmp_path):
    root=tmp_path/"cache";root.mkdir()
    data=b"archive bytes"
    (root/"source.tar.gz").write_bytes(data)
    manifest=tmp_path/"manifest.json"
    manifest.write_text(json.dumps({"status":"INCOMPLETE","archives":[{"path":"source.tar.gz","sha256":sha(data),"bytes":len(data)}]}))
    out=tmp_path/"verified.zip"
    assert build(manifest,root,out)["source_archive_count"]==1
    with zipfile.ZipFile(out) as z:
        assert z.read("source.tar.gz")==data
    (root/"source.tar.gz").write_bytes(b"changed bytes")
    with pytest.raises(ValueError,match="mismatched"):
        build(manifest,root,tmp_path/"wrong.zip")


def test_crate_notice_exact_and_rejects_unmatched_hash(tmp_path):
    cache=tmp_path/"cache";cache.mkdir()
    archive=cache/"sample-1.0.0.crate"
    notice=b"example license"
    with tarfile.open(archive,"w:gz") as t:
        m=tarfile.TarInfo("sample-1.0.0/LICENSE")
        m.size=len(notice)
        t.addfile(m,io.BytesIO(notice))
    receipt=tmp_path/"receipt.json"
    row={"name":"sample","version":"1.0.0","url":"https://static.crates.io/crates/sample/sample-1.0.0.crate","sha256":sha(archive.read_bytes()),"bytes":archive.stat().st_size,"status":"SOURCE_HASH_MATCH","notices":[{"path":"LICENSE","sha256":sha(notice),"bytes":len(notice)}]}
    def write():
        receipt.write_text(json.dumps({"cargo_lock_sha256":"test-only","sources":[row]}))
    write()
    result=stage(receipt,cache,tmp_path/"out")
    assert result["crate_count"]==1
    assert (tmp_path/"out"/"sample-1.0.0"/"LICENSE").read_bytes()==notice
    row["notices"][0]["sha256"]="0"*64
    write()
    with pytest.raises(ValueError,match="Notice hash mismatch"):
        stage(receipt,cache,tmp_path/"bad")
