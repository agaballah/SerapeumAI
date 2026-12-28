import json,zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from unittest.mock import patch
from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from src.engine.extractors.workbook_native_definitions import capture,validate
from src.infra.persistence.original_archive import sha256_file
from src.infra.services.document_reader_process import execute_document_review

def test_original_names_validation_formula_and_external_target_hold(tmp_path):
    p=tmp_path/"source.xlsx";w=Workbook();s=w.active;s.title="Source";s["A1"]=42;s["A2"]="=A1*2"
    w.defined_names.add(DefinedName("BadReference",attr_text="#REF!",hidden=True))
    v=DataValidation(type="whole",formula1="1",formula2="10");s.add_data_validation(v);v.add("B2:B5")
    w.save(p)
    q=tmp_path/"with_external.xlsx";rel="{http://schemas.openxmlformats.org/package/2006/relationships}"
    typ="http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLink"
    with zipfile.ZipFile(p) as zin,zipfile.ZipFile(q,"w") as zout:
        for item in zin.infolist():
            b=zin.read(item.filename)
            if item.filename=="xl/_rels/workbook.xml.rels":
                r=ET.fromstring(b);ET.SubElement(r,rel+"Relationship",{"Id":"rId999","Type":typ,"Target":"externalLinks/externalLink1.xml"});b=ET.tostring(r)
            zout.writestr(item,b)
        zout.writestr("xl/externalLinks/externalLink1.xml",'<externalLink xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>')
        zout.writestr("xl/externalLinks/_rels/externalLink1.xml.rels",'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLinkPath" Target="https://invalid.example/private-workbook.xlsx" TargetMode="External"/></Relationships>')
    # Protected original source operation, network never needed, external
    # target retained only as a source declaration.
    out,*_=execute_document_review(q,sha256_file(q),{"kind":"workbook_native_definition_inventory"},suffix=".xlsx")
    m=out["receipt"];rows=out["records"];assert validate(m,rows,sha256_file(q));assert m["status"]=="PARTIAL_SOURCE_HOLD"
    data=lambda k:[x for r in rows if r["kind"]==k for x in r["rows"]]
    assert data("names")[0]["text"]=="#REF!" and data("names")[0]["attributes"]["hidden"]=="1"
    assert data("validation")[0]["tree"]["children"][0]["text"]=="1"
    f=data("formulas")[0];assert f["formula_text"]=="A1*2" and f["saved_values"][0]["text"] is None
    assert any(x["attributes"].get("Target")=="https://invalid.example/private-workbook.xlsx" for x in data("relations"))
    assert m["external_targets"]=="NOT_FOLLOWED" and m["formula_expansion"]=="NOT_PERFORMED"
    rows[0]["rows"][0]["attributes"]["name"]="tampered"
    import pytest
    with pytest.raises(ValueError):validate(m,rows,sha256_file(q))

def test_native_formula_shared_follower_without_expression(tmp_path):
    p=tmp_path/"original.xlsx";w=Workbook();s=w.active;s["A1"]=1;s["B1"]="=A1*2";s["B2"]="=A2*2";w.save(p)
    q=tmp_path/"shared.xlsx";ns="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(p) as zin,zipfile.ZipFile(q,"w") as zout:
        for x in zin.infolist():
            b=zin.read(x.filename)
            if x.filename=="xl/worksheets/sheet1.xml":
                root=ET.fromstring(b)
                for c in root.iter(ns+"c"):
                    if c.get("r")=="B1":f=c.find(ns+"f");f.set("t","shared");f.set("si","0");f.set("ref","B1:B2");c.find(ns+"v").text="2"
                    if c.get("r")=="B2":f=c.find(ns+"f");f.set("t","shared");f.set("si","0");f.text=None;c.find(ns+"v").text=None
                b=ET.tostring(root)
            zout.writestr(x,b)
    m,records=capture(q,sha256_file(q));assert m["formula_kinds"]=={"shared_master":1,"shared_follower":1}
    fs=[x for r in records if r["kind"]=="formulas" for x in r["rows"]]
    assert fs[0]["formula_text"]=="A1*2" and fs[0]["saved_values"][0]["text"]=="2"
    assert fs[1]["formula_text"] is None and fs[1]["formula_attributes"]["si"]=="0" and fs[1]["saved_values"][0]["text"] is None
