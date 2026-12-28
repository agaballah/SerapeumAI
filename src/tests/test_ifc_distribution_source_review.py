"""Authored source packet contract, independent of model or geometry."""
from copy import deepcopy
import pytest
from src.engine.extractors.ifc_distribution_source import validate,FIELD_COUNTS
from src.workers.document_review_operations import validate_operation

def valid():
    c={k:[] for k in FIELD_COUNTS};h="0"*64
    c["elements"]=[[1,"IFCFLOWTERMINAL",h,["0abcdefghijklmnopqrstu","register",None,None,"1"]]]
    c["ports"]=[[2,"IFCDISTRIBUTIONPORT",h,["1abcdefghijklmnopqrstu",None,None,None,"SINK"]]]
    c["ownership"]=[[3,"IFCRELCONNECTSPORTTOELEMENT",h,["2abcdefghijklmnopqrstu",2,1]]]
    return {"schema":"ifc-distribution-authored-review/v1","ifc_schema":"IFC2X3","reader_version":"0.8.5","categories":c,"counts":{k:len(v) for k,v in c.items()},"can_govern_truth":False}

def test_missing_port_wrong_membership_and_duplicate_refusal():
    p=valid();assert validate(p)
    a=deepcopy(p);a["categories"]["ownership"][0][3][1]=88
    with pytest.raises(ValueError,match="connection identity"):validate(a)
    a=deepcopy(p);a["categories"]["ports"][0][0]=1
    with pytest.raises(ValueError,match="packet row"):validate(a)
    a=deepcopy(p);a["can_govern_truth"]=True
    with pytest.raises(ValueError,match="envelope"):validate(a)

def test_packet_budget_and_exact_operation(monkeypatch):
    from src.engine.extractors import ifc_distribution_source as mod
    validate_operation("ifc_material_operation",{"kind":"ifc_distribution_inventory"})
    with pytest.raises(ValueError):validate_operation("ifc_material_operation",{"kind":"ifc_distribution_inventory","model_path":"unsafe"})
    monkeypatch.setattr(mod,"MAX_PACKET_BYTES",8)
    with pytest.raises(ValueError,match="packet budget"):validate(valid())

def test_frozen_worker_held(monkeypatch,tmp_path):
    import sys
    from src.workers.document_review_operations import review_source
    monkeypatch.setattr(sys,"frozen",True,raising=False)
    x=review_source("ifc_material_operation",tmp_path/"source.ifc",{"operation":{"kind":"ifc_distribution_inventory"},"source_sha256":"0"*64,"operation_workspace":str(tmp_path)})
    assert not x.success and "not qualified" in x.diagnostics[0]
