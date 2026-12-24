import json
import zipfile
import xml.etree.ElementTree as ET
from openpyxl import Workbook
from openpyxl.worksheet.formula import ArrayFormula
from src.engine.extractors.excel_extractor import ExcelExtractor

NS="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def make_book(tmp_path,overlap=False,orphan=False):
    book=tmp_path/"source.xlsx";wb=Workbook();ws=wb.active
    ws.title="Analysis"
    ws["B2"]=ArrayFormula("B2:D3","=A1:A2*3")
    for addr,n in (("C2",7),("D2",8),("B3",9),("C3",10),("D3",11),("E4",5)):
        ws[addr]=n
    if overlap:ws["C3"]=ArrayFormula("C3:D4","=A1:A2*2")
    ws["A6"]="=1+2"
    wb.save(book)
    patched=tmp_path/"patched.xlsx"
    with zipfile.ZipFile(book) as src,zipfile.ZipFile(patched,"w") as dst:
        for rec in src.infolist():
            data=src.read(rec.filename)
            if rec.filename=="xl/worksheets/sheet1.xml":
                tree=ET.fromstring(data)
                for c in tree.iter(NS+"c"):
                    if c.get("r")=="B2":c.find(NS+"v").text="6"
                    if c.get("r")=="C2" or (c.get("r")=="E4" and orphan):
                        ET.SubElement(c,NS+"f",{"ca":"1"})
                data=ET.tostring(tree,encoding="utf-8",xml_declaration=True)
            dst.writestr(rec,data)
    return patched


def rows(p):
    result=ExcelExtractor().extract(str(p))
    assert result.success,result.diagnostics
    return result,{r["data"]["row_index"]:r["data"]["content"] for r in result.records}


def test_explicit_empty_and_cache_only_members(tmp_path):
    p=make_book(tmp_path)
    out,r=rows(p)
    anchor=r[2]["col_2"];empty=r[2]["col_3"];cached=r[3]["col_3"]
    assert anchor["formula"]["attributes"]["text"]=="=A1:A2*3"
    assert anchor["cached_value"]==6
    for v,addr,cache,present in [(empty,"C2",7,True),(cached,"C3",10,False)]:
        m=v["array_formula_membership"]
        assert m["status"]=="ARRAY_FORMULA_FOLLOWER" and m["anchor_cell"]=="B2" and m["declared_range"]=="B2:D3" and m["source_cell"]==addr
        assert m["source_formula_present"]==present and m["source_formula_text"] is None
        assert m["source_formula_attributes"]==({"ca":"1"} if present else None)
        assert v["formula"] is None and v["cached_value"]==cache and v["status"]=="CACHE_UNVERIFIED"
    assert r[4]["col_5"]==5
    assert r[6]["col_1"]=={"formula":"=1+2","cached_value":None,"status":"CACHE_UNVERIFIED"}
    assert not out.metadata["partial"]


def test_ambiguous_overlapping_ranges_hold(tmp_path):
    out,r=rows(make_book(tmp_path,overlap=True))
    assert out.metadata["partial"]
    assert any("Overlapping array declarations" in h for h in out.metadata["coverage_holds"])
    assert r[3]["col_4"]["status"]=="ARRAY_RELATIONSHIP_HELD"
    assert "anchor_cell" not in r[3]["col_4"]["array_formula_membership"]


def test_unrelated_blank_formula_is_held_not_fake_equals(tmp_path):
    out,r=rows(make_book(tmp_path,orphan=True))
    assert out.metadata["partial"]
    c=r[4]["col_5"]
    assert c["formula"] is None and c["cached_value"]==5
    assert c["status"]=="ARRAY_RELATIONSHIP_HELD"
    assert not c["array_formula_membership"].get("anchor_cell")
