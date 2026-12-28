"""Exact source-only MSPDI projection controls; genuine whole-source proof EV541."""
import pytest
from src.engine.builders.mspdi_source_facts import candidate_projection

def row(i,k,u,v):return {"ordinal":i,"record_kind":k,"source_uid":u,"source_kind":"MSPDI_SOURCE","raw":v}

def test_mspdi_projection_retains_empty_unknown_and_external_source_identity():
    rows=[row(0,"project","",{"fields":{"Name":"Fixture"}}),
          row(1,"task","5",{"raw_fields":{"UID":"5","Name":"","Critical":"","TotalSlack":""}}),
          row(2,"relation","5",{"successor_uid":"5","raw_fields":{"PredecessorUID":"9","CrossProject":"1","LinkLag":"","LagFormat":"19"}}),
          row(3,"calendar","1",{"fields":{"UID":"1","Name":"Example"},"weekdays":[],"raw_xml":"<Calendar/>"}),
          row(4,"raw_xml_section","0",{"xml":"<Resources/>"}),row(5,"raw_xml_root","root",{"tag":"Project"})]
    coverage,counts=candidate_projection(rows)
    d=coverage[1][1];assert d["authored_fields"]["Name"]=="" and d["float_status"]=="NOT_RECORDED"
    assert d["critical_indicator_status"]=="AUTHORED_EMPTY_FIELD" and "FreeSlack" not in d["authored_fields"]
    assert coverage[2][1]["xml_locator"]=="/m:Project/m:Tasks/m:Task[1]/m:PredecessorLink[1]"
    assert coverage[2][1]["endpoint_state"]=="UNRESOLVED_OR_EXTERNAL_REFERENCE_HOLD"
    assert coverage[3][1]["effective_calendar"]=="NOT_ESTABLISHED"
    assert len(coverage)==4 and counts["raw_xml_section"]==1

@pytest.mark.parametrize("bad",[row(2,"task","5",{"raw_fields":{"UID":"5"}}),row(2,"relation","7",{"successor_uid":"7","raw_fields":{"PredecessorUID":"5"}})])
def test_mspdi_projection_rejects_duplicate_or_wrong_parent(bad):
    with pytest.raises(ValueError):
        candidate_projection([row(0,"project","",{"fields":{"Name":"Fixture"}}),row(1,"task","5",{"raw_fields":{"UID":"5"}}),bad])
