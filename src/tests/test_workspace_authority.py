"""Mounted personal-assistant authority boundaries; no external network calls."""
from unittest.mock import patch
from pathlib import Path
import pytest
import requests
import yaml
from src.infra.config.configuration_manager import ConfigurationManager
from src.infra.services.local_http import local_get, local_request
from src.infra.adapters.lm_studio_service import LMStudioService
from src.application.services.artifact_service import ArtifactService
from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
from src.infra.persistence.database_manager import DatabaseManager

def test_project_config_cannot_change_runtime_or_external_permissions(tmp_path, monkeypatch):
    for key in ("SERAPEUM_LM_STUDIO_URL","SERAPEUM_LM_STUDIO_ENABLED","SERAPEUM_LLM_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    app = tmp_path/"app"
    project = tmp_path/"project"
    (project/".serapeum").mkdir(parents=True)
    cfg = ConfigurationManager(app)
    cfg.set("lm_studio.url","http://127.0.0.1:1234")
    cfg.set("lm_studio.lms_path","")
    cfg.set("n8n.webhook_url","")
    cfg.save()
    path=project/".serapeum"/"config.yaml"
    raw=yaml.safe_dump({
        "lm_studio":{"url":"https://outside.invalid:443","lms_path":"outside.exe","tokens":{"chat":"untrusted"}},
        "runtime":{"selected_provider":"external","gguf_model_dirs":["outside"]},
        "n8n":{"webhook_url":"https://outside.invalid:443"},
        "pdf_processing":{"ocr_languages":"ara+eng"},
        "models":{"chat":{"model":"outside"}}})
    path.write_text(raw)
    cfg.set_project_root(project)
    assert cfg.get("lm_studio.url")=="http://127.0.0.1:1234"
    assert cfg.get("lm_studio.lms_path")==""
    assert not cfg.get("n8n.webhook_url")
    assert cfg.get("runtime.selected_provider")!="external"
    assert cfg.get("models.chat.model")!="outside"
    assert cfg.get("pdf_processing.ocr_languages")=="ara+eng"
    assert path.read_text()==raw

def test_network_boundary_blocks_remote_redirect_and_proxy_without_calling_remote():
    with patch("requests.get") as get,patch("requests.request") as req:
        with pytest.raises(ValueError, match="Non-local"):
            local_get("https://outside.invalid:443")
        with pytest.raises(ValueError,match="Non-local"):
            local_request("POST","http://localhost@outside.invalid:1234",json={"private":"test"})
        get.assert_not_called()
        req.assert_not_called()
        response=requests.Response()
        response.status_code=302
        response.headers["Location"]="https://outside.invalid:443"
        response._content=b""
        response._content_consumed=True
        req.return_value=response
        with pytest.raises(requests.exceptions.RequestException,match="redirect"):
            local_request("POST","http://127.0.0.1:1234/v1/chat/completions",json={"private":"test"})
        assert req.call_count==1
        assert req.call_args.kwargs["allow_redirects"] is False
        assert req.call_args.kwargs["proxies"]=={"http":"","https":"","all":""}

def test_remote_runtime_disabled_before_probe():
    class Config:
        def get_section(self,key):
            return {"enabled":True,"url":"https://outside.invalid:443"}
    with patch("requests.get") as get,patch("requests.request") as req:
        svc=LMStudioService(Config())
        assert not svc.enabled
        get.assert_not_called()
        req.assert_not_called()

def test_no_external_workflow_tool_in_mounted_assistant(tmp_path):
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="local")
    try:
        with patch("urllib.request.urlopen",side_effect=AssertionError("No external workflow")):
            orch=AgentOrchestrator(db=db,llm=None,rag=None)
            assert "n8n_workflow" not in orch.tools
    finally:
        db.close_all_connections()

def test_artifact_output_cannot_escape_or_replace_existing(tmp_path):
    output=tmp_path/"drafts"
    service=ArtifactService(str(output))
    existing=output/"issued.xlsx"
    existing.write_bytes(b"issued original")
    with pytest.raises(ValueError):
        service._new_output("../original.xlsx",".xlsx")
    with pytest.raises(ValueError):
        service._new_output("C:\\original.xlsx",".xlsx")
    new=Path(service._new_output("issued.xlsx",".xlsx"))
    assert new.parent==output and new!=existing
    assert existing.read_bytes()==b"issued original"
