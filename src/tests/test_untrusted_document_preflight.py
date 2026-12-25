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
    # zipfile normalizes backslashes on Windows while writing: create the
    # exact untrusted central/local header bytes on both platforms instead.
    canonical=name.replace("\\","/")
    with zipfile.ZipFile(file,"w") as archive:archive.writestr(canonical,"<data/>")
    if canonical!=name:
        payload=file.read_bytes()
        assert payload.count(canonical.encode())==2
        file.write_bytes(payload.replace(canonical.encode(),name.encode()))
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


def test_native_office_external_relationship_and_formula_not_fetched(tmp_path):
    """Actual native containers preserve local content without fetching URIs."""
    from docx import Document
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from openpyxl import Workbook
    from pptx import Presentation
    from pptx.util import Inches
    word=tmp_path/"linked.docx"
    d=Document();d.add_paragraph("Local specification note 75 mm")
    d.part.relate_to("https://invalid.example/template","http://schemas.openxmlformats.org/officeDocument/2006/relationships/attachedTemplate",is_external=True)
    d.save(word)
    slide=tmp_path/"linked.pptx";p=Presentation()
    shape=p.slides.add_slide(p.slide_layouts[6]).shapes.add_textbox(Inches(1),Inches(1),Inches(4),Inches(1))
    run=shape.text_frame.paragraphs[0].add_run();run.text="Local inspection note"
    run.hyperlink.address="https://invalid.example/source";p.save(slide)
    book=tmp_path/"linked.xlsx";w=Workbook();w.active["A1"]="Local item";w.active["B1"]='=WEBSERVICE("https://invalid.example/value")';w.save(book)
    with patch.object(socket.socket,"connect",side_effect=AssertionError("No outbound connection")),patch("urllib.request.urlopen",side_effect=AssertionError("No external fetch")):
        a=WordExtractor().extract(str(word))
        b=PPTXExtractor().extract(str(slide))
        c=ExcelExtractor().extract(str(book))
    assert a.success and "Local specification note 75 mm" in str(a.records)
    assert a.metadata["external_relationship_counts"]["linked_content"]==1 and a.metadata["partial"]
    assert b.success and "Local inspection note" in str(b.records)
    assert b.metadata["external_relationship_counts"]["hyperlinks"]==1
    assert c.success and "WEBSERVICE" in str(c.records)
    assert "https://invalid.example/value" in str(c.records)
    # No external formula result has been fabricated or evaluated.
    assert c.records[0]["data"]["content"]["col_2"]["cached_value"] is None


def test_legacy_converter_profile_disables_macros_and_updates(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from urllib.parse import urlparse,unquote
    from xml.etree import ElementTree as ET
    from src.engine.extractors import legacy_office
    path=tmp_path/"original.doc";path.write_bytes(b"controlled input")
    monkeypatch.setattr(legacy_office,"executable",lambda:"verified-local-test-soffice")
    ns="{http://openoffice.org/2001/registry}"
    monkeypatch.setenv("SERAPEUM_TEST_PRIVATE_TOKEN","dummy-not-for-child")
    monkeypatch.setenv("JAVA_TOOL_OPTIONS","dummy-not-for-child")
    def fake_run(cmd,**kw):
        assert "SERAPEUM_TEST_PRIVATE_TOKEN" not in kw["env"] and "JAVA_TOOL_OPTIONS" not in kw["env"]
        assert Path(kw["env"]["HOME"]).resolve()==Path(kw["cwd"]).resolve()
        if cmd[-1]=="--version":
            return SimpleNamespace(returncode=0,stdout=b"Local converter test")
        from urllib.request import url2pathname
        uri=cmd[1].split("=",1)[1]
        profile=Path(url2pathname(urlparse(uri).path))
        root=ET.parse(profile/"user"/"registrymodifications.xcu").getroot()
        options={(item.attrib[ns+"path"],prop.attrib[ns+"name"]):prop.findtext("value") for item in root for prop in item}
        common="/org.openoffice.Office.Common/Security/Scripting"
        assert options[(common,"DisableMacrosExecution")]=="true"
        assert options[(common,"BlockUntrustedRefererLinks")]=="true"
        assert options[(common,"MacroSecurityLevel")]=="3"
        assert options[("/org.openoffice.Office.Writer/Content/Update","Link")]=="2"
        assert options[("/org.openoffice.Office.Calc/Content/Update","Link")]=="1"
        Path(cmd[cmd.index("--outdir")+1],"original.odt").write_bytes(b"controlled derivative")
        return SimpleNamespace(returncode=0,stdout=b"")
    monkeypatch.setattr(legacy_office.subprocess,"run",fake_run)
    with legacy_office.convert(path,"odt","writer8") as (output,version):
        assert output.read_bytes()==b"controlled derivative"
        assert path.read_bytes()==b"controlled input"


def test_native_reader_environment_does_not_inherit_secrets_or_injection_options(tmp_path,monkeypatch):
    """An actual harmless child process observes only bounded environment."""
    import json,os,subprocess,sys
    from src.infra.services.reader_process_environment import reader_environment
    names=("SERAPEUM_TEST_PRIVATE_TOKEN","HTTPS_PROXY","JAVA_TOOL_OPTIONS","JDK_JAVA_OPTIONS",
           "_JAVA_OPTIONS","PYTHONPATH","LD_PRELOAD","AWS_SESSION_TOKEN","OPENAI_API_KEY")
    # These are dummy sentinel values; no real credential is read or emitted.
    for name in names:
        monkeypatch.setenv(name,"dummy-not-for-child")
    env=reader_environment(sys.executable,tmp_path)
    assert not any(name in env for name in names)
    script="import os,json,pathlib; print(json.dumps({'present':[k for k in "+repr(names)+" if k in os.environ],'home':str(pathlib.Path.home()),'temp':os.environ['TEMP']}))"
    result=subprocess.run([sys.executable,"-I","-c",script],cwd=tmp_path,env=env,capture_output=True,check=True,timeout=15,text=True)
    observed=json.loads(result.stdout)
    assert not observed["present"]
    assert Path(observed["home"]).resolve()==tmp_path.resolve()
    assert Path(observed["temp"]).resolve()==tmp_path.resolve()
    assert Path(env["PATH"].split(os.pathsep)[0]).resolve()==Path(sys.executable).resolve().parent


def test_frozen_ocr_requires_explicit_app_local_runtime_and_minimal_env(tmp_path,monkeypatch):
    import os,sys
    from types import SimpleNamespace
    from src.engine.extractors import local_ocr
    app=tmp_path/"app"
    app.mkdir()
    (app/"SerapeumAI.exe").touch()
    monkeypatch.setattr(sys,"frozen",True,raising=False)
    monkeypatch.setattr(sys,"executable",str(app/"SerapeumAI.exe"))
    monkeypatch.setattr(local_ocr.shutil,"which",lambda *_:pytest.fail("Frozen OCR may not search PATH"))
    with pytest.raises(RuntimeError,match="App-local"):
        local_ocr._ocr_runtime()
    folder=app/"optional_tools"/"tesseract"
    data=folder/"tessdata"
    data.mkdir(parents=True)
    exe=folder/"tesseract.exe"
    exe.touch()
    monkeypatch.setenv("TESSDATA_PREFIX",str(tmp_path/"untrusted-language-data"))
    monkeypatch.setenv("OPENAI_API_KEY","dummy-not-for-child")
    monkeypatch.setenv("HTTPS_PROXY","dummy-not-for-child")
    def fake_run(args,**kwargs):
        assert Path(args[0])==exe.resolve()
        assert args[1:]==["--list-langs"]
        env=kwargs["env"]
        assert env["TESSDATA_PREFIX"]==str(data.resolve())
        assert "OPENAI_API_KEY" not in env and "HTTPS_PROXY" not in env
        assert Path(env["HOME"]).resolve()==Path(kwargs["cwd"]).resolve()
        assert Path(env["PATH"].split(os.pathsep)[0]).resolve()==folder.resolve()
        return SimpleNamespace(returncode=0,stdout="List of available languages (2):\neng\nara\n")
    monkeypatch.setattr(local_ocr.subprocess,"run",fake_run)
    local_ocr.require_languages("eng+ara")


def test_windows_legacy_converter_excludes_project_path(tmp_path,monkeypatch):
    from src.engine.extractors import legacy_office
    root=tmp_path/"Program Files"
    root.mkdir()
    monkeypatch.setenv("ProgramFiles",str(root))
    monkeypatch.delenv("ProgramFiles(x86)",raising=False)
    project=tmp_path/"project"
    project.mkdir()
    (project/"soffice.com").touch()
    monkeypatch.setenv("PATH",str(project))
    monkeypatch.setattr(legacy_office.shutil,"which",lambda *_:pytest.fail("Windows legacy converter may not search PATH"))
    assert legacy_office._windows_executable() is None
    program=root/"LibreOffice"/"program"
    program.mkdir(parents=True)
    exe=program/"soffice.com"
    exe.touch()
    assert legacy_office._windows_executable()==str(exe.resolve())

def test_packaged_legacy_converter_cannot_launch_unvetted_installed_runtime(tmp_path,monkeypatch):
    import sys
    from src.engine.extractors import legacy_office
    path=tmp_path/"source.doc";path.write_bytes(b"source")
    monkeypatch.setattr(sys,"frozen",True,raising=False)
    assert legacy_office.executable() is None
    monkeypatch.setattr(legacy_office,"executable",lambda:"unvetted-soffice")
    monkeypatch.setattr(legacy_office.subprocess,"run",lambda *a,**kw:pytest.fail("No unrestricted packaged converter"))
    with pytest.raises(RuntimeError,match="AppContainer"):
        with legacy_office.convert(path,"odt","writer8"):pass

def test_optional_converter_failure_keeps_original_native_lane(tmp_path):
    from contextlib import contextmanager
    from unittest.mock import patch
    from src.tests.test_real_legacy_office import run_ingest
    from src.infra.persistence.original_archive import sha256_file,resolve_archive
    from src.engine.extractors import legacy_office
    import json
    p=tmp_path/"source.doc";p.write_bytes(b"invalid synthetic DOC")
    @contextmanager
    def fail(*args):
        raise RuntimeError("controlled converter failure")
        yield
    with patch.object(legacy_office,"executable",return_value="source-only-fixture"),patch.object(legacy_office,"convert",side_effect=fail):
        db=run_ingest(tmp_path,[p])
    try:
        row=db.execute("SELECT er.status,er.diagnostics_json,fv.archive_relpath FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id").fetchone()
        info=json.loads(row[1]);assert row[0]=="PARTIAL" and info["legacy_conversion_status"]=="HOLD_FAILED"
        assert info["native_doc_field_status"]=="HOLD" and not db.search_doc_blocks("synthetic")
        assert resolve_archive(db.root_dir,sha256_file(p),row[2]).read_bytes()==p.read_bytes()
    finally:db.close_all_connections()
