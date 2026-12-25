from decimal import Decimal
from src.application.services.quantity_register_review import classify, intent
G="0"+"a"*21
H="0"+"b"*21
def rows(q=10,g=G):return [{"row":2,"guid":g,"quantity":q}]
def model(unit="m²",value="10.001",status="AUTHORED_VALUE_UNIT_VERIFIED"):
    return {G:{"product_step":1,"occurrence_quantities":[{"set_name":"Set","quantity_name":"Q","status":status,"normalized_unit":unit,"normalized_value":value}]}}
def compare(r=None,n=None,unit="m²",factor="1",tol=".001"):
    return classify(r if r is not None else rows(),n if n is not None else model(),"Set","Q",unit,Decimal(factor),Decimal(tol))
def test_equal_tolerance_and_clear_difference():
    assert compare()[0]["state"]=="WITHIN_SELECTED_TOLERANCE"
    a=compare(n=model(value="10.0011"))[0];assert a["state"]=="DIFFERS" and a["difference_si"]=="0.0011"
def test_duplicate_or_invalid_or_missing_guid():
    assert {x["state"] for x in compare(r=rows()+rows())}=={"HOLD_DUPLICATE_ID"}
    assert compare(r=rows(g="n/a"))[0]["state"]=="HOLD_INVALID_ID"
    assert compare(r=rows(g=H))[0]["state"]=="HOLD_MODEL_ID_MISSING"
def test_incompatible_and_ambiguous_native_quantity():
    assert compare(n=model(unit="m³"))[0]["state"]=="HOLD_UNIT_OR_VALUE"
    n=model();n[G]["occurrence_quantities"]*=2
    assert compare(n=n)[0]["state"]=="HOLD_MISSING_OR_AMBIGUOUS_QUANTITY"
def test_source_types_and_conversion():
    assert compare(r=rows(q="10"))[0]["state"]=="HOLD_NON_NUMERIC_SOURCE"
    assert compare(r=rows(q=-1))[0]["state"]=="HOLD_INVALID_QUANTITY"
    assert compare(r=rows(q=10000000),factor=".000001")[0]["state"]=="WITHIN_SELECTED_TOLERANCE"
def test_no_inferred_or_incomplete_command():
    assert not intent('Review quantity register in "x.xlsx"')
