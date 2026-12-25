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
    with pytest.raises(ValueError,match="Missing pre-removal"):
        stage(app,p)
    assert all((internal/n).exists() for n in names)
    from src.infra.services.document_reader_runtime import build_manifest
    (app/"SerapeumAI.exe").write_bytes(b"fixture")
    build_manifest(app)
    assert len(stage(app,p)["removed_system_copies"])==2
    assert keep.read_bytes()==b"preserve"
    assert all(not (internal/n).exists() for n in names)

def test_modern_windows_prunes_only_exact_worker_manifest_entries(tmp_path):
    from src.infra.services.document_reader_runtime import build_manifest,_stage,MANIFEST
    app=tmp_path/"app";internal=app/"_internal";internal.mkdir(parents=True)
    (app/"SerapeumAI.exe").write_bytes(b"fixture")
    runtime=internal/"VCRUNTIME140.dll";runtime.write_bytes(b"required runtime")
    oscopy=internal/"ucrtbase.dll";oscopy.write_bytes(b"verified old OS copy")
    row={"path":"SerapeumAI_Portable/_internal/ucrtbase.dll",
         "sha256":hashlib.sha256(oscopy.read_bytes()).hexdigest(),"bytes":oscopy.stat().st_size}
    receipt=tmp_path/"receipt.json";receipt.write_text(json.dumps({"sdk_runtime_members":[row]}))
    manifest=build_manifest(app)
    invalid=json.loads((app/MANIFEST).read_text())
    invalid["entries"][-1]["sha256"]="0"*64
    (app/MANIFEST).write_text(json.dumps(invalid))
    with pytest.raises(ValueError,match="manifest system copy identity changed"):
        stage(app,receipt)
    assert oscopy.exists()
    (app/MANIFEST).write_text(json.dumps(manifest))
    # A file placed after the initial manifest must not become trusted.
    (internal/"unlisted.dll").write_bytes(b"untrusted")
    result=stage(app,receipt)
    assert result["document_worker_manifest_entries"]==2
    final=json.loads((app/MANIFEST).read_text())
    assert final["entries"]==[e for e in manifest["entries"] if e["path"]!="_internal/ucrtbase.dll"]
    dest=tmp_path/"worker";dest.mkdir()
    _stage(app,dest)
    assert (dest/"_internal/VCRUNTIME140.dll").read_bytes()==runtime.read_bytes()
    assert not (dest/"_internal/unlisted.dll").exists()
    assert not (dest/"_internal/ucrtbase.dll").exists()
