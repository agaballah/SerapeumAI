from decimal import Decimal
import pytest
from src.application.services.drawing_quantity_inputs import (
    _explicit_dimension_mm,PAIRED_WRITTEN_STATUS,validate_rectangle)
from src.application.services.engineering_review_state import explicit_draft_approval_hold

@pytest.mark.parametrize("literal,value",[("11'","3352.8"),('19\'6"',"5943.6"),('17′9″',"5410.2"),("12 ft 3 in","3733.8"),('8"',"203.2"),("2.5 m","2500")])
def test_explicit_unit_values(literal,value):
    assert _explicit_dimension_mm(literal)==Decimal(value)

@pytest.mark.parametrize("literal",["11","11-6",'11\'12"','0\'','MAX 5m','11 1/2"','11.5\'6"','1001m'])
def test_unresolved_or_invalid_measurement_holds(literal):
    with pytest.raises(ValueError):_explicit_dimension_mm(literal)

def test_exact_same_note_pair_and_authority_hold():
    a={"status":PAIRED_WRITTEN_STATUS,"field":"length","file_version_id":"v","page_no":1,"source_manifest_sha256":"sha",
       "selection":{"region_user_points":[1,2,3,4]},"named_note":{"literal":"ROOM 11' x 15'"},"selection_scope":"review",
       "number":{"source_char_range":[1,4]}}
    b={**a,"field":"width","number":{"source_char_range":[7,10]}}
    inputs=[{"field":"length","receipt":a},{"field":"width","receipt":b}]
    validate_rectangle(inputs)
    assert explicit_draft_approval_hold({"inputs":inputs})
    b["selection"]={"region_user_points":[5,6,7,8]}
    with pytest.raises(ValueError,match="same exact selected paired note"):validate_rectangle(inputs)
