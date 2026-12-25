"""Review must retain ambiguity at visual boundaries and missing calendar weeks."""
from datetime import date
from src.application.services.printed_programme_week_review import compare_spans,date_bands

BANDS={date(2025,1,6):(10,20),date(2025,1,13):(20,30),date(2025,1,27):(30,40)}

def task(uid,start,finish):
    return {"uid":uid,"start":start,"finish":finish}

def span(a,b):return {"x_points":[a,b],"pixels":[1,2,3,4]}

def test_one_exact_name_multiple_separated_week_candidates():
    candidates=[task("a","2025-01-07","2025-01-09"),task("b","2025-01-14","2025-01-16")]
    r=compare_spans([span(12,16),span(22,26)],candidates,BANDS)
    assert r["status"]=="WEEK_BAND_NAME_CANDIDATES" and r["candidate_uids"]==["a","b"]
    assert r["printed_activity_dates_inferred"] is False

def test_outer_envelope_boundary_stays_held():
    # 17–21 is close to next week. Do not hide another possible candidate
    # just because its inner uncertainty margin is not satisfied.
    r=compare_spans([span(17.5,19)], [task("a","2025-01-07","2025-01-09"),task("b","2025-01-14","2025-01-16")],BANDS)
    assert r["status"]=="HOLD_WEEK_BAND_UNRESOLVED" and r["candidate_uids"]==[]
    assert r["spans"][0]["candidate_uids"]==["a","b"]
    r=compare_spans([span(7.5,16)], [task("a","2025-01-07","2025-01-09")],BANDS)
    assert not r["candidate_uids"]

def test_source_schedule_crossing_hidden_week_cannot_be_date_matched():
    c=task("cross","2025-01-13","2025-01-27")
    assert date_bands(c,BANDS) is None
    r=compare_spans([span(22,36)],[c],BANDS)
    assert r["status"]=="HOLD_WEEK_BAND_UNRESOLVED" and r["uncompared_native_uids"]==["cross"]

def test_two_visible_spans_cannot_select_same_native_candidate():
    r=compare_spans([span(12,14),span(15,17)],[task("a","2025-01-07","2025-01-09")],BANDS)
    assert r["status"]=="HOLD_WEEK_BAND_UNRESOLVED" and r["candidate_uids"]==[]
