"""Review-only decoding of explicit native MPP task fixed-map fields."""
from datetime import datetime, timedelta

LEGACY_FIELDS={"free_slack":(21,4,3),"start_slack":(438,4,3),"finish_slack":(439,4,3),
               "total_slack":(22,4,3),"scheduled_duration":(29,4,3),
               "actual_duration_units_code":(181,2,2),"duration_units_code":(152,2,2)}
# IDs and category codes measured in the explicit MPP9/12/14 field maps,
# named according to the pinned MPXJ MPPTaskField/FieldMap source. The
# primary 35/36 fields are scheduled dates; manual displayed dates can
# use another block and are not conflated with these.
EXTENDED_FIELDS={
    "constraint_type_code":(17,2,2),"constraint_date":(18,4,19),"priority":(25,2,2),
    "actual_duration":(28,4,3),"remaining_duration":(31,4,3),
    "percent_complete":(32,2,2),"percent_work_complete":(33,2,2),
    "scheduled_start":(35,4,19),"scheduled_finish":(36,4,19),
    "early_start":(37,4,19),"early_finish":(38,4,19),
    "late_start":(39,4,19),"late_finish":(40,4,19),
    "actual_start":(41,4,19),"actual_finish":(42,4,19),
    "created_date":(93,4,19),"resume_date":(99,4,19),"stop_date":(100,4,19),
    "outline_level":(249,2,2),"calendar_uid":(401,4,3),"deadline":(437,4,19),
}
FIELDS_V2={**LEGACY_FIELDS,**EXTENDED_FIELDS}
_DURATION={"free_slack","start_slack","finish_slack","total_slack","scheduled_duration","actual_duration","remaining_duration"}


def decode_source_observation(name,obs):
    """Retain literal integer/bytes; decode only a measured source representation."""
    v=obs["value"]
    if FIELDS_V2[name][2]==19:
        raw=v&0xffffffff;days=raw>>16;tick=raw&65535
        out={"encoding":"MPP_LOCAL_TIMESTAMP_DAYS_1983_12_31_AND_TENTH_MINUTE","days":days,"tenths_minute_since_midnight":tick}
        if days in (0,1,65535):
            return {**out,"status":"SOURCE_NULL_DAY_CODE","value_iso":None}
        # Never manufacture midnight from an unset time word.
        if tick==65535 or tick>=14400:
            return {**out,"status":"SOURCE_TIME_UNRESOLVED","value_iso":None}
        date=datetime(1983,12,31)+timedelta(days=days,seconds=tick*6)
        if days<100 and date.second:
            return {**out,"status":"SOURCE_DATE_UNRESOLVED","value_iso":None}
        return {**out,"status":"NATIVE_LOCAL_TIMESTAMP_REVIEW_ONLY","value_iso":date.isoformat()}
    if name in _DURATION:
        return {"encoding":"SIGNED_TENTHS_MINUTE","status":"NATIVE_INTEGER_REVIEW_ONLY","tenths_minute":v}
    return {"encoding":"NATIVE_INTEGER_CODE","status":"NATIVE_INTEGER_REVIEW_ONLY","value":v}


def total_slack_source_disposition(map_status, rows, held_uids=()):
    """Distinguish a source-map absence from a declared but unread field.

    Only call after the native field receipt and identity/row byte envelopes
    have been validated. A derivative TotalSlack is never used here.
    """
    declared_status="FIELD_DECLARED_REVIEW_ONLY"
    absent_status="NOT_DECLARED_IN_CAPTURED_TASK_MAPS"
    if map_status not in (declared_status,absent_status):
        raise ValueError("Unrecognized total slack source map disposition")
    values=sum(row["fields"].get("total_slack") is not None for row in rows)
    if map_status==absent_status and values:
        raise ValueError("Native totals conflict with absent field map")
    n=len(rows)
    held=len(held_uids)
    start=sum(row["fields"].get("start_slack") is not None for row in rows)
    finish=sum(row["fields"].get("finish_slack") is not None for row in rows)
    actual=sum(row["fields"].get("actual_start") is not None for row in rows)
    if map_status==absent_status:
        status="NOT_DECLARED_IN_CAPTURED_SOURCE_MAPS_CALCULATION_REQUIRED"
        raw_acceptance="NOT_APPLICABLE_TO_LITERAL_FIELD_EXTRACTION_IN_THIS_MAP"
    elif values==n and not held and n:
        status="NATIVE_LITERAL_FIELDS_RETAINED_REVIEW_ONLY"
        raw_acceptance="PRESENT_REVIEW_ONLY"
    else:
        status="DECLARED_NATIVE_FIELD_HAS_UNREAD_VALUES"
        raw_acceptance="OPEN_EXTRACTION_HOLD"
    return {"status":status,"literal_extraction_disposition":raw_acceptance,"native_literal_count":values,
            "identified_task_rows":n,"held_task_rows":held,"start_slack_source_count":start,
            "finish_slack_source_count":finish,"actual_start_source_count":actual,
            "calculated_or_converted_value_is_native":False,"can_govern_schedule":False}
