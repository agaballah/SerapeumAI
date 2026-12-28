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


def test_explicit_imperial_dimensions_and_unit_note(tmp_path):
    source=tmp_path/"imperial.pdf"
    c=canvas.Canvas(str(source),pagesize=(400,420))
    literals=[("2'-0\"", "24"),("4'-6 1/2\"", "54.5"),('1/3"', "1/3"),
              ('12"', "12"),("15 inches.", "15"),("2 feet", "24")]
    for i,(literal,_) in enumerate(literals):
        c.drawString(30,390-30*i,literal)
    for i,literal in enumerate(["3'-13\"", "0\"", '1/0"', "ref-12", "20", "Dimensions without units are millimeters."]):
        c.drawString(30,195-22*i,literal)
    c.save()
    data=read_pdfium_written_page(source,sha256_file(source),1)
    imperial=[r for r in data["candidates"] if r["unit"]=="in"]
    assert [(r["literal"],r["value"]) for r in imperial]==[(a.rstrip("."),b) for a,b in literals]
    for record in imperial:
        result=select_written_text(data,center(record))
        assert result["status"]=="WRITTEN_TEXT_REVIEW_ONLY" and not result["engineering_dimension_verified"]
        assert record["source_char_range"] and record["exact_inches_fraction"]
    assert next(r for r in imperial if r["value"]=="1/3")["exact_inches_fraction"]==[1,3]
    assert select_value(data,"20")["unit"]=="mm"

def test_scale_operands_never_returned_as_written_dimensions(tmp_path):
    p=tmp_path/"scale.pdf";c=canvas.Canvas(str(p),pagesize=(400,300))
    c.drawString(30,260,'SCALE: 1" = 50\'')
    c.drawString(30,230,'Horiz 1" = 50\'')
    c.drawString(30,200,'Vert 1" = 5\'')
    c.drawString(30,170,'1:100')
    c.drawString(30,140,'2.8\'')
    c.drawString(30,110,'350 mm')
    c.save()
    data=read_pdfium_written_page(p,sha256_file(p),1)
    assert len(data["scale_observations"])==4
    assert [x["literal"] for x in data["candidates"]]==["2.8'","350 mm"]
    assert data["candidates"][0]["exact_inches_fraction"]==[168,5]
    assert all(x["can_govern_scale"] is False for x in data["scale_observations"])

def test_printed_chain_preserves_operands_and_conditional_not_scalar(tmp_path):
    p=tmp_path/"chain.pdf";c=canvas.Canvas(str(p),pagesize=(400,300))
    c.drawString(30,255,"6 @ 110 = 660");c.drawString(30,225,"7 @ 65 = 456")
    c.drawString(30,195,"D + 225 min.");c.drawString(30,165,"Dimensions without units are millimeters.")
    c.save()
    data=read_pdfium_written_page(p,sha256_file(p),1)
    assert [r["literal"] for r in data["candidates"]]==["6 @ 110 = 660","7 @ 65 = 456"]
    assert [r["printed_arithmetic_consistent"] for r in data["candidates"]]==[True,False]
    a,=data["conditional_dimension_observations"]
    assert a["literal"]=="D + 225 min." and not a["can_govern_quantity"]
    with pytest.raises(Hold,match="inconsistent"):
        select_written_text(data,center(data["candidates"][1]))


def test_native_alternative_dimensions_are_not_scalar_values(tmp_path):
    from reportlab.pdfgen import canvas
    from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
    from hashlib import sha256
    p=tmp_path/"alternatives.pdf"
    c=canvas.Canvas(str(p),pagesize=(300,300))
    c.drawString(30,250,'Var. 24" or 30"')
    c.drawString(30,225,'150 mm or 200 mm')
    c.drawString(30,200,'9"')
    c.save()
    d=read_pdfium_written_page(p,sha256(p.read_bytes()).hexdigest(),1)
    assert [a["literal"] for a in d["candidates"]]==['9"']
    rows=d["conditional_dimension_observations"]
    assert [[a["literal"] for a in x["alternatives"]] for x in rows]==[['24"','30"'],['150 mm','200 mm']]
    assert all(not x["can_govern_quantity"] for x in rows)

def test_paired_apostrophe_dimensions_and_scale_are_distinct(tmp_path):
    p=tmp_path/"paired.pdf";c=canvas.Canvas(str(p),pagesize=(400,300))
    for i,literal in enumerate(["6''","2'-0''","5'","3'''","30''x60''","SCALE: 1'' = 50'"]):
        c.drawString(30,260-35*i,literal)
    c.save()
    d=read_pdfium_written_page(p,sha256_file(p),1)
    explicit={r["literal"]:r for r in d["candidates"] if r["unit"]=="in"}
    assert set(explicit)=={"6''","2'-0''","5'","30''x60''"}
    assert explicit["6''"]["exact_inches_fraction"]==[6,1]
    assert explicit["2'-0''"]["exact_inches_fraction"]==[24,1]
    assert explicit["5'"]["exact_inches_fraction"]==[60,1]
    assert explicit["30''x60''"]["value"]=="30 × 60"
    assert explicit["6''"]["inch_mark_source_spelling"]=="PAIRED_ASCII_APOSTROPHES"
    assert explicit["6''"]["source_glyph_boxes"][-1]["literal"]=="'"
    assert len(d["scale_observations"])==1 and d["scale_observations"][0]["literal"]=="1'' = 50'"


def test_hash_prefixed_source_identifiers_are_not_written_quantities():
    from src.application.services.source_quantity_observations import tokens
    source='Electrical load 30 A; item #30A; item # 30 A; within 30 days; #12mm; actual 12 mm'
    assert [x['literal'] for x in tokens(source)]==['30 A','30 days','12 mm']
