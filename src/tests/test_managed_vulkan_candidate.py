"""EV566 source-level exact runtime admission/refusal; no inference or hardware claim."""
import hashlib
import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from src.infra.services import managed_runtime as managed
from scripts import stage_managed_runtime as stage


def h(v):return hashlib.sha256(v).hexdigest()


def test_exact_notice_and_source_archive_contract():
    repo=Path(__file__).resolve().parents[2]
    notices=repo/"packaging/third_party/managed-vulkan-candidate"
    assert {p.name for p in notices.iterdir()}==set(managed.VULKAN_NOTICE_PINS)
    assert all(h((notices/n).read_bytes())==d for n,d in managed.VULKAN_NOTICE_PINS.items())
    manifest=json.loads((repo/"docs/internal/SERAPEUMAI_CANDIDATE_SOURCE_BUNDLE_MANIFEST.json").read_text(encoding="utf-8"))
    rows=[x for x in manifest["archives"] if x["path"].startswith("managed-vulkan/")]
    assert len(rows)==5 and len(manifest["archives"])==76
    assert all(x["bytes"]>0 and len(x["sha256"])==64 and x["url"].startswith("https://codeload.github.com/") for x in rows)


def test_vulkan_staging_and_strict_pins(tmp_path,monkeypatch):
    import zipfile
    core={"llama-server.exe":b"server"}
    backend={"ggml-vulkan.dll":b"vulkan"}
    notices={"vulkan-license":b"license"}
    model=b"selected"; old={"llama-LICENSE":b"llama","qwen-LICENSE":b"qwen","quantization-README.md":b"quant"}
    pins=lambda d:{k:h(v) for k,v in d.items()}
    monkeypatch.setattr(managed,"RUNTIME_PINS",pins(core));monkeypatch.setattr(stage,"RUNTIME_PINS",pins(core))
    monkeypatch.setattr(managed,"VULKAN_PINS",pins({**backend,**notices}))
    monkeypatch.setattr(stage,"VULKAN_BACKEND_PINS",pins(backend));monkeypatch.setattr(stage,"VULKAN_NOTICE_PINS",pins(notices))
    monkeypatch.setattr(managed,"LICENSE_PINS",{"llama-LICENSE":h(old["llama-LICENSE"])})
    monkeypatch.setattr(managed,"SELECTED_MODEL_LICENSE_SHA",h(old["qwen-LICENSE"]))
    monkeypatch.setattr(managed,"SELECTED_QUANT_NOTICE_SHA",h(old["quantization-README.md"]))
    monkeypatch.setattr(managed,"SELECTED_MODEL_SHA",h(model))
    src=tmp_path/"notices";src.mkdir()
    for n,v in notices.items():(src/n).write_bytes(v)
    for n,v in old.items():(tmp_path/n).write_bytes(v)
    m=tmp_path/managed.SELECTED_MODEL_NAME;m.write_bytes(model)
    z=tmp_path/"runtime.zip"
    with zipfile.ZipFile(z,"w") as f:
        for n,v in {**core,**backend,"llama-fit-params.exe":b"not shipped"}.items():f.writestr(n,v)
    monkeypatch.setattr(stage,"VULKAN_ZIP_SHA",h(z.read_bytes()))
    dest=tmp_path/"staged"
    args=(z,m,tmp_path/"llama-LICENSE",tmp_path/"qwen-LICENSE",dest)
    assert stage.stage(*args,profile="qwen35-9b",quantization_notice=tmp_path/"quantization-README.md",vulkan_notices=src)==dest
    assert not (dest/"llama-fit-params.exe").exists()
    assert managed.verify_payload(dest)[1]==dest/managed.SELECTED_MODEL_NAME
    (dest/"vulkan-license").write_bytes(b"tamper")
    with pytest.raises(ValueError,match="integrity"):managed.verify_payload(dest)
    (dest/"vulkan-license").unlink()
    with pytest.raises(ValueError,match="unexpected"):managed.verify_payload(dest)


def test_backend_uses_only_qualified_gpu_or_unchanged_cpu_floor(tmp_path,monkeypatch):
    import psutil
    profile=managed.model_profile(managed.SELECTED_MODEL_NAME)
    (tmp_path/"ggml-vulkan.dll").touch()
    monkeypatch.setattr(psutil,"virtual_memory",lambda:SimpleNamespace(available=8*2**30))
    monkeypatch.setattr(managed,"vulkan_gpu_snapshot",lambda:(6144,6800))
    assert managed.select_runtime_backend(tmp_path,profile)=="vulkan"
    for ram,vram in ((6143,6800),(6144,6799)):
        monkeypatch.setattr(managed,"vulkan_gpu_snapshot",lambda:(ram,vram))
        with pytest.raises(ValueError,match="11 GiB"):managed.select_runtime_backend(tmp_path,profile)
    monkeypatch.setattr(managed,"vulkan_gpu_snapshot",lambda:(_ for _ in ()).throw(ValueError("unknown")))
    with pytest.raises(ValueError,match="11 GiB"):managed.select_runtime_backend(tmp_path,profile)
    monkeypatch.setattr(psutil,"virtual_memory",lambda:SimpleNamespace(available=11*2**30))
    assert managed.select_runtime_backend(tmp_path,profile)=="cpu"


def test_gpu_snapshot_exact_single_profile_not_guess(monkeypatch):
    import psutil
    monkeypatch.setattr(psutil,"virtual_memory",lambda:SimpleNamespace(available=7*2**30))
    for text in ("NVIDIA GeForce RTX 4060 Laptop GPU, 7957, 7400","NVIDIA GeForce RTX 4060, 8192, 7300"):
        monkeypatch.setattr(subprocess,"run",lambda *a,**kw:SimpleNamespace(stdout=text))
        assert managed.vulkan_gpu_snapshot()[0]==7168
    for text in ("NVIDIA GeForce RTX 4070, 8192, 7400","NVIDIA GeForce RTX 4060, 4096, 4000","NVIDIA GeForce RTX 4060, 8192, 7400\nNVIDIA GeForce RTX 4060, 8192, 7400","invalid"):
        monkeypatch.setattr(subprocess,"run",lambda *a,**kw:SimpleNamespace(stdout=text))
        with pytest.raises(ValueError):managed.vulkan_gpu_snapshot()


def test_owned_guard_fail_closed_without_retry(tmp_path,monkeypatch):
    r=managed.ManagedRuntime(tmp_path)
    proc=MagicMock();proc.poll.return_value=None
    r.ready=True;r.process=proc;r._guard_stop=threading.Event()
    monkeypatch.setattr(managed,"vulkan_gpu_snapshot",lambda:(2559,1854))
    r._guard_vulkan(proc)
    assert r._guard_failed and not r.ready and not r.can_start_or_live()
    proc.terminate.assert_called_once()
    r.suspend_for_source()
    assert not r._restart_permitted
    with pytest.raises(RuntimeError,match="No external fallback"):r.ensure_started()

def test_exact_same_launch_and_real_profile_qualification(tmp_path):
    profile=managed.model_profile(managed.SELECTED_MODEL_NAME)
    opts=managed.runtime_launch_options(tmp_path,profile,"vulkan")
    assert opts==["--device","Vulkan0","-ngl","auto","--fit","on","--fit-target","1024",
                 "--fit-ctx","8192","-c","8192","-np","1","-t","4","--reasoning","off","--load-mode","dio","-lv","4"]
    log="using device Vulkan0 (NVIDIA GeForce RTX 4060 Laptop GPU)\n(load_mode = dio)\noffloaded 33/33 layers to GPU\nn_ctx = 8192\ninitializing, n_slots = 1, n_ctx_slot = 8192"
    assert managed.qualified_vulkan_startup(log)
    for bad in (log.replace("33/33","25/33"), log.replace("8192","4096"),log.replace("4060","4070"),log+"\nfalling back to buffered I/O"):
        assert not managed.qualified_vulkan_startup(bad)
    assert managed.runtime_launch_options(tmp_path,profile,"cpu")==["-ngl","0","-c","8192","-t","4","--reasoning","off"]
    (tmp_path/"ggml-vulkan.dll").touch()
    assert managed.runtime_launch_options(tmp_path,profile,"cpu")[:2]==["--device","none"]

def test_final_source_bundle_merger_requires_all_exact_new_sources():
    from scripts.prepare_distribution_source_manifest import validate_base
    repo=Path(__file__).resolve().parents[2]
    manifest=json.loads((repo/"docs/internal/SERAPEUMAI_CANDIDATE_SOURCE_BUNDLE_MANIFEST.json").read_text(encoding="utf-8"))
    validate_base(manifest)
    row=next(x for x in manifest["archives"] if x["path"].startswith("managed-vulkan/"))
    row["sha256"]="0"*64
    with pytest.raises(ValueError,match="Vulkan"):validate_base(manifest)
