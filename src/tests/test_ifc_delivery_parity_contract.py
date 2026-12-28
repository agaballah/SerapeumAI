"""The historical IFC projection is not interchangeable with source graph rows."""
import copy
import hashlib
import json
import os
from pathlib import Path
import pytest
from scripts.check_ifc_sidecar_candidate import gold, verify, DUPLEX_GRAPH, DUPLEX_TOTAL
from scripts.check_ifc_controlled_source import verify_literal_evidence
from scripts.stage_controlled_ifc_package import verify_parity, FIXTURE_SHA, SCHEMAS


def test_current_parity_receipt_requires_both_whole_source_lanes(tmp_path):
    p = tmp_path / "proof.json"
    proof = {"status":"PASS", "records":DUPLEX_TOTAL, "legacy_records":2540,
             "source_graph":[DUPLEX_GRAPH, DUPLEX_GRAPH], "literal_evidence_matches":[396,396],
             "independent_ids":94, "publisher_example":"PASS", "fixture_sha256":FIXTURE_SHA,
             "schemas":{s:[1.0,2.0,3.0] for s in SCHEMAS}, "version":"0.0.0"}
    p.write_text(json.dumps(proof))
    assert verify_parity(p) == proof
    for bad in (dict(proof,records=2540),dict(proof,source_graph=[DUPLEX_GRAPH]),
                dict(proof,legacy_records=2539),dict(proof,literal_evidence_matches=[396,395])):
        p.write_text(json.dumps(bad))
        with pytest.raises(ValueError,match="parity"):
            verify_parity(p)


@pytest.mark.skipif(not os.environ.get("SERAPEUM_DUPLEX_PARITY_ACTUAL"),
                    reason="Exact pinned original and actual source-host sidecar output required")
def test_actual_independent_duplex_graph_and_tamper_guards():
    base = Path(os.environ["SERAPEUM_DUPLEX_PARITY_ACTUAL"])
    source = (base/"duplex.ifc").read_bytes()
    records = json.loads((base/"current-ifc.json").read_text())["records"]
    expected = gold(source)
    assert verify(records,expected,source) == DUPLEX_GRAPH
    assert verify_literal_evidence(records,source) == 396
    i = next(i for i,row in enumerate(records) if row["type"]=="ifc_source_graph_chunk")
    with pytest.raises(AssertionError):
        verify(records[:i]+records[i+1:],expected,source)
    with pytest.raises(AssertionError):
        verify(records[1:],expected,source)
    for target,value in (("byte_start", -1),("statement", "#1=INVALID();")):
        altered=copy.deepcopy(records[i])
        altered["data"]["raw"]["records"][0][target]=value
        # A recalculated digest alone cannot pass an independently authored source oracle.
        altered["data"]["chunk_sha256"]=hashlib.sha256(json.dumps(altered["data"]["raw"],ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
        with pytest.raises(AssertionError):
            verify(records[:i]+[altered]+records[i+1:],expected,source)
