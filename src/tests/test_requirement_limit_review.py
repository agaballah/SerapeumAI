import pytest
from src.application.services.requirement_limit_review import evaluate

def select(p,r,pl,rl,criterion="clear width"):
    return {"criterion":criterion,"project_quote":p,"reference_quote":r,"project_literal":pl,"reference_literal":rl,"basis_confirmation":"ENGINEER_EXPLICIT_SAME_CRITERION_AND_BASIS"}

def test_exact_inclusive_bound_direction_and_units():
    a=evaluate(select("Minimum clear width 900 mm","Clear width 32 inches minimum","900 mm","32 inches"))
    assert a["relation"]=="WITHIN_SELECTED_NUMERICAL_BOUND" and a["project_minus_reference"]=="0.0872"
    b=evaluate(select("Minimum clear width 800 mm","Clear width 32 inches minimum","800 mm","32 inches"))
    assert b["relation"]=="OUTSIDE_SELECTED_NUMERICAL_BOUND" and b["project_minus_reference"]=="-0.0128"
    c=evaluate(select("Maximum clearance 13 mm","Clearance shall not exceed 12 mm","13 mm","12 mm",criterion="clearance"))
    assert c["relation"]=="OUTSIDE_SELECTED_NUMERICAL_BOUND" and c["project_minus_reference"]=="0.001"
    d=evaluate(select("Exactly 1000 mm opening","Opening equal to 1 m","1000 mm","1 m",criterion="opening"))
    assert d["relation"]=="WITHIN_SELECTED_NUMERICAL_BOUND" and d["project_minus_reference"]=="0"
    assert not all(x["approval_allowed"] for x in (a,b,c,d))

@pytest.mark.parametrize("p,r,pl,rl,criterion",[
 ("Nominal door width 36 inches","Clear door width 32 inches minimum","36 inches","32 inches","door width"),
 ("Minimum clear width 800 mm","Clear width 32 inches (815 mm) minimum","800 mm","32 inches","clear width"),
 ("Minimum clear width 32 inches","Maximum clear width 36 inches","32 inches","36 inches","clear width"),
 ("Clear width 32 inches","Clear width 32 inches minimum if conditions apply","32 inches","32 inches","clear width"),
 ("Clear width 32 inches","Clear width 32 inches minimum and 36 inches maximum","32 inches","32 inches","clear width"),
 ("Clear width 32 inches","Clear width 20 m2 minimum","32 inches","20 m2","clear width")])
def test_unsupported_scope_and_ambiguity_hold(p,r,pl,rl,criterion):
    with pytest.raises(ValueError):evaluate(select(p,r,pl,rl,criterion))

def test_incomplete_explicit_limit_request_does_not_fall_back_to_generic_review():
    from src.application.services.requirement_limit_review import intent,_selection
    q='Check applicable requirement limit "clear width"'
    assert intent(q)
    with pytest.raises(ValueError,match="explicitly confirm"): _selection(q)
