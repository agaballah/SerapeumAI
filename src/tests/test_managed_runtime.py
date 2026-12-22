"""Asset and app-owned provider checks; not a replacement for real installed model proof."""
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock,patch
import pytest

from src.infra.services import managed_runtime as managed


def h(v):
    return hashlib.sha256(v).hexdigest()


def fixture(tmp_path,monkeypatch):
    root=tmp_path/managed.RUNTIME_DIR
    root.mkdir()
    payload={"llama-server.exe":b"fixture-server","ggml.dll":b"fixture-dll",
             "llama-LICENSE":b"notice","qwen-LICENSE":b"model-notice",managed.MODEL_NAME:b"fixture-weight"}
    for name,v in payload.items():(root/name).write_bytes(v)
    monkeypatch.setattr(managed,"RUNTIME_PINS",{k:h(payload[k]) for k in ("llama-server.exe","ggml.dll")})
    monkeypatch.setattr(managed,"LICENSE_PINS",{k:h(payload[k]) for k in ("llama-LICENSE","qwen-LICENSE")})
    monkeypatch.setattr(managed,"MODEL_SHA",h(payload[managed.MODEL_NAME]))
    return root


def test_exact_payload_and_fail_closed_missing_or_altered(tmp_path,monkeypatch):
    root=fixture(tmp_path,monkeypatch)
    assert managed.verify_payload(root)==(root/"llama-server.exe",root/managed.MODEL_NAME)
    (root/"ggml.dll").write_bytes(b"tampered")
    with pytest.raises(ValueError,match="integrity"):
        managed.verify_payload(root)
    (root/"ggml.dll").write_bytes(b"fixture-dll")
    (root/"extra.dll").write_bytes(b"unexpected")
    with pytest.raises(ValueError,match="unexpected"):
        managed.verify_payload(root)
    (root/"extra.dll").unlink()
    (root/managed.MODEL_NAME).unlink()
    holder=managed.ManagedRuntime(tmp_path)
    with patch("subprocess.Popen") as child:
        holder.start(timeout=1)
        child.assert_not_called()
    assert not holder.ready and "missing" in holder.reason.lower()


def test_runtime_overlay_overrides_external_project_config_and_never_persists(monkeypatch):
    config={"runtime":{"selected_provider":"ollama"},"lm_studio":{"url":"https://external.test:1234","enabled":True,"autostart_server":True},
            "models":{"chat":{"model":"unknown"}}}
    active=managed.ManagedRuntime(Path("."))
    active.url="http://127.0.0.1:19499";active.token="session-only"
    active.ready=True
    active.process=MagicMock()
    active.process.poll.return_value=None
    monkeypatch.setattr(managed,"_SESSION",active)
    resolved=managed.apply_config(config)
    assert resolved["lm_studio"]["url"]==active.url and not resolved["lm_studio"]["autostart_server"]
    assert resolved["models"]["chat"]["model"]==managed.ALIAS and resolved["lm_studio"]["tokens"]=={}
    assert config["lm_studio"]["url"].startswith("https://") and "tokens" not in config["lm_studio"]
    from src.infra.adapters.lm_studio_service import LMStudioService
    cfg=SimpleNamespace(get_section=lambda k:resolved.get(k,{}))
    with patch.object(LMStudioService,"_ensure_server_running"):
        client=LMStudioService(cfg)
    assert client._get_headers()["Authorization"]=="Bearer session-only"
    active.process.poll.return_value=1
    with patch("src.infra.adapters.lm_studio_service.local_request") as outbound:
        with pytest.raises(RuntimeError,match="No external fallback"):
            client._request("POST","/v1/chat/completions",json_body={"messages":[]})
        outbound.assert_not_called()
    with pytest.raises(RuntimeError,match="No external fallback"):
        active.require_live()
    held=managed.apply_config(config)
    assert held["runtime"]["selected_provider"]=="local_review_only" and not held["lm_studio"]["enabled"]


def test_stage_source_integrity_and_exact_member_copy(tmp_path,monkeypatch):
    import zipfile
    from scripts import stage_managed_runtime as stager
    root=fixture(tmp_path,monkeypatch)
    runtime=tmp_path/"runtime.zip"
    with zipfile.ZipFile(runtime,"w") as z:
        for file in managed.RUNTIME_PINS:z.write(root/file,file)
        z.writestr("unnecessary.exe",b"not installed")
    monkeypatch.setattr(stager,"RUNTIME_ZIP_SHA",h(runtime.read_bytes()))
    monkeypatch.setattr(stager,"RUNTIME_PINS",managed.RUNTIME_PINS)
    monkeypatch.setattr(stager,"LICENSE_PINS",managed.LICENSE_PINS)
    monkeypatch.setattr(stager,"MODEL_SHA",managed.MODEL_SHA)
    dest=tmp_path/"staged"
    assert stager.stage(runtime,root/managed.MODEL_NAME,root/"llama-LICENSE",root/"qwen-LICENSE",dest)==dest
    assert not (dest/"unnecessary.exe").exists()
    assert managed.verify_payload(dest)
    with pytest.raises(ValueError,match="absent"):
        stager.stage(runtime,root/managed.MODEL_NAME,root/"llama-LICENSE",root/"qwen-LICENSE",dest)
