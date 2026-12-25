"""Original OOXML chart content stays distinct from calculated work."""
import hashlib
import json
import zipfile
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from src.tests.test_real_legacy_office import run_ingest
from src.engine.extractors.base import ExtractionResult
from src.engine.extractors.office_chart_source import append_chart_source

def test_charts_in_actual_project_database(tmp_path):
    root=tmp_path/"project";root.mkdir()
    workbook=root/"loads.xlsx"
    wb=Workbook();ws=wb.active
    ws.append(["Span","Load"]);ws.append(["A",17]);ws.append(["B",23])
    chart=BarChart();chart.title="Design loads";chart.add_data(Reference(ws,min_col=2,min_row=1,max_row=3),titles_from_data=True)
    ws.add_chart(chart,"D1");wb.save(workbook)
    deck=root/"progress.pptx"
    prs=Presentation();slide=prs.slides.add_slide(prs.slide_layouts[6])
    data=CategoryChartData();data.categories=["North","South"];data.add_series("Units",[11,29])
    slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED,Inches(1),Inches(1),Inches(6),Inches(4),data)
    prs.save(deck)
    db=run_ingest(root,[workbook,deck])
    try:
        for path in (workbook,deck):
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            row=db.execute("SELECT raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND record_type='office_chart_source'",(digest,)).fetchone()
            evidence=json.loads(row[0])
            assert evidence["source_sha256"]==row[1]==digest
            assert evidence["source_kind"]=="NATIVE_SAVED_CHART_XML_REVIEW_ONLY"
            assert len(evidence["relationships"])==1
            with zipfile.ZipFile(path) as z:
                assert hashlib.sha256(z.read(evidence["part"])).hexdigest()==evidence["part_sha256"]
            values=[n["text"] for n in evidence["nodes"] if n["text"] is not None]
            if path==deck:
                assert {"North","South","Units","11","29"}<=set(values)
            else:
                assert "Design loads" in values
                assert any("$B$2:$B$3" in s for s in values)
            assert db.execute("SELECT status FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]=="PARTIAL"
    finally:
        db.close_all_connections()

def test_chart_budget_hold_and_no_empty_records(tmp_path):
    p=tmp_path/"chart.xlsx";wb=Workbook();ws=wb.active;ws.append([12]);ch=BarChart();ch.add_data(Reference(ws,min_col=1,min_row=1,max_row=1));ws.add_chart(ch,"B2");wb.save(p)
    result=ExtractionResult(records=[],metadata={})
    with patch("src.engine.extractors.office_chart_source._MAX_NODES",1):
        append_chart_source(result,p,{"source_sha256":"source","run_id":"run"})
    assert result.metadata["partial"] and result.metadata["office_chart_source"]["held_parts"]
    assert not result.records
