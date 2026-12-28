import json
import hashlib
from pathlib import Path
import pytest
from scripts.stage_controlled_ifc_package import stage,SCHEMAS,REVISION,FIXTURE_SHA,FAMILIES,DUPLEX_TOTAL,DUPLEX_GRAPH

def test_source_overlay_requires_full_parity_and_exact_bytes(tmp_path):
    root=tmp_path/"candidate";pkg=root/"ifcopenshell";pkg.mkdir(parents=True)
    (pkg/"__init__.py").write_text("version='0.0.0'")
    dll=pkg/"_ifcopenshell_wrapper.pyd";dll.write_bytes(b"test-native")
    (pkg/"schema.dll").write_bytes(b"test-schema")
    native=tmp_path/"native.json"
    native.write_text(json.dumps([{"path":"ifcopenshell/"+p.name,"sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"bytes":p.stat().st_size} for p in (dll,pkg/"schema.dll")]))
    parity=tmp_path/"parity.json"
    proof={"status":"PASS","records":DUPLEX_TOTAL,"legacy_records":2540,"source_graph":[DUPLEX_GRAPH,DUPLEX_GRAPH],"literal_evidence_matches":[396,396],"independent_ids":94,"publisher_example":"PASS","fixture_sha256":FIXTURE_SHA,"schemas":{s:[1.0,2.0,3.0] for s in SCHEMAS},"version":"0.0.0"}
    parity.write_text(json.dumps(proof))
    inputs=tmp_path/"inputs.json";inputs.write_text(json.dumps({"source_revision":REVISION,"archives":{k:{} for k in FAMILIES}}))
    notices=tmp_path/"notices"
    for name in ("ifc/COPYING","ifc/COPYING.LESSER","boost/LICENSE_1_0.txt","zstd/LICENSE","mvd/LICENSE","simple_spf/LICENSE","eigen/COPYING.MPL2"):
        f=notices/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(name)
    packages=tmp_path/"packages";dest=tmp_path/"output"
    proof["records"]=2539;parity.write_text(json.dumps(proof))
    with pytest.raises(ValueError,match="parity"):
        stage(root,parity,native,inputs,inputs,notices,packages,dest)
    proof["records"]=DUPLEX_TOTAL;parity.write_text(json.dumps(proof))
    dll.write_bytes(b"altered")
    with pytest.raises(ValueError,match="identity"):
        stage(root,parity,native,inputs,inputs,notices,packages,dest)
    dll.write_bytes(b"test-native")
    result=stage(root,parity,native,inputs,inputs,notices,packages,dest)
    assert result["source_revision"]==REVISION
    assert (packages/"ifcopenshell"/dll.name).read_bytes()==b"test-native"
    assert (dest/"source-built-ifc-receipt.json").is_file()
    with pytest.raises(ValueError,match="Incumbent package"):
        stage(root,parity,native,inputs,inputs,notices,packages,tmp_path/"other")


def test_only_disposable_engine_reader_guard_is_patched(tmp_path):
    from scripts.prepare_controlled_ifc_app import prepare
    parity=tmp_path/"parity.json"
    proof={"status":"PASS","records":DUPLEX_TOTAL,"legacy_records":2540,"source_graph":[DUPLEX_GRAPH,DUPLEX_GRAPH],"literal_evidence_matches":[396,396],"independent_ids":94,"publisher_example":"PASS","fixture_sha256":FIXTURE_SHA,"schemas":{s:[1.0,2.0,3.0] for s in SCHEMAS},"version":"0.0.0"}
    parity.write_text(json.dumps(proof))
    engine=tmp_path/"reader.py"
    original=b'def read(meta):\n    return meta.get("ifc_reader_version") != "0.8.5"\n'
    engine.write_bytes(original)
    assert prepare(engine,parity)=="0.0.0"
    assert engine.read_bytes()==original.replace(b'"0.8.5"',b'"0.0.0"')
    with pytest.raises(ValueError,match="incumbent"):
        prepare(engine,parity)
