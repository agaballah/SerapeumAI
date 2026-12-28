"""Original authored review markup retained without accepting/rejecting revisions."""
import json
from hashlib import sha256
from zipfile import ZipFile
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from src.engine.extractors.base import ExtractionResult
from src.engine.extractors.word_review_source import append_word_review_source
from src.tests.test_real_legacy_office import run_ingest


def test_word_review_native_spans_in_project(tmp_path):
    root=tmp_path/"project";root.mkdir();p=root/"spec.docx"
    doc=Document();para=doc.add_paragraph("Governing text")
    for tag,content,leaf in (("ins","NEW 35 MPa","t"),("del","OLD 25 MPa","delText")):
        revision=OxmlElement("w:"+tag);revision.set(qn("w:id"),"1" if tag=="ins" else "2")
        revision.set(qn("w:author"),"Reviewer")
        run=OxmlElement("w:r");text=OxmlElement("w:"+leaf);text.text=content
        run.append(text);revision.append(run);para._p.append(revision)
    doc.save(p);digest=sha256(p.read_bytes()).hexdigest()
    db=run_ingest(root,[p])
    try:
        rows=db.execute("SELECT raw_json FROM native_reader_records WHERE file_version_id=? AND record_type='word_review_source' ORDER BY ordinal",(digest,)).fetchall()
        records=[json.loads(r[0]) for r in rows]
        assert [r["kind"] for r in records]==["ins","del"]
        assert [n["text"] for r in records for n in r["nodes"] if n["text"]]==["NEW 35 MPa","OLD 25 MPa"]
        assert all(r["source_kind"]=="NATIVE_WORD_REVIEW_ONLY" and r["source_sha256"]==digest for r in records)
        # Neither inserted nor deleted text is silently promoted into normal project text.
        assert not db.search_doc_blocks("OLD 25 MPa")
        assert not db.search_doc_blocks("NEW 35 MPa")
        assert db.execute("SELECT status FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]=="PARTIAL"
        # Combined chart + Word review ordinals must not collide.
        stub=ExtractionResult(records=[{"type":"native_reader_record","data":{"ordinal":4}}],metadata={})
        append_word_review_source(stub,p,{"source_sha256":digest,"run_id":"test"})
        assert [r["data"]["ordinal"] for r in stub.records[:3]]==[4,5,6]
        assert [r["data"]["ordinal"] for r in stub.records]==list(range(4,4+len(stub.records)))
        assert all(x["data"]["record_type"]=="word_numbering_source" for x in stub.records[3:])
    finally:
        db.close_all_connections()
