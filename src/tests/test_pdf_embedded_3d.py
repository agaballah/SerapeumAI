"""Source-bound optional PRC/U3D extraction; no 3D or annotation action is executed."""
from pathlib import Path
import json
from unittest.mock import patch
from pypdf import PdfWriter
from pypdf.generic import NameObject,DictionaryObject,DecodedStreamObject,ArrayObject,NumberObject
from src.tests.test_real_legacy_office import run_ingest
from src.infra.persistence.original_archive import sha256_file

def make_pdf(path):
    writer=PdfWriter();page=writer.add_blank_page(width=100,height=100)
    payload=DecodedStreamObject();payload.set_data(b"PRC synthetic stream, test-only")
    payload[NameObject("/Subtype")]=NameObject("/PRC")
    annot=DictionaryObject({NameObject("/Type"):NameObject("/Annot"),NameObject("/Subtype"):NameObject("/3D"),
       NameObject("/Rect"):ArrayObject([NumberObject(0),NumberObject(0),NumberObject(100),NumberObject(100)]),
       NameObject("/3DD"):writer._add_object(payload)})
    page[NameObject("/Annots")]=ArrayObject([writer._add_object(annot)])
    writer.write(path)

def test_no_native_helper_archives_stream_and_reports_hold(tmp_path):
    p=tmp_path/"model.pdf";make_pdf(p)
    with patch("src.engine.extractors.pdf_embedded_3d.helper_for",return_value=None):
        db=run_ingest(tmp_path,[p],deferred_count=1)
    try:
        row=db.execute("SELECT status,diagnostics_json FROM extraction_runs").fetchone();info=json.loads(row[1])
        receipt=info["pdf_embedded_3d_receipts"][0]
        assert row[0]=="PARTIAL" and receipt["status"]=="RAW_STREAM_ARCHIVED"
        assert sha256_file(Path(db.root_dir)/receipt["stream_archive_relpath"])==receipt["stream_sha256"]
        assert db.execute("SELECT COUNT(*) FROM native_reader_records WHERE record_type LIKE 'pdf_3d_%'").fetchone()[0]==0
    finally:db.close_all_connections()

def test_decoded_records_are_separate_from_certified_facts(tmp_path):
    p=tmp_path/"model.pdf";make_pdf(p)
    def mock_cli(helper,source,target,max_output):
        assert source.read_bytes().startswith(b"PRC")
        target.write_text(json.dumps({"model_tree":{"name":"Assembly","children":[{"name":"Door"}]},
                "tessellations":[{"vertices":[{"position":[0,0,0]},{"position":[1,0,0]},{"position":[0,1,0]}],
                                  "primitives":[{"type":"triangles","indices":[0,1,2]}]}]}))
    # The decoder is intentionally a fixture, not a real native executable.
    # Simulate only the child launch, keeping private worker CAS, actual
    # extractor, serialized receipt and real parent verification/persistence.
    def fixture_launch(work,timeout):
        import hashlib
        from src.workers.document_reader_worker import request_from_disk,read_source,encode,SCHEMA,allowed_record
        from src.engine.extractors.pdf_record_spool import PdfRecordSpool
        from src.engine.extractors import local_ocr
        req,source=request_from_disk(work);ctx=req["context"]
        cas=work/"derivatives";cas.mkdir()
        spool=PdfRecordSpool(work)
        token=local_ocr._worker_languages.set(req["ocr_languages"])
        try:
            result=read_source("pdf",source,{**ctx,"pdf_backend":req["pdf_backend"],"db_root":cas,"pdf_record_spool":spool},True)
            records=list(result.records)
            assert all(allowed_record("pdf",r,ctx) for r in records)
            raw=b"".join(encode(r)+b"\n" for r in records)
            (work/"records.ndjson").write_bytes(raw)
            manifest={"schema":SCHEMA,"nonce":req["nonce"],"route":"pdf","source_sha256":ctx["source_sha256"],
              "success":result.success,"metadata":result.metadata,"diagnostics":result.diagnostics,
              "record_count":len(records),"record_bytes":len(raw),"record_sha256":hashlib.sha256(raw).hexdigest()}
            (work/"manifest.json").write_bytes(encode(manifest))
        finally:spool.close();local_ocr._worker_languages.reset(token)
    with patch("src.engine.extractors.pdf_embedded_3d.helper_for",return_value=Path("test-helper")),patch("src.engine.extractors.pdf_embedded_3d._run",side_effect=mock_cli),patch("src.infra.services.document_reader_process._launch_source",side_effect=fixture_launch):
        db=run_ingest(tmp_path,[p],deferred_count=1)
    try:
        row=db.execute("SELECT status,diagnostics_json FROM extraction_runs").fetchone()
        receipt=json.loads(row[1])["pdf_embedded_3d_receipts"][0]
        assert row[0]=="PARTIAL" and receipt["status"]=="DECODED_REVIEW_ONLY"
        assert (receipt["node_count"],receipt["tessellation_count"],receipt["mesh_count"],receipt["triangle_count"])==(2,1,1,1)
        assert sha256_file(Path(db.root_dir)/receipt["decoded_archive_relpath"])==receipt["decoded_sha256"]
        rows=db.execute("SELECT record_type,raw_json FROM native_reader_records WHERE record_type LIKE 'pdf_3d_%' ORDER BY ordinal").fetchall()
        assert len(rows)==3
        assert json.loads(rows[1][1])["data"]["parent_index"]==0
        assert json.loads(rows[2][1])["data"]["vertices"][1]["position"]==[1,0,0]
        assert not db.execute("SELECT 1 FROM facts WHERE fact_type LIKE '%quantity%'").fetchone()
    finally:db.close_all_connections()
