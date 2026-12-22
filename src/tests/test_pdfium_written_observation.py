"""Native text size inspection through the PDFium-only reader."""
import os
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas
from pypdf import PdfWriter

from src.engine.extractors.pdf_written_observation import read_pdfium_written_page,select_written_text
from src.engine.extractors.pdf_written_anchor import Hold
from src.infra.persistence.original_archive import sha256_file

pytest.importorskip("pypdfium2")


def center(row):
    a,b,c,d=row["bbox"]
    return ((a+c)/2,(b+d)/2)


def select_value(source,value):
    row=next(r for r in source["candidates"] if r["value"]==value)
    result=select_written_text(source,center(row))
    if result["status"]=="SELECT_UNIT_NOTE":
        result=select_written_text(source,center(row),center(source["unit_notes"][0]))
    return result


def test_pdfium_written_dimensions_and_imperial_pair_without_geometry(tmp_path):
    base=tmp_path/"native.pdf"
    c=canvas.Canvas(str(base),pagesize=(400,300))
    c.drawString(30,260,"DO NOT SCALE THESE DRAWINGS")
    c.drawString(30,230,"FIGURED DIMENSIONS IN MM")
    c.drawString(30,180,"6000")
    c.drawString(30,150,"352.78 mm")
    c.drawString(30,100,'30"x60"')
    c.showPage();c.save()
    rotated=tmp_path/"rotated.pdf"
    writer=PdfWriter(clone_from=str(base));writer.pages[0].rotate(90);writer.write(rotated)
    data=read_pdfium_written_page(rotated,sha256_file(rotated),1)
    assert data["page_frame"]["rotation_degrees"]==90
    for value,unit in (("6000","mm"),("352.78","mm"),("30 × 60","in")):
        result=select_value(data,value)
        assert result["status"]=="WRITTEN_TEXT_REVIEW_ONLY" and result["value"]==value and result["unit"]==unit
        assert result["engineering_dimension_verified"] is False
        assert result["number"]["source_char_range"]
    assert select_value(data,"6000")["unit_note"]["literal"]=="FIGURED DIMENSIONS IN MM"
    assert select_value(data,"30 × 60")["number"]["literal"]=='30"x60"'
    with pytest.raises(Hold,match="failed verification"):
        read_pdfium_written_page(rotated,"0"*64,1)


@pytest.mark.skipif(not os.environ.get("SERAPEUM_COOK_WRITTEN_PDF") or not os.environ.get("SERAPEUM_FARMHOUSE_PDF"),reason="Optional independent real drawing fixtures")
def test_real_written_observations_keep_source_location():
    cook=Path(os.environ["SERAPEUM_COOK_WRITTEN_PDF"])
    farm=Path(os.environ["SERAPEUM_FARMHOUSE_PDF"])
    assert sha256_file(cook)=="46ce0ce1f431c33ae2f795fdebdce6c906a9317b59dc41f446452fb2cf69e5b9"
    assert sha256_file(farm)=="5d3c5552f4fc5710e1bef0b92c6c5f35f460da47b22e7a80e9e4183b56dbfdbf"
    c=read_pdfium_written_page(cook,sha256_file(cook),27)
    r=select_value(c,"6000")
    assert r["value"]=="6000" and r["unit"]=="mm" and r["page_no"]==27 and not r["engineering_dimension_verified"]
    f=read_pdfium_written_page(farm,sha256_file(farm),24)
    for value in ("30 × 60","24 × 48"):
        row=select_value(f,value)
        assert row["value"]==value and row["unit"]=="in" and row["page_no"]==24 and not row["engineering_dimension_verified"]
