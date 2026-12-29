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


def test_reconstruct_source_after_disposable_cache_reset(tmp_path,monkeypatch):
    from scripts import build_distribution_source_bundle as b
    body=b"source archive"
    root=tmp_path/"empty-cache"
    manifest=tmp_path/"manifest.json"
    manifest.write_text(json.dumps({"status":"INCOMPLETE","archives":[{"path":"group/source.tar.gz","url":"https://example.invalid/source.tar.gz","sha256":sha(body),"bytes":len(body)}]}))
    class Response(io.BytesIO):
        def geturl(self):return "https://example.invalid/source.tar.gz"
    monkeypatch.setattr(b.urllib.request,"urlopen",lambda *_a,**_kw:Response(body))
    out=tmp_path/"verified.zip"
    assert b.build(manifest,root,out,download_missing=True)["source_archive_count"]==1
    assert (root/"group/source.tar.gz").read_bytes()==body
    (root/"group/source.tar.gz").unlink()
    monkeypatch.setattr(b.urllib.request,"urlopen",lambda *_a,**_kw:Response(b"tampered data!"))
    with pytest.raises(ValueError,match="Restored source mismatch"):
        b.build(manifest,root,tmp_path/"tamper.zip",download_missing=True)
    assert not (root/"group/source.tar.gz").exists()


def test_source_bundle_is_byte_deterministic_after_cache_rebuild(tmp_path):
    root=tmp_path/"cache";root.mkdir()
    f=root/"source";f.write_bytes(b"source")
    manifest=tmp_path/"manifest.json"
    manifest.write_text(json.dumps({"status":"INCOMPLETE","archives":[{"path":"source","sha256":sha(b"source"),"bytes":6}]}))
    x=build(manifest,root,tmp_path/"one.zip")
    f.unlink();f.write_bytes(b"source")
    y=build(manifest,root,tmp_path/"two.zip")
    assert x["bundle_sha256"]==y["bundle_sha256"]

def test_source_download_retry_only_transient_and_preserves_exact_bytes(tmp_path,monkeypatch):
    from scripts import build_distribution_source_bundle as b
    body=b"authored source"
    row={"path":"exact/source.tar.gz","url":"https://example.invalid/source.tar.gz","sha256":sha(body),"bytes":len(body)}
    class Response(io.BytesIO):
        def geturl(self):return "https://example.invalid/source.tar.gz"
    class Partial(Response):
        def read(self,n=-1):
            if self.tell():raise TimeoutError("read timed out")
            return super().read(3)
    calls=[]
    def url(*args,**kwargs):
        calls.append(1)
        return Partial(body) if len(calls)==1 else Response(body)
    monkeypatch.setattr(b.urllib.request,"urlopen",url)
    monkeypatch.setattr(b.time,"sleep",lambda _:None)
    b.restore_input(row,tmp_path)
    target=tmp_path/row["path"]
    assert target.read_bytes()==body and len(calls)==2
    assert not list(target.parent.glob(".source-*"))
    target.unlink()
    calls.clear()
    def wrong(*args,**kwargs):
        calls.append(1);return Response(b"x"*len(body))
    monkeypatch.setattr(b.urllib.request,"urlopen",wrong)
    with pytest.raises(ValueError,match="Restored source mismatch"):
        b.restore_input(row,tmp_path)
    assert len(calls)==1 and not target.exists() and not list(target.parent.glob(".source-*"))
    calls.clear()
    def down(*args,**kwargs):
        calls.append(1);raise TimeoutError("outage")
    monkeypatch.setattr(b.urllib.request,"urlopen",down)
    with pytest.raises(RuntimeError,match="3 attempts: exact/source.tar.gz"):
        b.restore_input(row,tmp_path)
    assert len(calls)==3 and not target.exists()


def test_current_source_pins_reconcile_previous_qualified_receipts():
    """Retain source pins rather than downloading/building a second candidate."""
    import re
    from scripts.verify_distribution_lock import norm
    from src.infra.services.document_reader_runtime import OCR_PINS
    root=Path(__file__).resolve().parents[2]
    def read(name):return json.loads((root/name).read_text(encoding="utf-8"))
    def lock(name):
        rows={}
        for line in (root/name).read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):continue
            m=re.fullmatch(r"([\w.-]+)==([^ ]+) --hash=sha256:([a-f0-9]{64})",line)
            assert m and norm(m[1]) not in rows
            rows[norm(m[1])]=(m[2],m[3])
        return rows
    previous=read("docs/internal/SERAPEUMAI_DISTRIBUTION_PYTHON_EVIDENCE.json")
    build=lock("packaging/distribution-build-win-py312.lock")
    incumbent=lock("packaging/distribution-ifc-win-py312.lock")
    controlled=lock("packaging/distribution-ifc-source-win-py312.lock")
    for scope,actual in (("build",build),("ifc",incumbent)):
        expected={norm(k):(v["version"],v["sha256"]) for k,v in previous["hash_locked_inputs"][scope].items()}
        if scope=="build":
            # EV533 previously source-qualified this exact PDF report dependency.
            # Preserve the historical receipt and explicitly reconcile that single admitted delta.
            from scripts.verify_fpdf_distribution_inputs import WHEEL
            assert "fpdf2" not in expected
            expected["fpdf2"]=("2.9.0",WHEEL)
        assert actual==expected
    assert controlled=={**{k:v for k,v in incumbent.items() if k!="ifcopenshell"},"pyparsing":build["pyparsing"]}
    base=read("docs/internal/SERAPEUMAI_CANDIDATE_SOURCE_BUNDLE_MANIFEST.json")["archives"]
    final=read("docs/internal/SERAPEUMAI_EV149_SOURCE_BUNDLE_MANIFEST.json")["archives"]
    ifc=read("packaging/ifc-controlled-source-inputs.json")["archives"]
    from scripts.verify_fpdf_distribution_inputs import SOURCE
    previous_base={r["path"]:r for r in final if not r["path"].startswith("ifc/")}
    assert SOURCE["path"] not in previous_base
    from scripts.prepare_distribution_source_manifest import VULKAN_SOURCES
    assert not ({r["path"] for r in VULKAN_SOURCES}&set(previous_base))
    assert {r["path"]:r for r in base}=={**previous_base,SOURCE["path"]:SOURCE,**{r["path"]:r for r in VULKAN_SOURCES}}
    assert {r["path"]:r["sha256"] for r in final if r["path"].startswith("ifc/")}=={"ifc/"+r["filename"]:r["sha256"] for r in ifc.values()}
    native=read("docs/internal/SERAPEUMAI_OCR_556_NATIVE_EVIDENCE.json")["native_files"]
    assert {k:v["sha256"] for k,v in native.items()}=={k:v for k,v in OCR_PINS.items() if not k.startswith("tessdata/")}
    assert set(OCR_PINS)-set(native)=={"tessdata/eng.traineddata","tessdata/ara.traineddata"}
