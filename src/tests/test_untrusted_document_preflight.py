"""Bounded untrusted-input tests against source readers and mounted intake."""
import hashlib
import socket
import zipfile
from unittest.mock import patch
from pathlib import Path
import pytest

from src.engine.extractors.document_preflight import validate_office_package, DocumentHold
from src.engine.extractors.word_extractor import WordExtractor
from src.engine.extractors.pptx_extractor import PPTXExtractor
from src.engine.extractors.excel_extractor import ExcelExtractor
from src.engine.extractors.xml_extractor import XmlExtractor
from src.tests.test_model_independent_sync import create_manager,statuses,until
from src.infra.persistence.database_manager import DatabaseManager
from src.application.jobs.ingest_file_job import IngestFileJob

@pytest.mark.parametrize("name",["../outside.xml","/absolute.xml","C:/path.xml","foo\\bar.xml"])
def test_archive_member_escape_held(tmp_path,name):
    file=tmp_path/"unsafe.docx"
    with zipfile.ZipFile(file,"w") as archive:archive.writestr(name,"<data/>")
    with pytest.raises(DocumentHold,match="Unsafe Office package member"):
        validate_office_package(file)
    assert not (tmp_path.parent/"outside.xml").exists()

def test_duplicate_and_bounded_expansion(tmp_path,monkeypatch):
    import src.engine.extractors.document_preflight as preflight
    file=tmp_path/"unsafe.xlsx"
    with zipfile.ZipFile(file,"w") as archive:
        archive.writestr("xl/workbook.xml","<workbook/>")
        archive.writestr("XL/WORKBOOK.XML","<workbook/>")
    with pytest.raises(DocumentHold,match="Duplicate"):
        validate_office_package(file)
    # Lower only the resource budget for a small controlled test, not the
    # expected policy or a real source. The decompressed size is exact.
    with zipfile.ZipFile(file,"w",zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/media/data.bin",b"x"*4096)
    monkeypatch.setattr(preflight,"MAX_PART_BYTES",1024)
    with pytest.raises(DocumentHold,match="uncompressed content"):
        validate_office_package(file)

@pytest.mark.parametrize(("suffix","extractor"),[("docx",WordExtractor),("pptx",PPTXExtractor),("xlsx",ExcelExtractor),("xlsm",ExcelExtractor)])
def test_office_xml_entity_held_without_network_or_evidence(tmp_path,suffix,extractor):
    secret=tmp_path/"secret.txt"
    secret.write_text("PRIVATE-DATA-NOT-A-PROJECT-SOURCE")
    file=tmp_path/("unsafe."+suffix)
    content='<!DOCTYPE data [<!ENTITY leak SYSTEM "'+secret.as_uri()+'">]><data>&leak;</data>'
    with zipfile.ZipFile(file,"w") as archive:
        archive.writestr("part.xml",content)
    with patch.object(socket.socket,"connect",side_effect=AssertionError("No network")):
        result=extractor().extract(str(file))
    assert not result.success and not result.records
    assert "DTD or external XML entity" in " ".join(result.diagnostics)
    assert "PRIVATE-DATA-NOT-A-PROJECT-SOURCE" not in str(result)

def test_standalone_xml_dtd_and_deep_nesting_held(tmp_path):
    p=tmp_path/"bad.xml"
    p.write_text('<!DOCTYPE a [<!ENTITY x "expanded">]><a>&x;</a>')
    r=XmlExtractor().extract(str(p))
    assert not r.success and "DTD or external XML entity" in " ".join(r.diagnostics)
    p.write_text("<a>"*150+"</a>"*150)
    r=XmlExtractor().extract(str(p))
    assert not r.success and "structure exceeds" in " ".join(r.diagnostics)
    p.write_text("<data><length unit='mm'>250</length></data>")
    assert XmlExtractor().extract(str(p)).success

def test_mounted_rejection_retains_exact_original_without_facts(tmp_path):
    p=tmp_path/"unsafe.docx"
    with zipfile.ZipFile(p,"w") as archive:archive.writestr("word/document.xml",'<!DOCTYPE d SYSTEM "https://invalid.example/"> <d/>')
    digest=hashlib.sha256(p.read_bytes()).hexdigest()
    db=DatabaseManager(str(tmp_path/".serapeum"),project_id="offline")
    db.upsert_project(project_id="offline",name="Offline",root=str(tmp_path))
    manager=create_manager(db)
    try:
        with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")),patch.object(socket.socket,"connect",side_effect=AssertionError("No outbound connection")):
            manager.start()
            manager.submit(IngestFileJob("untrusted-source","offline",str(p)))
            rows=until(lambda: statuses(db) if db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status='FAILED'").fetchone()[0] and not any(r[1] in ("PENDING","RUNNING") for r in statuses(db)) else None,timeout=60)
            assert any(r[0]=="EXTRACT" and r[1]=="FAILED" for r in rows)
            manager.stop()
        row=db.execute("SELECT archive_relpath FROM file_versions WHERE sha256=?",(digest,)).fetchone()
        assert row and (Path(db.root_dir)/row[0]).read_bytes()==p.read_bytes()
        receipt=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()
        assert receipt and receipt[0]=="FAILED" and "DTD or external XML entity" in receipt[1]
        assert db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
        assert db.execute("SELECT COUNT(*) FROM doc_blocks").fetchone()[0]==0
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:manager.stop();db.close_all_connections()
