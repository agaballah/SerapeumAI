"""Literal STEP evidence is independent of native numeric rendering."""
from pathlib import Path
import pytest
from src.engine.extractors.ifc_extractor import _exact_step_statements, IFCExtractor


def test_exact_step_records_preserve_lexemes_and_ignore_quoted_ids(tmp_path):
    p=tmp_path/"source.ifc"
    first=b"#23  = IFCQUANTITYAREA('A;#77=NO;it''s quoted',$,$,17.936236749999939);"
    second=b"#24\n= IFCRECTANGLEPROFILEDEF(.AREA.,$, #5,\n 5.8090000000000037,2.2299999999999529);"
    p.write_bytes(b"ISO-10303-21;\n/* #23=INVALID; */\n"+first+second+b"\nEND-ISO-10303-21;")
    assert _exact_step_statements(p,{23,24})=={23:first.decode(),24:second.decode()}
    with pytest.raises(ValueError,match="missing"):
        _exact_step_statements(p,{77})
    p.write_bytes(first+b"\n"+first)
    with pytest.raises(ValueError,match="Duplicate"):
        _exact_step_statements(p,{23})


@pytest.mark.parametrize("fixture_name",["geometry","quantity"])
def test_actual_ifc_extraction_retains_source_statement(tmp_path,fixture_name):
    pytest.importorskip("ifcopenshell")
    if fixture_name=="geometry":
        from src.tests.test_ifc_geometry_review import fixture
    else:
        from src.tests.test_ifc_quantity_review import fixture
    p=tmp_path/"model.ifc"
    fixture(p)
    raw=p.read_bytes()
    result=IFCExtractor().extract(str(p))
    assert result.success,result.diagnostics
    seen=set()
    for record in result.records:
        d=record["data"]
        for quantity in d.get("NativeQuantityEvidence",{}).get("occurrence_quantities",[]):
            for field,id_field in (("raw_quantity","quantity_step"),("unit_raw","unit_step")):
                if quantity.get(field) is None:continue
                assert quantity[field].encode() in raw
                assert quantity[field].startswith(f"#{quantity[id_field]}=")
                assert quantity[field].endswith(";")
                seen.add(field)
        geometry=d.get("NativeGeometryEvidence",{})
        for field,id_field in (("profile_raw","profile_step"),("solid_raw","solid_step"),("unit_raw","unit_step")):
            if geometry.get(field) is None:continue
            assert geometry[field].encode() in raw
            assert geometry[field].startswith(f"#{geometry[id_field]}=")
            assert geometry[field].endswith(";")
            seen.add(field)
    assert {"unit_raw","profile_raw","solid_raw"}.issubset(seen) if fixture_name=="geometry" else {"unit_raw","raw_quantity"}.issubset(seen)
