"""Failure and evidence-envelope checks for the portable IFC subprocess."""
import json
import subprocess
from pathlib import Path
from src.engine.extractors.ifc_extractor import IFCExtractor

def fixture(tmp_path):
    base=tmp_path/"native_readers"/"ifc"
    base.mkdir(parents=True)
    (base/"python.exe").touch()
    (base/"read_ifc.py").touch()
    original=tmp_path/"source.ifc"
    original.write_bytes(b"IFC source fixture")
    return original

def test_missing_reader_holds(tmp_path):
    source=tmp_path/"file.ifc"
    source.write_bytes(b"original")
    result=IFCExtractor()._extract_isolated(str(source),tmp_path)
    assert not result.success and not result.records
    assert "missing" in result.diagnostics[0]

def test_reader_native_exit_and_timeout_hold(tmp_path,monkeypatch):
    monkeypatch.setattr("src.engine.extractors.ifc_extractor._ifc_os_isolation_required",lambda:False)
    source=fixture(tmp_path)
    class Exit:
        returncode=9
        def wait(self,timeout=None): return self.returncode
    monkeypatch.setattr(subprocess,"Popen",lambda *args,**kwargs:Exit())
    result=IFCExtractor()._extract_isolated(str(source),tmp_path)
    assert not result.success and not result.records and "exited 9" in result.diagnostics[0]
    class Timeout(Exit):
        killed=False
        def wait(self,timeout=None):
            if not self.killed: raise subprocess.TimeoutExpired("reader",timeout)
            return -9
        def kill(self): self.killed=True
    process=Timeout()
    monkeypatch.setattr(subprocess,"Popen",lambda *args,**kwargs:process)
    result=IFCExtractor()._extract_isolated(str(source),tmp_path)
    assert process.killed and not result.success and not result.records and "timed out" in result.diagnostics[0]
    assert source.read_bytes()==b"IFC source fixture"

def test_reader_exact_payload_and_version_hold(tmp_path,monkeypatch):
    monkeypatch.setattr("src.engine.extractors.ifc_extractor._ifc_os_isolation_required",lambda:False)
    source=fixture(tmp_path)
    payload={"records":[{"type":"ifc_entity_count","data":{"Count":1}}],"success":True,
             "metadata":{"ifc_reader_version":"0.8.5","ifc_schema":"IFC4"},"diagnostics":[]}
    class Success:
        returncode=0
        def wait(self,timeout=None): return 0
    monkeypatch.setenv("SERAPEUM_TEST_PRIVATE_TOKEN","dummy-not-for-child")
    monkeypatch.setenv("PYTHONPATH","dummy-not-for-child")
    def spawn(args,**kwargs):
        assert "SERAPEUM_TEST_PRIVATE_TOKEN" not in kwargs["env"] and "PYTHONPATH" not in kwargs["env"]
        assert Path(kwargs["env"]["HOME"]).resolve()==Path(kwargs["cwd"]).resolve()
        assert Path(args[0]).is_relative_to(tmp_path/"native_readers"/"ifc")
        assert args[-2]==str(source.resolve())
        Path(args[-1]).write_text(json.dumps(payload),encoding="utf-8")
        return Success()
    monkeypatch.setattr(subprocess,"Popen",spawn)
    result=IFCExtractor()._extract_isolated(str(source),tmp_path)
    assert result.success and result.records==payload["records"]
    assert result.metadata["ifc_execution"]=="ISOLATED_CPYTHON"
    assert result.metadata["quantity_status"]=="RAW_SOURCE_NOT_VALIDATED"
    payload["metadata"]["ifc_reader_version"]="unexpected"
    result=IFCExtractor()._extract_isolated(str(source),tmp_path)
    assert not result.success and not result.records


def test_windows_ifc_isolation_failure_has_no_unrestricted_fallback(tmp_path,monkeypatch):
    source=fixture(tmp_path)
    monkeypatch.setattr("src.engine.extractors.ifc_extractor._ifc_os_isolation_required",lambda:True)
    def denied(*args,**kwargs):
        assert Path(args[2]).read_bytes()==source.read_bytes()
        assert Path(args[2]).parent.name=="work"
        raise RuntimeError("isolation unavailable")
    monkeypatch.setattr("src.infra.services.windows_dwg_isolation.run_ifc",denied)
    def forbidden(*args,**kwargs):
        raise AssertionError("Unrestricted reader may not be launched")
    monkeypatch.setattr(subprocess,"Popen",forbidden)
    result=IFCExtractor()._extract_isolated(str(source),tmp_path)
    assert not result.success and not result.records
    assert "no unrestricted fallback" in result.diagnostics[0]
    assert source.read_bytes()==b"IFC source fixture"
