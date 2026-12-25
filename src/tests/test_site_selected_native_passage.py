import pytest
from src.application.services.engineering_site_draft_workflow import _selection,_selected_pdf_source
from src.application.services.engineering_review_state import explicit_draft_approval_hold

def test_explicit_source_passage_preserves_dimensions_and_legacy_command():
    q='Draft inspection request for "curb" at "Area A" from "Spec.pdf" page 3 note "Curb height is 6\" unless otherwise specified."'
    r=_selection(q)
    assert r[:4]==("U06","curb","Area A","Spec.pdf")
    assert r[4]=={"page":3,"quote":'Curb height is 6" unless otherwise specified.'}
    assert _selection('Draft inspection request for "Door D-01" at "Level 1" from "Spec.txt"')[4] is None

def test_explicit_passage_cannot_omit_requested_item_or_sentence_end():
    for selection in ({"page":1,"quote":"A different object is required."},
                      {"page":1,"quote":"Curb and gutter incomplete"},
                      {"page":0,"quote":"Curb and gutter is required."}):
        with pytest.raises(ValueError):_selected_pdf_source(None,"p","curb and gutter","site.pdf",selection)

def test_selected_passage_review_cannot_authorize_issue():
    assert explicit_draft_approval_hold({"result":{"comparison_scope":"SELECTED_NATIVE_PDF_SITE_DRAFT"}})
