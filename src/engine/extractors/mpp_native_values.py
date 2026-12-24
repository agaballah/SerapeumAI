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
