"""Source-selected interpretation regression; actual full project benchmark separately."""
from types import SimpleNamespace
from src.application.services import task_interpretation as ti
from src.application.services.mounted_chat_runtime import is_engineering_chat_query,run_mounted_chat_query

BOOK="Clinic Schedule.xlsx"
MODEL="Clinic Model.ifc"
def setup(monkeypatch):
    db=SimpleNamespace(project_id="P",root_dir="/tmp/fixture")
    rows=[{"name":BOOK,"file_ext":".xlsx","file_version_id":"w"},{"name":MODEL,"file_ext":".ifc","file_version_id":"i"}]
    monkeypatch.setattr(ti,"_sources",lambda db,p,exts:[r for r in rows if r["file_ext"][1:] in exts])
    def select(db,p,selectors):
        picked=[]
        for name,ext in selectors:
            m=[r for r in rows if r["name"].casefold()==name.casefold() and r["file_ext"]=="."+ext]
            if len(m)!=1:raise ValueError("Select exact current source")
            picked.extend(m)
        return picked
    monkeypatch.setattr(ti,"_exact_review_files",select)
    return db,rows

def test_natural_identity_routes_and_ui_hint(monkeypatch):
    db,_=setup(monkeypatch)
    q=f'Can you compare the COBie rooms in {BOOK} with the IFC model {MODEL} and show discrepancies?'
    r=ti.interpret_bounded_review_request(db,"P",q,review_only=True)
    assert r["canonical_request"]==f'Review COBie spaces in "{BOOK}" against IFC "{MODEL}".'
    assert r["selection"]["file_version_ids"]==["w","i"]
    assert is_engineering_chat_query(q)
    r=ti.interpret_bounded_review_request(db,"P",f'طابق أبواب COBie في "{BOOK}" مع نموذج IFC "{MODEL}"',review_only=True)
    assert 'Review COBie doors' in r["canonical_request"]

def test_explicit_parameters_not_inferred(monkeypatch):
    db,_=setup(monkeypatch)
    monkeypatch.setattr(ti,"_quantity_options",lambda *a:{"status":"CLARIFICATION_REQUIRED","answer":"Choose exact quantity scope"})
    q=f'Compare recorded room areas in "{BOOK}" with "{MODEL}".'
    assert ti.interpret_bounded_review_request(db,"P",q,review_only=True)["status"]=="CLARIFICATION_REQUIRED"
    q=f'Compare recorded quantities in "{BOOK}" on sheet "Space" using ID "ExtIdentifier" and values "GrossArea", unit from "Facility" H2 against IfcSpace in "{MODEL}" using "GSA Space Areas" / "GSA BIM Area", tolerance 0.001 SI.'
    r=ti.interpret_bounded_review_request(db,"P",q,review_only=True)
    assert r["route"]=="BOUNDED_QUANTITY_REGISTER" and r["canonical_request"].endswith('tolerance 0.001 SI; selected source comparison only.')
    assert r["selection"]["file_version_ids"]==["w","i"]

def test_unknown_extra_actions_and_no_general_bypass(monkeypatch):
    db,_=setup(monkeypatch)
    for q in (f'Compare COBie rooms in "missing.xlsx" with "{MODEL}".',f'Compare COBie rooms in "{BOOK}" with "{MODEL}" and approve all.',f'Do not review COBie rooms in "{BOOK}" with "{MODEL}".',f'Compare COBie rooms in "{BOOK}" with "{MODEL}" and "Other.pdf".'):
        assert ti.interpret_bounded_review_request(db,"P",q,review_only=True)["status"]=="CLARIFICATION_REQUIRED"
    assert ti.interpret_bounded_review_request(db,"P","Calculate a complete project takeoff.",review_only=True) is None
    assert ti.interpret_bounded_review_request(db,"P","What is the project scope?",review_only=True)["status"]=="GUIDANCE"
    assert ti.interpret_bounded_review_request(db,"P","What is the project scope?",review_only=False) is None

def test_polite_export_exact_and_no_hidden_scope(monkeypatch):
    db,_=setup(monkeypatch)
    q="Please export the latest engineering review as Word and Excel."
    r=ti.interpret_bounded_review_request(db,"P",q,review_only=True)
    assert r["canonical_request"]=="export the latest engineering review as Word and Excel."
    assert ti.interpret_bounded_review_request(db,"P",q+" Send it to my client.",review_only=True) is None

def test_programme_alias_requires_one_exact_selected_source(monkeypatch):
    db,rows=setup(monkeypatch)
    rows.append({"name":"Programme.xml","file_ext":".xml","file_version_id":"p"})
    q='Can you check the recorded programme "Programme.xml" for missing dependencies?'
    r=ti.interpret_bounded_review_request(db,"P",q,review_only=True)
    assert r["canonical_request"]=='Review current programme "Programme.xml".' and r["selection"]["file_version_ids"]==["p"]
    assert ti.interpret_bounded_review_request(db,"P",'Review the schedule "Programme.xml" and send it.',review_only=True)["status"]=="CLARIFICATION_REQUIRED"
