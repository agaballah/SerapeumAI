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
    # Large selected-profile build staging may explicitly hard-link the
    # verified model to avoid redundant multi-GB copies; default stays copied.
    import os
    linked=tmp_path/"linked-stage"
    assert stager.stage(runtime,root/managed.MODEL_NAME,root/"llama-LICENSE",root/"qwen-LICENSE",linked,link_model=True)==linked
    assert os.path.samefile(root/managed.MODEL_NAME,linked/managed.MODEL_NAME)
    assert managed.verify_payload(linked)
    with pytest.raises(ValueError,match="absent"):
        stager.stage(runtime,root/managed.MODEL_NAME,root/"llama-LICENSE",root/"qwen-LICENSE",dest)


def test_managed_authenticated_openai_contract_never_probes_native_management(tmp_path,monkeypatch):
    """Auth middleware can return 401 for an unknown route before routing it.

    A verified app-owned runtime has one known API, not an LM Studio admin API.
    Never interpret its 401 as evidence that native model management exists.
    """
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    import json
    from src.infra.adapters.lm_studio_service import LMStudioService
    from src.infra.adapters.llm_service import LLMService
    from src.utils.hardening import llm_circuit, CircuitState
    seen=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def send_json(self,status,data):
            blob=json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(blob)))
            self.end_headers();self.wfile.write(blob)
        def do_GET(self):
            auth=self.headers.get("Authorization")=="Bearer session-only"
            seen.append(("GET",self.path,auth))
            if not auth: return self.send_json(401,{"error":"unauthorized"})
            if self.path=="/v1/models": return self.send_json(200,{"data":[{"id":managed.ALIAS}]})
            return self.send_json(404,{"error":"not found"})
        def do_POST(self):
            auth=self.headers.get("Authorization")=="Bearer session-only"
            seen.append(("POST",self.path,auth))
            if not auth: return self.send_json(401,{"error":"unauthorized"})
            if self.path!="/v1/chat/completions": return self.send_json(404,{"error":"not found"})
            payload=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert payload["model"]==managed.ALIAS and payload["response_format"]["type"]=="json_schema"
            return self.send_json(200,{"choices":[{"message":{"content":'{"ok":true}'}}],"usage":{}})
    server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    worker=Thread(target=server.serve_forever,daemon=True);worker.start()
    active=managed.ManagedRuntime(Path("."))
    active.url=f"http://127.0.0.1:{server.server_port}";active.token="session-only";active.ready=True
    active.process=MagicMock();active.process.poll.return_value=None
    monkeypatch.setattr(managed,"_SESSION",active)
    cfg_data=managed.apply_config({})
    class Config:
        def get_section(self,key):return cfg_data.get(key,{})
        def get(self,key,default=None):
            node=cfg_data
            for part in key.split("."):
                if not isinstance(node,dict):return default
                node=node.get(part,default)
            return node
    cfg=Config()
    monkeypatch.setattr("src.infra.config.configuration_manager.get_config",lambda:cfg)
    monkeypatch.setattr(llm_circuit,"state",CircuitState.CLOSED)
    monkeypatch.setattr(llm_circuit,"failure_count",0)
    try:
        client=LMStudioService(cfg)
        contract=client.get_runtime_contract()
        assert not contract["native_rest"] and not contract["native_chat"] and not contract["native_model_management"],contract
        assert contract["openai_models"]==[managed.ALIAS]
        assert client.get_status()["loaded"]
        from src.infra.persistence.database_manager import DatabaseManager
        db=DatabaseManager(str(tmp_path/"project"),project_id="p")
        library=DatabaseManager(str(tmp_path/"library"),db_name="global.sqlite3")
        service=LLMService(db=db,global_db=library)
        result=service.chat_json(system="Transport check",user="Test only",
            schema={"type":"object","properties":{"ok":{"type":"boolean"}},"required":["ok"],"additionalProperties":False},
            enforce_transport_schema=True,task_type="universal")
        assert result=={"ok":True}
        assert ("POST","/v1/chat/completions",True) in seen
        assert not any(path.startswith("/api/") for _,path,_ in seen),seen
        active.process.poll.return_value=1
        count=len(seen)
        with pytest.raises(RuntimeError,match="No external fallback"):
            client.get_runtime_contract(force_refresh=True)
        assert len(seen)==count
        db.close_all_connections();library.close_all_connections()
    finally:
        server.shutdown();server.server_close();worker.join(timeout=2)


def test_selected_coordinator_profile_exact_assets_and_memory_gate(tmp_path,monkeypatch):
    import os,zipfile
    from scripts import stage_managed_runtime as stager
    import psutil
    root=fixture(tmp_path,monkeypatch)
    (root/managed.MODEL_NAME).unlink()
    (root/managed.SELECTED_MODEL_NAME).write_bytes(b"selected-model")
    (root/"qwen-LICENSE").write_bytes(b"selected-model-license")
    (root/"quantization-README.md").write_bytes(b"quantizer-notice")
    monkeypatch.setattr(managed,"SELECTED_MODEL_SHA",h(b"selected-model"))
    monkeypatch.setattr(managed,"SELECTED_MODEL_LICENSE_SHA",h(b"selected-model-license"))
    monkeypatch.setattr(managed,"SELECTED_QUANT_NOTICE_SHA",h(b"quantizer-notice"))
    assert managed.verify_payload(root)==(root/"llama-server.exe",root/managed.SELECTED_MODEL_NAME)
    selected=managed.model_profile(managed.SELECTED_MODEL_NAME)
    assert selected["context"]==8192 and selected["extra_args"]==["--reasoning","off"]
    assert selected["min_available_gib"]==11
    monkeypatch.setattr(psutil,"virtual_memory",lambda:SimpleNamespace(available=10*1024**3))
    with pytest.raises(ValueError,match="Not enough available RAM"):
        managed.require_memory_headroom(selected)
    if os.name=="nt":
        holder=managed.ManagedRuntime(tmp_path)
        with patch("subprocess.Popen") as child:
            holder.start(timeout=1)
            child.assert_not_called()
        assert not holder.ready and "Not enough available RAM" in holder.reason
    monkeypatch.setattr(psutil,"virtual_memory",lambda:SimpleNamespace(available=12*1024**3))
    managed.require_memory_headroom(selected)
    # Both models may not coexist, and the notice cannot be missing or altered.
    (root/managed.MODEL_NAME).write_bytes(b"other")
    with pytest.raises(ValueError,match="unexpected"):
        managed.verify_payload(root)
    (root/managed.MODEL_NAME).unlink()
    (root/"quantization-README.md").unlink()
    with pytest.raises(ValueError,match="missing"):
        managed.verify_payload(root)
    (root/"quantization-README.md").write_bytes(b"quantizer-notice")
    runtime=tmp_path/"runtime.zip"
    with zipfile.ZipFile(runtime,"w") as z:
        for file in managed.RUNTIME_PINS:z.write(root/file,file)
    monkeypatch.setattr(stager,"RUNTIME_ZIP_SHA",h(runtime.read_bytes()))
    monkeypatch.setattr(stager,"RUNTIME_PINS",managed.RUNTIME_PINS)
    dest=tmp_path/"staged-selected"
    args=(runtime,root/managed.SELECTED_MODEL_NAME,root/"llama-LICENSE",root/"qwen-LICENSE",dest)
    with pytest.raises(ValueError,match="notice is required"):
        stager.stage(*args,profile="qwen35-9b")
    assert not dest.exists()
    assert stager.stage(*args,profile="qwen35-9b",quantization_notice=root/"quantization-README.md")==dest
    assert managed.verify_payload(dest)[1].name==managed.SELECTED_MODEL_NAME
    active=managed.ManagedRuntime(tmp_path);active.context_tokens=8192
    active.url="http://127.0.0.1:19499";active.ready=True;active.process=MagicMock();active.process.poll.return_value=None
    monkeypatch.setattr(managed,"_SESSION",active)
    assert managed.apply_config({})["models"]["n_ctx"]==8192
