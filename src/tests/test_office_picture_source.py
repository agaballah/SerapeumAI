"""Bounded native picture custody: generated controls, not authentic corpus."""
import hashlib,io,json,zipfile
from pathlib import Path
from PIL import Image
from openpyxl import Workbook
from openpyxl.drawing.image import Image as SheetImage
from docx import Document
from pptx import Presentation
from pptx.util import Inches
from src.tests.test_real_legacy_office import run_ingest
from src.engine.extractors.office_picture_source import capture,RECORD_TYPE,append_picture_source
from src.engine.extractors.document_preflight import validate_office_package
from src.engine.extractors.base import ExtractionResult
from unittest.mock import patch

def image(p):
    Image.new("RGB",(4,3),(1,2,3)).save(p)

def test_shared_native_word_and_ppt_picture_worker(tmp_path):
    img=tmp_path/"pic.png";image(img)
    project=tmp_path/"project";project.mkdir()
    paths=[project/"pictures.docx",project/"slides.pptx"]
    d=Document();d.add_picture(str(img));d.add_picture(str(img));d.save(paths[0])
    p=Presentation();s=p.slides.add_slide(p.slide_layouts[6]);s.shapes.add_picture(str(img),Inches(1),Inches(1));s.shapes.add_picture(str(img),Inches(2),Inches(1));p.save(paths[1])
    db=run_ingest(project,paths)
    try:
        for src in paths:
            h=hashlib.sha256(src.read_bytes()).hexdigest()
            rows=db.execute("SELECT raw_json FROM native_reader_records WHERE record_type=? AND file_version_id=? ORDER BY ordinal",(RECORD_TYPE,h)).fetchall()
            records=[json.loads(r[0]) for r in rows]
            assert len(records)==3 and sum(r["kind"]=="PICTURE" for r in records)==2
            m=[r for r in records if r["kind"]=="MEDIA"][0]
            assert m["sha256"]==hashlib.sha256(img.read_bytes()).hexdigest()
            assert all(not r["can_govern_truth"] for r in records)
    finally:db.close_all_connections()

def test_external_and_missing_picture_references_held(tmp_path):
    img=tmp_path/"pic.png";image(img);src=tmp_path/"base.xlsx";wb=Workbook();wb.active.add_image(SheetImage(img),"A1");wb.save(src)
    for name,replacement in (("external",b'https://example.invalid/remote.png" TargetMode="External"'),("unsafe",b'../../../../outside.png"'),("missing",b'../media/not-present.png"')):
        q=tmp_path/(name+".xlsx")
        with zipfile.ZipFile(src) as z,zipfile.ZipFile(q,"w") as out:
            for row in z.infolist():
                b=z.read(row.filename)
                if row.filename=="xl/drawings/_rels/drawing1.xml.rels":
                    b=b.replace(b'/xl/media/image1.png"',replacement)
                out.writestr(row,b)
        validate_office_package(q)
        r,recs=capture(q,hashlib.sha256(q.read_bytes()).hexdigest())
        assert r["status"]=="HOLD_PARTIAL",name
        pic=[x for x in recs if x["kind"]=="PICTURE"][0]
        assert pic["status"]=="HOLD_UNRESOLVED_OR_LINKED_REFERENCE"

def test_budget_and_duplicate_occurrences(tmp_path):
    img=tmp_path/"pic.png";image(img);src=tmp_path/"base.xlsx";wb=Workbook();wb.active.add_image(SheetImage(img),"A1");wb.active.add_image(SheetImage(img),"B2");wb.save(src)
    validate_office_package(src)
    context={"source_sha256":hashlib.sha256(src.read_bytes()).hexdigest(),"run_id":"x"}
    r=ExtractionResult(records=[{"type":"native_reader_record","data":{"ordinal":0}}],metadata={},success=True)
    append_picture_source(r,src,context)
    assert [x["data"]["ordinal"] for x in r.records]==list(range(5))
    with patch("src.engine.extractors.office_picture_source.MAX_MEDIA",1):
        receipt,records=capture(src,context["source_sha256"])
    assert receipt["status"]=="HOLD_PARTIAL" and not any(r["kind"]=="MEDIA" for r in records)
    assert all(r["status"]=="HOLD_UNRESOLVED_OR_LINKED_REFERENCE" for r in records if r["kind"]=="PICTURE")
