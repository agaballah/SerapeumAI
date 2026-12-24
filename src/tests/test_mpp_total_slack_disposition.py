import pytest
from src.engine.extractors.mpp_native_values import total_slack_source_disposition

ABSENT="NOT_DECLARED_IN_CAPTURED_TASK_MAPS"
DECLARED="FIELD_DECLARED_REVIEW_ONLY"

def task(total=None):
    return {"fields":{"total_slack":total,"start_slack":{"value":0},"finish_slack":{"value":0},"actual_start":{"value":0}}}

def test_declared_absent_is_not_a_failed_literal_read_or_derived_total():
    r=total_slack_source_disposition(ABSENT,[task(),task()],["unread-task"])
    assert r["status"]=="NOT_DECLARED_IN_CAPTURED_SOURCE_MAPS_CALCULATION_REQUIRED"
    assert r["native_literal_count"]==0 and r["held_task_rows"]==1
    assert r["start_slack_source_count"]==r["finish_slack_source_count"]==2
    assert not r["calculated_or_converted_value_is_native"] and not r["can_govern_schedule"]

def test_declared_unread_is_open_and_zero_literal_is_present():
    assert total_slack_source_disposition(DECLARED,[task(),task({"value":0})])["literal_extraction_disposition"]=="OPEN_EXTRACTION_HOLD"
    assert total_slack_source_disposition(DECLARED,[task({"value":0})])["native_literal_count"]==1
    assert total_slack_source_disposition(DECLARED,[task({"value":0})])["literal_extraction_disposition"]=="PRESENT_REVIEW_ONLY"
    with pytest.raises(ValueError):total_slack_source_disposition(ABSENT,[task({"value":0})])
    with pytest.raises(ValueError):total_slack_source_disposition("UNKNOWN",[task()])
