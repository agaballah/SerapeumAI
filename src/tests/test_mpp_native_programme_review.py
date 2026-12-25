"""Hermetic byte-envelope and native/converted programme review controls."""
import struct,copy
import pytest
from src.application.services.mpp_programme_review import _task_rows
from src.engine.extractors.mpp_native_values import FIELDS_V2,total_slack_source_disposition

def _record(uid):
    def value(name,f,width,category,off,n):
        raw=bytearray(28);struct.pack_into("<H",raw,4,off);struct.pack_into("<i",raw,12,188743680+f);struct.pack_into("<HH",raw,20,category,width)
        return {"stream":"   114/TBkndTask/FixedData","size_bytes":width,"value":n,"offset":100+off,
                "bytes_hex":int(n).to_bytes(width,"little",signed=width==4).hex(),
                "field_map":{"map_record_hex":raw.hex(),"field_id":188743680+f,"block":0,"category":category,"size_bytes":width,"data_offset":off}}
    fields={k:None for k in FIELDS_V2}
    fields["scheduled_duration"]=value("scheduled_duration",29,4,3,8,600)
    fields["free_slack"]=value("free_slack",21,4,3,12,0)
    return {"uid":str(uid),"id":1,"fixed_data_start":100,"fixed_data_end":140,
            "native_uid":value("native_uid",86,4,3,0,uid),"native_id":value("native_id",23,4,3,4,1),"fields":fields}

def test_native_task_receipt_exact_bytes_and_total_slack_absence():
    t=_record(15);receipt={"tasks":[{"uid":"15"}],"native_fixed":{
            "tasks":[t],"held_uids":[],"status":"MPP_NATIVE_FIXED_SOURCE_REVIEW_ONLY","field_contract":2,"project_storage":"   114",
            "total_slack_map_status":"NOT_DECLARED_IN_CAPTURED_TASK_MAPS"}}
    fixed,rows=_task_rows(receipt)
    assert rows[0]["fields"]["scheduled_duration"]["decoded_source_observation"]["tenths_minute"]==600
    assert rows[0]["fields"]["total_slack"] is None
    assert total_slack_source_disposition(fixed["total_slack_map_status"],rows)["native_literal_count"]==0
    bad=copy.deepcopy(receipt);bad["native_fixed"]["tasks"][0]["fields"]["scheduled_duration"]["value"]=999
    with pytest.raises(ValueError,match="bytes or map"): _task_rows(bad)
    bad=copy.deepcopy(receipt);bad["native_fixed"]["held_uids"]=["15"]
    with pytest.raises(ValueError,match="identity accounting"): _task_rows(bad)

def test_native_current_intent_never_silently_computes_or_compares():
    from src.application.services.engineering_schedule_workflow import schedule_current_intent,schedule_revision_intent
    assert schedule_current_intent('Review the native activities and float limits of "Highway.mpp".')
    assert not schedule_current_intent('Do not review the schedule "Highway.mpp".')
    assert schedule_revision_intent('Compare previous schedule revision "Highway.mpp"')
    assert not schedule_current_intent('Compare previous schedule revision "Highway.mpp"')
