"""Synthetic staging/receipt contract only, not native reader or Windows verification."""
import json,hashlib
from pathlib import Path
import pytest
from scripts import verify_native_delivery_payload as v

def test_native_exact_lookup_and_corresponding_source_gate(tmp_path,monkeypatch):
    app=tmp_path/"app";(app/"native_readers").mkdir(parents=True)
    spec={"rvt":{"version":"0.31.0","crate_count":66},"mpp":{"mpxj_version":"16.11.0","maven_artifacts":[]}}
    (tmp_path/"packaging").mkdir();(tmp_path/"packaging/native-reader-distribution-inputs.json").write_text(json.dumps(spec))
    monkeypatch.setattr(v,"ROOT",tmp_path)
    def write(rel,body=b"fixture"):
        p=app/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(body);return p
    def r(rel):return v.actual(app/rel)
    b=write("native_readers/serapeum-dwg-probe.exe")
    notice=write("third_party/acadrust-dwg-reader/acadrust-0.1/LICENSE")
    ds=tmp_path/"dwg.zip";ds.write_bytes(b"fixture-source");ps=tmp_path/"pair.zip";ps.write_bytes(b"fixture-pair")
    marker={"schema":1,"revision":"efa49d8054bc5de81ad7d025b8f2bba7351def23","contract":"AC1032_CIRCLE_LWPOLYLINE_V1","helper_sha256":v.digest(b)}
    write("native_readers/dwg-native-source-contract.json",json.dumps(marker).encode())
    dwg={"reader_revision":marker["revision"],"native_source_contract":marker["contract"],"cargo_lock_sha256":"daa79906baca88049e9d8ae35616b830ba8f799a48df8f3c5584944d8e63741d","rustc":"rustc 1.91.1 (test)","binary_bytes":b.stat().st_size,"binary_sha256":v.digest(b),"source_sha256":v.digest(ds),"source_bytes":ds.stat().st_size,"packages":[{"name":"acadrust","version":"0.1","notice_files":{"LICENSE":v.digest(notice)}}]}
    dr=write("third_party/acadrust-dwg-reader/DWG-READER-SOURCE-RECEIPT.json",json.dumps(dwg).encode())
    rv="native_readers/serapeum-rvt-reader/";mp="native_readers/mpp/"
    rr=["serapeum-rvt-reader.exe","notices/LICENSE"];mr=["classes/MppReader.class","runtime/bin/java.exe","runtime/legal/java.base/LICENSE","lib/mpxj-16.11.0.jar"]
    for f in rr:write(rv+f)
    for f in mr:write(mp+f)
    pair={"rvt_version":"0.31.0","mpp_version":"16.11.0","rvt_crates":66,"mpp_jars":0,"rvt_files":[{"path":f,**r(rv+f)} for f in rr],"mpp_files":[{"path":f,**r(mp+f)} for f in mr],"corresponding_source_sha256":v.digest(ps),"corresponding_source_bytes":ps.stat().st_size}
    pr=write("third_party/native-readers/native-rvt-mpp-receipt.json",json.dumps(pair).encode())
    baseline=v.verify(app,dr,pr,ds,ps)
    assert baseline["dwg"]["contract"]==marker and baseline["rvt"]["version"]=="0.31.0"
    for target in (b,notice,app/(rv+rr[0]),app/(mp+mr[1]),ds,ps):
        orig=target.read_bytes();target.write_bytes(orig+b"changed")
        with pytest.raises(ValueError):v.verify(app,dr,pr,ds,ps)
        target.write_bytes(orig)
    wrong=write("_internal/native_readers/serapeum-dwg-probe.exe")
    with pytest.raises(ValueError):v.verify(app,dr,pr,ds,ps)
    wrong.unlink()
    extra=write(rv+"unqualified.bin")
    with pytest.raises(ValueError):v.verify(app,dr,pr,ds,ps)
    extra.unlink();assert v.verify(app,dr,pr,ds,ps)==baseline

def test_final_workflow_stages_and_verifies_exact_native_runtime():
    root=Path(__file__).resolve().parents[2]
    workflow=(root/".github/workflows/distribution-installed-candidate.yml").read_text(encoding="utf-8")
    assert workflow.index("scripts/stage_dwg_trial_reader.py")<workflow.index("Compress-Archive -Path dist/SerapeumAI_Portable")
    assert workflow.index("scripts/stage_rvt_mpp_trial_readers.py")<workflow.index("Compress-Archive -Path dist/SerapeumAI_Portable")
    assert workflow.count("scripts/verify_native_delivery_payload.py")==2
    assert "distribution-installed-evidence-only" in workflow
    assert "path: evidence-published/" in workflow
    assert 'binary=app/"native_readers"/"serapeum-dwg-probe.exe"' in (root/"scripts/stage_dwg_trial_reader.py").read_text(encoding="utf-8")

def test_private_builder_reuses_existing_recipe_without_public_upload_or_extra_build():
    from scripts.private_windows_candidate import load_steps,STEPS
    env,rows=load_steps()
    assert tuple(r["name"] for r in rows)==STEPS
    assert env["COMBINED_MANAGED"]=="true" and env["DISTRIBUTION_INPUT_LOCK"]=="true"
    assert sum("cmd /c build_portable.bat" in r["run"] for r in rows)==1
    assert sum("scripts/stage_dwg_trial_reader.py" in r["run"] for r in rows)==1
    assert not any("upload-artifact" in r["run"] for r in rows)
    assert not any("gh api" in r["run"] for r in rows)
