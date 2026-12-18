"""Real worker qualification for modern Office, PDF and local CPU OCR."""
import hashlib
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import fitz
import pytest
import pytesseract
from PIL import Image, ImageDraw, ImageFont
from docx import Document
from pptx import Presentation
from pptx.util import Inches
from openpyxl import Workbook

from src.application.jobs.ingest_file_job import IngestFileJob
from src.application.api.fact_api import FactQueryAPI
from src.infra.persistence.database_manager import DatabaseManager
from src.tests.test_model_independent_sync import create_manager, until, completed


def fixtures(root):
    doc=Document()
    doc.add_paragraph("Architectural specification for limestone.")
    table=doc.add_table(rows=1,cols=2)
    table.cell(0,0).text="Facade system"
    table.cell(0,1).text="Limestone cladding"
    doc.save(root/"spec.docx")
    deck=Presentation()
    slide=deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1)).text="Commissioning milestone"
    slide2=deck.slides.add_slide(deck.slide_layouts[5])
    slide2.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1)).text="Handover inspection"
    deck.save(root/"slides.pptx")
    workbook=Workbook()
    sheet=workbook.active
    sheet.title="Bill of quantities"
    sheet.append(["Cement",12,3,"=B1*C1"])
    workbook.save(root/"cost.xlsx")
    picture=Image.new("RGB",(1400,420),"white")
    fonts=[Path(os.environ.get("WINDIR",r"C:\Windows"))/"Fonts"/"arial.ttf",
           Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
    font=ImageFont.truetype(str(next(p for p in fonts if p.exists())),52)
    draw=ImageDraw.Draw(picture)
    draw.text((65,65),"SCAN MARKER",font=font,fill="black")
    draw.text((65,160),"Area is 875 square meters approx.",font=font,fill="black")
    picture.save(root/"scan.png")
    with fitz.open() as pdf:
        page=pdf.new_page()
        page.insert_text((72,72),"Native control. Area is 45 square meters approx.",fontsize=12)
        page=pdf.new_page(width=700,height=210)
        page.insert_image(page.rect,filename=str(root/"scan.png"))
        pdf.save(root/"mixed.pdf")
    with fitz.open() as pdf:
        page=pdf.new_page(width=700,height=700)
        for i in range(8):
            page.insert_text((40,30+i*22),"Native project requirements, materials and scope control.",fontsize=12)
        page.insert_image(fitz.Rect(0,300,700,510),filename=str(root/"scan.png"))
        assert len(page.get_text())>300 and len(page.get_images())==1
        pdf.save(root/"embedded-scan.pdf")
    return [root/n for n in ("spec.docx","slides.pptx","cost.xlsx","scan.png","mixed.pdf","embedded-scan.pdf")]


def run_formats(root, real_ocr):
    files=fixtures(root)
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(root))
    manager=create_manager(db)
    versions={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    try:
        cmd=pytesseract.pytesseract.tesseract_cmd if real_ocr else str(root/"no-tesseract.exe")
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(root/"global.sqlite3")), \
             patch("pytesseract.pytesseract.tesseract_cmd",cmd), \
             patch("src.engine.extractors.local_ocr.requested_languages",return_value="eng"), \
             patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            for idx,p in enumerate(files):
                manager.submit(IngestFileJob(f"scan-{idx}","offline",str(p)))
            rows=until(lambda: completed(db,2),timeout=90)
            assert not any(r[1] in ("FAILED","CANCELLED") for r in rows),rows
            runs={r[0]:(r[1],json.loads(r[2])) for r in db.execute(
                "SELECT file_version_id,status,diagnostics_json FROM extraction_runs").fetchall()}
            assert len(runs)==len(files)
            for name in ("spec.docx","slides.pptx","cost.xlsx"):
                assert runs[versions[name]][0]=="SUCCESS",runs
            hits=db.search_doc_blocks("limestone")
            assert any(h["source_type"]=="docx" and h["heading_title"]=="Table 1, row 1" for h in hits),hits
            hits=db.search_doc_blocks("Handover")
            assert any(h["source_type"]=="pptx" and h["heading_title"]=="Slide 2" for h in hits),hits
            hits=db.search_doc_blocks("Cement")
            assert any(h["source_type"]=="excel" and h["heading_title"]=="Sheet Bill of quantities, row 1" for h in hits),hits
            raw=db.execute("SELECT raw_data_json FROM register_rows WHERE file_version_id=?",(versions["cost.xlsx"],)).fetchone()
            data=json.loads(raw[0])
            assert data["col_2"]==12 and data["col_3"]==3
            assert data["col_4"]=={"formula":"=B1*C1","cached_value":None,"status":"CACHE_UNVERIFIED"}
            mixed=versions["mixed.pdf"]
            pages=db.execute("SELECT page_no,text_content,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(mixed,)).fetchall()
            assert [r[0] for r in pages]==[1,2] and "45 square meters" in pages[0][1]
            quality=json.loads(pages[1][2])["evidence_quality"]
            expected="OCR_UNVERIFIED" if real_ocr else "OCR_REQUIRED"
            assert quality==expected, pages[1]
            assert runs[mixed][0]==("SUCCESS" if real_ocr else "PARTIAL")
            assert runs[versions["scan.png"]][0]==("SUCCESS" if real_ocr else "PARTIAL")
            if real_ocr:
                assert "SCAN MARKER" in pages[1][1].upper(),pages[1]
                assert "875" in pages[1][1],pages[1]
                hits=db.search_doc_blocks("MARKER")
                assert {h["source_type"] for h in hits}>={"pdf_ocr_unverified","image_ocr_unverified"},hits
            else:
                assert not pages[1][1] and runs[mixed][1]["ocr_holds"][0]["page"]==2
            facts=FactQueryAPI(db).fact_list("document.area_approx","offline",mixed)["facts"]
            assert [f["value"]["area"] for f in facts]==[45.0],facts
            embedded=versions["embedded-scan.pdf"]
            page=db.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?",(embedded,)).fetchone()
            assert "Native project requirements" in page[0]
            assert json.loads(page[1])["composition"]=="combined"
            assert json.loads(page[1])["evidence_quality"]==expected
            assert runs[embedded][0]==("SUCCESS" if real_ocr else "PARTIAL")
            if real_ocr:
                assert "SCAN MARKER" in page[0].upper() and "875" in page[0],page
            else:
                assert runs[embedded][1]["ocr_holds"][0]["page"]==1
            assert not FactQueryAPI(db).fact_list("document.area_approx","offline",embedded)["facts"]
            for p in files:
                digest=versions[p.name]
                row=db.execute("SELECT archive_relpath FROM file_versions WHERE sha256=?",(digest,)).fetchone()
                assert hashlib.sha256((root/".serapeum"/row[0]).read_bytes()).hexdigest()==digest
                assert hashlib.sha256(p.read_bytes()).hexdigest()==digest
            print("Format acceptance:", "actual Tesseract" if real_ocr else "missing Tesseract", "DOCX logical, PPTX slide, XLSX row/formula, mixed PDF holds and immutable evidence")
    finally:
        manager.stop()
        db.close_all_connections()
    # Independent recovery, not merely reopening the live DB. No original
    # source files exist in the restored project; the archive is the evidence.
    recovery=root/"recovery"/".serapeum"
    recovery.mkdir(parents=True)
    with closing(sqlite3.connect(db.db_path)) as live, closing(sqlite3.connect(recovery/Path(db.db_path).name)) as saved:
        live.backup(saved)
    shutil.copytree(root/".serapeum"/"originals",recovery/"originals")
    restored=DatabaseManager(str(recovery),project_id="offline")
    try:
        assert restored.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert restored.execute("PRAGMA foreign_key_check").fetchall()==[]
        assert until(lambda: completed(restored,2))
        assert any(h["source_type"]=="docx" for h in restored.search_doc_blocks("limestone"))
        recovered=FactQueryAPI(restored).fact_list("document.area_approx","offline",mixed)["facts"]
        assert [f["value"]["area"] for f in recovered]==[45.0]
        assert recovered[0]["lineage"]
        assert any(Path(l["archived_source_path"]).is_relative_to(recovery)
                   and hashlib.sha256(Path(l["archived_source_path"]).read_bytes()).hexdigest()==mixed
                   for l in recovered[0]["lineage"] if l.get("archived_source_path"))
        assert not FactQueryAPI(restored).fact_list("document.area_approx","offline",embedded)["facts"]
        for digest in versions.values():
            rel=restored.execute("SELECT archive_relpath FROM file_versions WHERE sha256=?",(digest,)).fetchone()[0]
            assert hashlib.sha256((recovery/rel).read_bytes()).hexdigest()==digest
        print("Independent SQLite backup and archive recovery: facts, source hashes, FTS, deferred queue and integrity verified")
    finally:
        restored.close_all_connections()


def test_office_and_missing_ocr_fail_closed(tmp_path):
    run_formats(tmp_path,False)


@pytest.mark.skipif(os.environ.get("SERAPEUM_TEST_REAL_OCR")!="1",reason="Optional real Tesseract acceptance job")
def test_real_cpu_ocr_and_office(tmp_path):
    assert pytesseract.get_tesseract_version()
    run_formats(tmp_path,True)


@pytest.mark.skipif(os.environ.get("SERAPEUM_TEST_REAL_OCR")!="1",reason="Requires installed Arabic and English OCR data")
def test_bilingual_pdf_image_language_coverage_and_recovery(tmp_path):
    import arabic_reshaper
    from bidi.algorithm import get_display
    from src.engine.extractors import local_ocr

    assert {"eng","ara"} <= set(pytesseract.get_languages(config=""))
    root=tmp_path/"project"
    root.mkdir()
    picture=Image.new("RGB",(1600,520),"white")
    font=ImageFont.truetype(str(Path(os.environ["WINDIR"])/"Fonts"/"arial.ttf"),84,layout_engine=ImageFont.Layout.BASIC)
    draw=ImageDraw.Draw(picture)
    draw.text((80,50),"CLAUSE 7.2  AREA 875",font=font,fill="black")
    draw.text((80,250),get_display(arabic_reshaper.reshape("المساحة")),font=font,fill="black")
    image=root/"arabic.png"
    picture.save(image)
    pdf=root/"bilingual.pdf"
    with fitz.open() as doc:
        page=doc.new_page(width=800,height=650)
        for i in range(8):
            page.insert_text((40,30+i*20),"Native project requirements and specification reference.",fontsize=12)
        page.insert_image(fitz.Rect(0,300,800,560),filename=str(image))
        doc.save(pdf)
    digests={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in (image,pdf)}
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(root))
    manager=create_manager(db)
    # Actual missing pack: invoke the real executable with only English data.
    eng_only=tmp_path/"eng-only"
    eng_only.mkdir()
    shutil.copy2(Path(os.environ["TESSDATA_PREFIX"])/"eng.traineddata",eng_only/"eng.traineddata")
    manager.start()
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), \
             patch("src.engine.extractors.local_ocr.requested_languages",return_value="eng+ara"), \
             patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            with patch.dict(os.environ,{"TESSDATA_PREFIX":str(eng_only)}):
                assert not local_ocr.ready()
                for f in (image,pdf):
                    manager.submit(IngestFileJob("missing-"+f.name,"offline",str(f)))
                until(lambda: completed(db,1),timeout=90)
                for digest in digests.values():
                    row=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()
                    assert row[0]=="PARTIAL"
                    hold=json.loads(row[1])["ocr_holds"][0]
                    assert "ara" in hold["reason"] and "not installed" in hold["reason"]
            assert local_ocr.ready()
            # Retry only the held versions after supplying the missing data.
            for f in (image,pdf):
                manager.submit(IngestFileJob("retry-"+f.name,"offline",str(f)))
            def retried():
                rows=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE status='SUCCESS'").fetchall()
                return rows if len(rows)==2 and completed(db,1) else None
            until(retried,timeout=90)
            for name,digest in digests.items():
                page=db.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?",(digest,)).fetchone()
                assert "المساحة" in page[0],repr(page[0])
                assert "875" in page[0] and "7.2" in page[0],repr(page[0])
                meta=json.loads(page[1])
                assert meta["evidence_quality"]=="OCR_UNVERIFIED" and meta["ocr_languages"]=="eng+ara"
                assert not FactQueryAPI(db).fact_list("document.area_approx","offline",digest)["facts"]
            hits=db.search_doc_blocks("المساحة")
            assert {h["source_type"] for h in hits}>={"pdf_ocr_unverified","image_ocr_unverified"}
            for f in (image,pdf):
                assert hashlib.sha256(f.read_bytes()).hexdigest()==digests[f.name]
            print("Actual bilingual OCR: Arabic term, clause and value recovered; missing language held; retry preserved originals and review-only evidence")
    finally:
        manager.stop()
        db.close_all_connections()

@pytest.mark.skipif(os.environ.get("SERAPEUM_TEST_REAL_OCR")!="1",reason="Requires installed Arabic and English OCR data")
def test_bilingual_engineering_table_pixel_regions(tmp_path):
    import arabic_reshaper
    from bidi.algorithm import get_display
    root=tmp_path/"project"
    root.mkdir()
    picture=Image.new("RGB",(1600,900),"white")
    font=ImageFont.truetype(str(Path(os.environ["WINDIR"])/"Fonts"/"arial.ttf"),66,layout_engine=ImageFont.Layout.BASIC)
    draw=ImageDraw.Draw(picture)
    # Distinct source cells: do not accept an unordered token match.
    cells=[("ITEM",80,70),("QUANTITY",600,70),("UNIT",1180,70),
           ("AREA",80,290),("1250",650,290),("m2",1180,290),
           ("VOLUME",80,510),("3750",650,510),("m3",1180,510),
           (get_display(arabic_reshaper.reshape("المساحة")),80,730),("875",650,730),("m2",1180,730)]
    for word,x,y in cells:
        draw.text((x,y),word,font=font,fill="black")
    for y in (20,230,450,670,880):
        draw.line((30,y,1570,y),fill="black",width=2)
    for x in (30,500,1080,1570):
        draw.line((x,20,x,880),fill="black",width=2)
    image=root/"engineering-table.png"
    picture.save(image)
    pdf=root/"mixed-table.pdf"
    with fitz.open() as doc:
        page=doc.new_page(width=800,height=650)
        for i in range(8):
            page.insert_text((40,25+i*20),"Native project requirements and approved source register.",fontsize=12)
        page.insert_image(fitz.Rect(0,195,800,645),filename=str(image))
        doc.save(pdf)
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(root))
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")), patch("src.engine.extractors.local_ocr.requested_languages",return_value="eng+ara"), patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            for f in (image,pdf):
                manager.submit(IngestFileJob("table-"+f.name,"offline",str(f)))
            until(lambda:completed(db,1),timeout=180)
            for f in (image,pdf):
                digest=hashlib.sha256(f.read_bytes()).hexdigest()
                row=db.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(digest,)).fetchone()
                meta=json.loads(row[1]); rg=meta["ocr_regions"]
                assert meta["evidence_quality"]=="OCR_UNVERIFIED" and rg["status"]=="OCR_UNVERIFIED"
                assert rg["table_structure"]=="NOT_INFERRED" and rg["coordinate_space"]=="rendered_image_pixels_top_left"
                print("OCR_TABLE_REGIONS",f.name,json.dumps([(w["text"],w["bbox_px"],w["confidence_raw"]) for w in rg["words"]],ensure_ascii=True))
                # Normalize rendered region into original image coordinates:
                # PDF source image placed at x=0, y=195pt, width=800pt.
                def original_center(word):
                    a,b,c,d=word["bbox_px"]
                    x,y=(a+c)/2,(b+d)/2
                    if f.suffix==".pdf":
                        return x/rg["width"]*1600,(y/rg["height"]*650-195)*2
                    return x,y
                for value,lo,hi in (("1250",230,450),("3750",450,670),("875",670,880)):
                    matches=[w for w in rg["words"] if w["text"]==value]
                    assert any(500<x<1080 and lo<y<hi for x,y in map(original_center,matches)),(f.name,value,matches)
                assert "المساحة" in row[0],repr(row[0])
                assert not FactQueryAPI(db).fact_list("document.area_approx","offline",digest)["facts"]
                assert db.execute("SELECT status FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]=="SUCCESS"
            print("OCR_TABLE_POSITION_PASS: three quantity cells at distinct source rows, Arabic and mixed PDF retained; no inferred cells or certified quantities")
    finally:
        manager.stop()
        db.close_all_connections()
