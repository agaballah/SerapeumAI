import hashlib
import json
from pathlib import Path
import pytest
from scripts.preflight_private_windows_inputs import stage_nsis,verify_dll_analysis

def test_all_44_actual_toc_source_identities_before_compile(tmp_path):
    root = Path(__file__).resolve().parents[2]
    rows = json.loads((root / "docs/internal/SERAPEUMAI_MS_RUNTIME_PROVENANCE_RECEIPT.json").read_text())["sdk_runtime_members"]
    binaries = []
    for row in rows:
        source = tmp_path / row["basename"]
        data = row["basename"].encode()
        source.write_bytes(data)
        row["bytes"], row["sha256"] = len(data), hashlib.sha256(data).hexdigest()
        binaries.append((row["basename"], str(source), "BINARY"))
    receipt, out = tmp_path / "receipt.json", tmp_path / "analysis.json"
    receipt.write_text(json.dumps({"sdk_runtime_members":rows}))
    assert verify_dll_analysis(binaries, receipt, out)["observed_count"] == 44
    Path(binaries[0][1]).write_bytes(b"changed")
    with pytest.raises(ValueError,match="differ before"):
        verify_dll_analysis(binaries,receipt,out)
    assert json.loads(out.read_text())["status"] == "HOLD"
    Path(binaries[0][1]).write_bytes(rows[0]["basename"].encode())
    with pytest.raises(ValueError,match="differ before"):
        verify_dll_analysis(binaries[:-1],receipt,out)
    with pytest.raises(ValueError,match="Unexpected/duplicate"):
        verify_dll_analysis(binaries+[binaries[0]],receipt,out)

def test_nsis_changed_zip_fails_before_extract(tmp_path):
    candidate=tmp_path/"bad.zip"
    candidate.write_bytes(b"unqualified archive")
    destination=tmp_path/"compiler"
    with pytest.raises(ValueError,match="identity changed"):
        stage_nsis(candidate,destination)
    assert not destination.exists()
