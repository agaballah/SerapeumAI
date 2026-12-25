"""Source-level actual subprocess, receipt tamper and Windows launch contract."""
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch
import pytest
from src.infra.services.document_reader_process import execute_reader,_launch_source,_load_receipt
from src.workers.document_reader_worker import encode,SCHEMA
from src.infra.services.document_reader_runtime import build_manifest,_stage,MANIFEST

def ctx(p):
    return {"doc_id":"d","file_version_id":"v","run_id":"r","source_sha256":hashlib.sha256(p.read_bytes()).hexdigest()}

def test_real_worker_returns_exact_literal_and_only_allowed_context(tmp_path):
    from src.engine.extractors.text_extractor import TextExtractor
    p=tmp_path/"A.txt";p.write_text("Arabic note: اختبار\nDoor width 900 mm")
    expected=TextExtractor().extract(str(p),ctx(p))
    result=execute_reader("text",p,{**ctx(p),"db_root":str(tmp_path/"private"),"unrelated_secret":"never sent"})
    assert result.success and result.metadata["document_reader_process_boundary"]=="DEVELOPMENT_PROCESS_ONLY"
    # Normalized source provenance already carries original hash; compare the
    # entire actual record payload except temporary parser path and metadata.
    assert result.records[0]["data"]["text_content"]==expected.records[0]["data"]["text_content"]
    assert result.records[1]["data"]==expected.records[1]["data"]
    assert "never sent" not in str(result) and "private" not in str(result)
    assert hashlib.sha256(p.read_bytes()).hexdigest()==ctx(p)["source_sha256"]

def test_real_timeout_kills_worker_and_leaves_original(tmp_path):
    p=tmp_path/"A.txt";p.write_text("untouched")
    before=p.read_bytes()
    with pytest.raises(ValueError,match="timed out"):
        execute_reader("text",p,ctx(p),timeout=.0001)
    assert p.read_bytes()==before

def test_actual_failed_worker_exits_without_fallback(tmp_path):
    work=tmp_path/"work";work.mkdir()
    (work/"request.json").write_text("{}")
    with pytest.raises(ValueError,match="process failed"):_launch_source(work,timeout=10)
    assert not (work/"manifest.json").exists()

@pytest.mark.parametrize("variant",["foreign_record","offset_digest","missing_manifest","duplicate_key","input_replaced"])
def test_parent_rejects_worker_receipt_and_source_tampering(tmp_path,monkeypatch,variant):
    p=tmp_path/"Original.txt";p.write_text("literal evidence");before=p.read_bytes()
    def fake(work,timeout):
        req=json.loads((work/"request.json").read_bytes())
        assert set(req["context"])=={"doc_id","file_version_id","run_id","source_sha256"}
        if variant=="missing_manifest":return
        rec={"type":"p6_project" if variant=="foreign_record" else "pdf_page","data":{"page_no":1,"text_content":"literal"}}
        raw=encode(rec)+b"\n"
        (work/"records.ndjson").write_bytes(raw)
        receipt={"schema":SCHEMA,"nonce":req["nonce"],"route":req["route"],"source_sha256":req["context"]["source_sha256"],
                 "success":True,"metadata":{},"diagnostics":[],"record_count":1,"record_bytes":len(raw),
                 "record_sha256":"0"*64 if variant=="offset_digest" else hashlib.sha256(raw).hexdigest()}
        if variant=="duplicate_key":
            (work/"manifest.json").write_bytes(encode(receipt)[:-1]+b',"success":false}')
        else:(work/"manifest.json").write_bytes(encode(receipt))
        if variant=="input_replaced":(work/"input"/req["source_name"]).write_text("changed")
    monkeypatch.setattr("src.infra.services.document_reader_process._launch_source",fake)
    with pytest.raises((ValueError,OSError)):execute_reader("text",p,ctx(p))
    assert p.read_bytes()==before

def test_runtime_manifest_excludes_unlisted_state_and_detects_tampered_install(tmp_path):
    root=tmp_path/"install";root.mkdir();(root/"_internal").mkdir()
    (root/"SerapeumAI.exe").write_bytes(b"fixture executable")
    (root/"_internal"/"module.pyd").write_bytes(b"trusted runtime")
    manifest=build_manifest(root)
    assert {x["path"] for x in manifest["entries"]}=={"SerapeumAI.exe","_internal/module.pyd"}
    # State created after installation is not part of the frozen manifest.
    state=root/"_internal"/".serapeum";state.mkdir();(state/"global.sqlite3").write_bytes(b"private")
    dest=tmp_path/"staged";dest.mkdir();_stage(root,dest)
    assert not (dest/"_internal"/".serapeum").exists()
    assert (dest/"_internal"/"module.pyd").read_bytes()==b"trusted runtime"
    (root/"_internal"/"module.pyd").write_bytes(b"changed runtime")
    other=tmp_path/"staged2";other.mkdir()
    with pytest.raises(ValueError,match="mismatch"):_stage(root,other)

def test_build_manifest_refuses_private_state(tmp_path):
    (tmp_path/"SerapeumAI.exe").write_bytes(b"fixture")
    (tmp_path/"_internal"/".serapeum").mkdir(parents=True)
    (tmp_path/"_internal"/".serapeum"/"global.sqlite3").write_bytes(b"private")
    with pytest.raises(ValueError,match="Unexpected private") :build_manifest(tmp_path)

def test_windows_document_launch_reuses_existing_isolation_contract(tmp_path,monkeypatch):
    from src.infra.services import windows_dwg_isolation as win
    work=tmp_path/"document-read-fixture"/"work";work.mkdir(parents=True);(work/"request.json").write_text("{}")
    shared=tmp_path/"staged";runtime=shared/"runtime";runtime.mkdir(parents=True);exe=runtime/"SerapeumAI.exe";exe.touch()
    monkeypatch.setattr("src.infra.services.document_reader_runtime.staged_runtime",lambda *a:(shared,runtime,exe))
    calls=[]
    monkeypatch.setattr(win,"_launch",lambda *args,**kw:calls.append((args,kw)))
    win.run_document(exe,runtime/"_internal",work,timeout_seconds=17)
    assert len(calls)==1
    args,kw=calls[0]
    assert args[4]==["--document-reader-worker",str(work)] and args[5:]==(17,2048)
    assert kw["shared_runtime_root"]==shared
    # Source contract only; no false claim of an actual Windows token.
