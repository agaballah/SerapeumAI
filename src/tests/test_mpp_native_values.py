"""Native fixed task values preserve raw code and explicit absent dates."""
from datetime import datetime
from src.engine.extractors.mpp_native_values import decode_source_observation,FIELDS_V2,LEGACY_FIELDS


def test_native_timestamp_exact_local_source_and_sentinel():
    d=(datetime(2026,12,24)-datetime(1983,12,31)).days
    ticks=8*600+15*10+2
    value=(d<<16)|ticks
    assert decode_source_observation("scheduled_start",{"value":value})["value_iso"]=="2026-12-24T08:15:12"
    assert decode_source_observation("actual_finish",{"value":-1})["status"]=="SOURCE_NULL_DAY_CODE"
    assert decode_source_observation("deadline",{"value":(d<<16)|65535})["status"]=="SOURCE_TIME_UNRESOLVED"
    assert decode_source_observation("deadline",{"value":(d<<16)|14400})["value_iso"] is None


def test_native_units_values_not_guesses():
    assert decode_source_observation("start_slack",{"value":-1200})["tenths_minute"]==-1200
    assert decode_source_observation("remaining_duration",{"value":0})["tenths_minute"]==0
    assert decode_source_observation("constraint_type_code",{"value":4})["value"]==4
    assert set(LEGACY_FIELDS)<set(FIELDS_V2)
    assert FIELDS_V2["scheduled_start"]==(35,4,19)
