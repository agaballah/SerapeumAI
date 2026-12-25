import json
from pathlib import Path
from decimal import Decimal
import pytest
from openpyxl import Workbook
from src.application.services.workbook_cell_evidence import bind_selected_cells
from src.application.services.earthwork_review_skill import evaluate

def test_cell_receipts_require_exact_original_and_saved_record(tmp_path,monkeypatch):
    book=Workbook();ws=book.active;ws.title="Test";ws["A1"]="Original";ws["B1"]=12.5
    p=tmp_path/"test.xlsx";book.save(p)
    from src.infra.persistence.original_archive import sha256_file
    class Fake:
        root_dir=str(tmp_path/".serapeum")
        stored={"col_1":"Original","col_2":12.5}
        def execute(self,*args):
            class Rows:
                def fetchall(self_inner):return [("row_1",json.dumps(self.stored))]
            return Rows()
    db=Fake()
    monkeypatch.setattr("src.application.services.workbook_cell_evidence._source",lambda *a,**kw:({"source_path":str(p),"file_version_id":"v","sha256":sha256_file(p),"archive_relpath":"a"},p))
    r=bind_selected_cells(db,"project","test.xlsx","Test",["A1","B1"])
    assert r["cells"]["B1"]["native_decimal"]=="12.5" and r["cells"]["A1"]["value"]=="Original"
    assert r["cells"]["A1"]["register_row_id"]=="row_1" and not r["can_govern_truth"]
    db.stored["col_2"]=13
    with pytest.raises(ValueError,match="differs"):bind_selected_cells(db,"project","test.xlsx","Test",["B1"])

def test_earthwork_exact_formula_and_untrusted_cache_held():
    cells={}
    def setval(k,v,f=None):cells[k]={"native_decimal":str(v),"formula":f,"value":v}
    for k,v in {"B7":0,"B8":27,"D7":30,"D8":40,"F7":10,"F8":20}.items():setval(k,v)
    setval("C8",27,"=B8-B7")
    setval("H8",35,"=ROUND(AVERAGE(D7,D8)*(C8)/27,0)")
    setval("J8",15,"=ROUND(AVERAGE(F7,F8)*(C8)/27,0)")
    setval("M8",2,"=IFERROR(#REF!,0)");setval("P8",1,"=1")
    r=evaluate({"cells":cells},7,8,[])
    assert r["rounded_total_cy"]=={"CUT":35,"FILL":15} and r["unqualified_adjusted_formula_cells"]==["M8"] and not r["can_govern_truth"]
    setval("H8",34,"=ROUND(AVERAGE(D7,D8)*(C8)/27,0)")
    with pytest.raises(ValueError,match="disagree"):evaluate({"cells":cells},7,8,[])
    setval("H8",35,"=1+34")
    with pytest.raises(ValueError,match="Unqualified"):evaluate({"cells":cells},7,8,[])
