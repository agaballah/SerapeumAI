import json,hashlib
import pytest
from scripts.stage_modern_windows_runtime import stage

def test_remove_only_exact_system_files_and_keep_vcruntime(tmp_path):
    app=tmp_path/"app";internal=app/"_internal";internal.mkdir(parents=True)
    names=["api-ms-win-crt-utility-l1-1-0.dll","ucrtbase.dll"]
    rows=[]
    for name in names:
        f=internal/name;f.write_bytes(name.encode())
        rows.append({"path":f"SerapeumAI_Portable/_internal/{name}","sha256":hashlib.sha256(f.read_bytes()).hexdigest(),"bytes":f.stat().st_size})
    keep=internal/"VCRUNTIME140.dll";keep.write_bytes(b"preserve")
    p=tmp_path/"receipt.json";p.write_text(json.dumps({"sdk_runtime_members":rows}))
    (internal/names[1]).write_bytes(b"wrong")
    with pytest.raises(ValueError,match="identity changed"):
        stage(app,p)
    assert (internal/names[0]).exists() and keep.exists()
    (internal/names[1]).write_bytes(names[1].encode())
    assert len(stage(app,p)["removed_system_copies"])==2
    assert keep.read_bytes()==b"preserve"
    assert all(not (internal/n).exists() for n in names)
