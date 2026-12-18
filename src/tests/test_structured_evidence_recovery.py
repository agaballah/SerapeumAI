"""Validate all native structured text extensions through persisted retrieval."""
import hashlib
import json
import sqlite3
import shutil
from contextlib import closing
from pathlib import Path
from src.tests.test_real_legacy_office import run_ingest
from src.infra.persistence.database_manager import DatabaseManager


def test_native_text_structured_search_and_restore(tmp_path):
    root=tmp_path/"source"
    root.mkdir()
    inputs={
        "note.txt":("A"*2000+"\nLateTextMarker المساحة\n","text","LateTextMarker"),
        "readme.md":("# MarkdownMarker\n","text","MarkdownMarker"),
        "issue.log":("LogMarker status running\n","text","LogMarker"),
        "data.json":(json.dumps({"data":"B"*2000,"engineering":"JsonMarker المساحة"},ensure_ascii=False),"json","JsonMarker"),
        "config.yaml":("setting: YamlMarker\n","yaml","YamlMarker"),
        "config.yml":("setting: YmlMarker\n","yaml","YmlMarker"),
        "design.xml":("<project><name>XmlMarker</name></project>","xml","XmlMarker"),
        "schedule.csv":('material,quantity\n"CsvMarker, plaster",12\n',"csv","CsvMarker"),
        "schedule.tsv":("material\tquantity\nTsvMarker\t12\n","tsv","TsvMarker"),
    }
    for name,(content,_,_) in inputs.items():
        (root/name).write_bytes(content.encode("utf-8"))
    mpp=root/"native.mpp"
    mpp.write_bytes(b"Unsupported format fixture, not real MPP")
    db=run_ingest(root,[root/name for name in inputs]+[mpp])
    def verify(db):
        for name,(content,kind,term) in inputs.items():
            digest=hashlib.sha256(content.encode("utf-8")).hexdigest()
            page=db.execute("SELECT text_content FROM pdf_pages WHERE file_version_id=?",(digest,)).fetchone()
            assert page[0]==content
            assert any(h["source_type"]==kind and term in h["text"] and h["heading_title"].startswith("Lines ") and len(h["text"])<=1000
                       for h in db.search_doc_blocks(term)),term
            assert db.execute("SELECT status FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]=="SUCCESS"
            rel=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(digest,)).fetchone()[0]
            assert hashlib.sha256((Path(db.root_dir)/rel).read_bytes()).hexdigest()==digest
        held=db.execute("SELECT er.status,er.diagnostics_json FROM extraction_runs er JOIN file_versions fv ON fv.file_version_id=er.file_version_id WHERE fv.file_ext='.mpp'").fetchone()
        assert held[0]=="PARTIAL" and json.loads(held[1])["schedule_status"]=="ARCHIVE_ONLY"
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    try:
        verify(db)
        restore=tmp_path/"recovered"/".serapeum"
        restore.mkdir(parents=True)
        with closing(sqlite3.connect(db.db_path)) as live, closing(sqlite3.connect(restore/Path(db.db_path).name)) as saved:
            live.backup(saved)
        shutil.copytree(Path(db.root_dir)/"originals",restore/"originals")
    finally:
        db.close_all_connections()
    recovered=DatabaseManager(str(restore),project_id="offline")
    try:
        verify(recovered)
        print("Structured text acceptance: all 9 formats/extensions, exact decoded text, late-match span, source archive, independent recovery; MPP held")
    finally:
        recovered.close_all_connections()
