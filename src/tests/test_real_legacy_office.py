"""Local legacy Office and unsupported-drawing coverage. No real project files."""
import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches
from src.application.jobs.ingest_file_job import IngestFileJob
from src.engine.extractors.legacy_office import convert,executable
from src.infra.persistence.database_manager import DatabaseManager
from src.tests.test_model_independent_sync import create_manager,until,completed


def run_ingest(root,files,*,deferred_count=0):
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(root))
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(root/"global.sqlite3")), patch("socket.socket.connect",side_effect=AssertionError("Network forbidden")):
            manager.start()
            for f in files:
                manager.submit(IngestFileJob("legacy-"+f.name,"offline",str(f)))
            def done():
                rows=db.execute("SELECT status FROM extraction_runs").fetchall()
                return completed(db,deferred_count) if len(rows)==len(files) else None
            rows=until(done,timeout=240)
            assert not any(r[1]=="FAILED" for r in rows),rows
            manager.stop()
        return db
    except:
        manager.stop()
        db.close_all_connections()
        raise


def test_unsupported_and_missing_converter_explicit_holds(tmp_path):
    d=tmp_path/"drawing.dwg"
    d.write_bytes(b"Synthetic unsupported format fixture; not a native DWG")
    p=tmp_path/"letter.doc"
    p.write_bytes(b"Synthetic missing converter fixture; not a native DOC")
    with patch("src.engine.extractors.legacy_office.executable",return_value=None), patch("src.engine.extractors.native_reader.helper_for",return_value=None):
        db=run_ingest(tmp_path,[d,p])
    try:
        rows=db.execute("SELECT fv.file_ext,er.status,er.diagnostics_json,fv.archive_relpath,fv.sha256 FROM file_versions fv JOIN extraction_runs er ON er.file_version_id=fv.file_version_id").fetchall()
        assert len(rows)==2
        for ext,status,detail,rel,digest in rows:
            assert status=="PARTIAL"
            info=json.loads(detail)
            assert info["coverage_holds"]
            assert (info.get("native_reader_status")=="ARCHIVE_ONLY" and info.get("native_reader_pending")) if ext==".dwg" else info["legacy_conversion_pending"]
            assert hashlib.sha256((Path(db.root_dir)/rel).read_bytes()).hexdigest()==digest
        assert not db.search_doc_blocks("Synthetic")
    finally:
        db.close_all_connections()


@pytest.mark.skipif(os.environ.get("SERAPEUM_TEST_REAL_LEGACY")!="1",reason="Optional actual LibreOffice test")
def test_real_binary_office_worker(tmp_path):
    assert executable()
    source=tmp_path/"fixture_sources"
    source.mkdir()
    root=tmp_path/"project"
    root.mkdir()
    doc=Document()
    doc.add_paragraph("LEGACY Plaster Specification")
    table=doc.add_table(rows=1,cols=2)
    table.cell(0,0).text="Wall"
    table.cell(0,1).text="Gypsum"
    doc.save(source/"spec.docx")
    # Build a native ODF table, not a DOCX->DOC round-trip that the
    # converter may flatten. The legacy fixture's table is independently
    # checked from the binary DOC using the ODF interchange path.
    odt=source/"spec.odt"
    xml='<?xml version="1.0" encoding="UTF-8"?><office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" office:version="1.2"><office:body><office:text><text:p>LEGACY Plaster Specification</text:p><table:table table:name="Table1"><table:table-column table:number-columns-repeated="2"/><table:table-row><table:table-cell office:value-type="string"><text:p>Wall</text:p></table:table-cell><table:table-cell office:value-type="string"><text:p>Gypsum</text:p></table:table-cell></table:table-row></table:table></office:text></office:body></office:document-content>'
    manifest='<?xml version="1.0" encoding="UTF-8"?><manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2"><manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.text"/><manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>'
    with zipfile.ZipFile(odt,"w") as z:
        z.writestr("mimetype","application/vnd.oasis.opendocument.text",compress_type=zipfile.ZIP_STORED)
        z.writestr("content.xml",xml)
        z.writestr("META-INF/manifest.xml",manifest)

    wb=Workbook()
    wb.active.title="BOQ"
    wb.active.append(["Cement",12,3,"=B1*C1"])
    wb.save(source/"cost.xlsx")
    deck=Presentation()
    slide=deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1)).text="Legacy commissioning"
    deck.save(source/"milestone.pptx")
    for source_name,ext,filter_name in (("spec.odt","doc","MS Word 97"),("cost.xlsx","xls","MS Excel 97"),("milestone.pptx","ppt","MS PowerPoint 97")):
        with convert(source/source_name,ext,filter_name) as (converted,_):
            shutil.copy2(converted,root/converted.name)
    with convert(root/"spec.doc","odt","writer8") as (check,_):
        with zipfile.ZipFile(check) as z:
            xml=z.read("content.xml").decode()
            assert "Gypsum" in xml and "table:table-cell" in xml,xml
    files=list(root.iterdir())
    db=run_ingest(root,files)
    try:
        for f in files:
            digest=hashlib.sha256(f.read_bytes()).hexdigest()
            row=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()
            assert row[0]=="PARTIAL",row
            meta=json.loads(row[1])
            assert not meta["legacy_conversion_pending"] and meta["converter"]
            assert hashlib.sha256((Path(db.root_dir)/meta["converted_archive_relpath"]).read_bytes()).hexdigest()==meta["converted_sha256"]
            orig=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(digest,)).fetchone()[0]
            assert hashlib.sha256((Path(db.root_dir)/orig).read_bytes()).hexdigest()==digest
        print("Synthetic legacy records",[(r[0],r[1]) for r in db.execute("SELECT page_no,text_content FROM pdf_pages ORDER BY file_version_id,page_no").fetchall()])
        print("Synthetic legacy FTS",[(r[0],r[1],r[2]) for r in db.execute("SELECT heading_title,source_type,text FROM doc_blocks").fetchall()])
        for term in ("Plaster","Gypsum","commissioning","Cement"):
            assert any(h["source_type"]=="legacy_office_unverified" for h in db.search_doc_blocks(term)),term
        digest=hashlib.sha256((root/"cost.xls").read_bytes()).hexdigest()
        data=json.loads(db.execute("SELECT raw_data_json FROM register_rows WHERE file_version_id=?",(digest,)).fetchone()[0])
        assert data["status"]=="LEGACY_CONVERSION_UNVERIFIED"
        assert data["converted_cells"]["col_4"]["formula"]=="=B1*C1",data
        assert data["original_cached_cells"]["col_3"]["status"]=="LEGACY_VALUE_OR_CACHE_UNVERIFIED",data
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        print("Real binary DOC/XLS/PPT: original and derived hashes verified, recovered text/table/slide/formula review-only, no model")
    finally:
        db.close_all_connections()
