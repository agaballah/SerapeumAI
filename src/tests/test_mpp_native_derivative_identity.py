import pytest
from src.engine.extractors.mpxj_wrapper import NS, compare_native_derivative_identities

def section(name,child,ids):
    xml=f'<{name} xmlns="{NS[1:-1]}">'+''.join(f'<{child}><UID>{i}</UID></{child}>' for i in ids)+f'</{name}>'
    return {"data":{"record_kind":"raw_xml_section","source_kind":"MPP_DERIVATIVE","raw":{"tag":NS+name,"xml":xml}}}

def native(kind,uid):
    return {"data":{"record_kind":kind,"source_uid":uid}}

def test_source_vs_derivative_identities_not_unioned():
    rows=[section("Assignments","Assignment",["1","3","3","4",""]),native("mpp_native_assignment_field","1"),
          native("mpp_native_assignment_field","2"),native("mpp_native_assignment_field","3")]
    got=compare_native_derivative_identities(rows,{"mpp_native_assignments_status":"REVIEW_ONLY"})
    assert got["assignments"]=={"status":"SOURCE_AND_DERIVATIVE_REVIEW_ONLY","native_count":3,"derivative_count":5,
         "matched_unique_id_count":1,"native_only_ids":["2"],"derivative_only_ids":["4"],
         "ambiguous_derivative_ids":["3"],"missing_derivative_uid_count":1}
    assert got["resources"]["status"]=="NATIVE_IDENTITY_UNAVAILABLE"

def test_checked_empty_native_rows_do_not_bless_derivative():
    got=compare_native_derivative_identities([section("Assignments","Assignment",["7"])],{"mpp_native_assignments_status":"REVIEW_ONLY"})
    assert got["assignments"]["native_count"]==0 and got["assignments"]["derivative_only_ids"]==["7"]

def test_ambiguous_native_rows_are_held():
    with pytest.raises(ValueError,match="ambiguous"):
        compare_native_derivative_identities([native("mpp_native_assignment_field","2"),native("mpp_native_assignment_field","2")],
                                              {"mpp_native_assignments_status":"REVIEW_ONLY"})

def test_resource_and_calendar_are_separate():
    rows=[section("Resources","Resource",["12"]),section("Calendars","Calendar",["1"]),
         native("mpp_native_resource_field","12"),native("mpp_native_calendar_link","1"),native("mpp_native_calendar_link","2")]
    got=compare_native_derivative_identities(rows,{"mpp_native_resource_calendar_status":"REVIEW_ONLY"})
    assert got["resources"]["matched_unique_id_count"]==1
    assert got["calendars"]["native_only_ids"]==["2"]
    assert got["assignments"]["status"]=="NATIVE_IDENTITY_UNAVAILABLE"
