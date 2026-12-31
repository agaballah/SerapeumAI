"""Actual mounted PDF source-byte compatibility and measured storage delta."""
import hashlib,json,sqlite3,time
from pathlib import Path
import pytest
from reportlab.pdfgen import canvas
from src.infra.persistence.native_payload_codec import (
    MAGIC,MAX_RAW_BYTES,decode_payload,encode_payload,verify_compact_rows,RECORD_TYPES)
from src.tests.test_engineering_document_workflow import run_ingest

def _source(path):
    c=canvas.Canvas(str(path),pagesize=(842,595))
    for page in range(3):
        for i in range(300):
            x=15+2*(i%100);y=10+3*i//100
            c.line(x,y,x+1,y+40)
        for i in range(25):
            c.drawString(20,550-i*14,f"Sheet {page+1}: Door D{i:03d}, width 900 mm, fire rating 60 minutes")
        c.showPage()
    c.save()

def _measure(root,source):
    start=time.monotonic();db=run_ingest(root,[source]);elapsed=time.monotonic()-start
    vid=db.execute("SELECT file_version_id FROM file_versions").fetchone()[0]
    raw=[]
    for r in db.execute("SELECT record_type,raw_json,derivative_sha256 FROM native_reader_records ORDER BY ordinal"):
        if r[0] in RECORD_TYPES:
            assert hashlib.sha256(r[1].encode()).hexdigest()==r[2]
            raw.append(tuple(r))
    info=json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0])
    from src.application.services.pdfium_raw_vector_review import read_page as vector
    from src.application.services.pdfium_raw_text_review import read_page as text
    from src.application.services.pdf_authored_text_review import read_page as authored
    receipts=[]
    for n in range(1,4):
        for service in (vector,text,authored):
            result=service(db,vid,n)
            assert result["status"] not in ("HOLD",),result
            # Current run IDs differ but exact raw payload hashes must agree.
            receipts.append(result["manifest"]["chunk_set_sha256"])
    from src.application.services.file_inspector_presentation import build_versioned_inspector_payload,resolve_inspector_version
    inspector=build_versioned_inspector_payload(db,resolve_inspector_version(db,file_version_id=vid),page_no=1)
    assert "300 path occurrences verified" in inspector["raw_deterministic_extraction"]
    assert "Door D000, width 900 mm, fire rating 60 minutes" in db.execute("SELECT text_content FROM pdf_pages WHERE file_version_id=? AND page_no=1",(vid,)).fetchone()[0]
    schema=[tuple(r) for r in db.execute("PRAGMA table_info(native_reader_records)")]
    measured=db.execute("SELECT COUNT(*),SUM(length(CAST(raw_json AS BLOB))),SUM(typeof(raw_json)='blob') FROM native_reader_records WHERE record_type IN (?,?,?)",tuple(RECORD_TYPES)).fetchone()
    pages=db.execute("PRAGMA page_count").fetchone()[0];page_size=db.execute("PRAGMA page_size").fetchone()[0]
    assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    checkpoint=db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    assert checkpoint[0]==0 # writer stopped; measure actual checkpointed DB, not stale main file
    db_path=db.db_path;db.close_all_connections()
    return {"raw":raw,"receipts":receipts,"schema":schema,"measured":tuple(measured),"db_bytes":Path(db_path).stat().st_size,
            "page_bytes":pages*page_size,"elapsed_seconds":round(elapsed,3),"info":info,"db_path":db_path,"vid":vid}

def test_actual_pdf_storage_and_legacy_compatibility(tmp_path,monkeypatch):
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    baseline=tmp_path/"baseline";baseline.mkdir()
    compact=tmp_path/"compact";compact.mkdir()
    p=baseline/"dense.pdf";_source(p)
    q=compact/"dense.pdf";q.write_bytes(p.read_bytes())
    with monkeypatch.context() as m:
        m.setattr("src.infra.persistence.native_payload_codec.encode_payload",lambda text,sha:text)
        a=_measure(baseline,p)
    b=_measure(compact,q)
    assert a["raw"]==b["raw"] and a["receipts"]==b["receipts"] and a["schema"]==b["schema"]
    assert a["measured"][0]==b["measured"][0] and a["measured"][2]==0 and b["measured"][2]>0
    assert b["measured"][1]<a["measured"][1]*.6 and b["db_bytes"]<a["db_bytes"]
    assert b["info"]["native_payload_storage"]["logical_bytes"]==a["measured"][1]
    assert b["info"]["native_payload_storage"]["stored_payload_bytes"]==b["measured"][1]
    print("MEASURED",json.dumps({name:{k:m[k] for k in ("measured","db_bytes","page_bytes","elapsed_seconds")} for name,m in (("baseline",a),("compact",b))}))
    # Independent SQLite connection proves physical compact bytes, exact decode,
    # and mixed legacy TEXT + compact BLOB compatibility without app metadata.
    with sqlite3.connect(b["db_path"]) as conn:
        assert verify_compact_rows(conn)==b["measured"][2]
        row=conn.execute("SELECT run_id,ordinal,raw_json,derivative_sha256 FROM native_reader_records WHERE typeof(raw_json)='blob' LIMIT 1").fetchone()
        assert row[2].startswith(MAGIC)
        decoded=decode_payload(row[2],row[3])
        conn.execute("UPDATE native_reader_records SET raw_json=? WHERE run_id=? AND ordinal=?",(decoded,row[0],row[1]))
        conn.commit()
        assert verify_compact_rows(conn)==b["measured"][2]-1
    # New app opening mixed storage still returns the same exact logical records.
    from src.infra.persistence.database_manager import DatabaseManager
    for root,expected in ((baseline,a),(compact,b)):
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        try:
            reopened=[tuple(r) for r in db.execute("SELECT record_type,raw_json,derivative_sha256 FROM native_reader_records ORDER BY ordinal") if r[0] in RECORD_TYPES]
            assert reopened==expected["raw"] # original legacy TEXT and mixed new rows
        finally:db.close_all_connections()
    # Corrupt one physical compact vector record without changing its manifest.
    # The mounted reader and real backup path must both refuse it, not silently
    # substitute source text or trust an apparently intact SQLite page.
    db=DatabaseManager(str(compact/".serapeum"),project_id="offline")
    try:
        row=db.execute("SELECT run_id,ordinal,raw_json AS stored_payload FROM native_reader_records WHERE typeof(raw_json)='blob' AND record_type='pdf_raw_vector_chunk' ORDER BY ordinal LIMIT 1").fetchone()
        damaged=row["stored_payload"][:-1]+bytes([row["stored_payload"][-1]^1])
        db.execute("UPDATE native_reader_records SET raw_json=? WHERE run_id=? AND ordinal=?",(damaged,row["run_id"],row["ordinal"]))
        db.commit()
        from src.application.services.pdfium_raw_vector_review import read_page
        assert read_page(db,b["vid"],1)["status"]=="HOLD"
    finally:db.close_all_connections()
    from src.application.services.project_backup import create_backup
    backup=tmp_path/"backups";backup.mkdir()
    with pytest.raises(ValueError,match="Compact native source"):
        create_backup(compact,b["db_path"],backup)

def test_codec_rejects_tamper_oversized_and_trailing_stream():
    text=json.dumps({"words":["door 900mm"]*1000},ensure_ascii=False)
    sha=hashlib.sha256(text.encode()).hexdigest()
    payload=encode_payload(text,sha)
    assert isinstance(payload,bytes) and decode_payload(payload,sha)==text
    assert decode_payload(text)==text
    for v in (payload[:-1],payload+b"junk",bytes([payload[0]^1])+payload[1:],
              payload[:len(MAGIC)]+(MAX_RAW_BYTES+1).to_bytes(4,"big")+payload[len(MAGIC)+4:]):
        with pytest.raises(ValueError):decode_payload(v,sha)
    with pytest.raises(ValueError):decode_payload(payload,"0"*64)
    with pytest.raises(ValueError):encode_payload(text,"0"*64)

def test_backup_verification_rejects_compact_wrong_record_family_and_payload():
    text=json.dumps({"source":"a"*3000})
    sha=hashlib.sha256(text.encode()).hexdigest()
    payload=encode_payload(text,sha)
    conn=sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE native_reader_records(record_type,raw_json,derivative_sha256)")
    conn.execute("INSERT INTO native_reader_records VALUES (?,?,?)",("pdf_raw_vector_chunk",payload,sha))
    assert verify_compact_rows(conn)==1
    conn.execute("UPDATE native_reader_records SET derivative_sha256=?",("0"*64,))
    with pytest.raises(ValueError):verify_compact_rows(conn)
    conn.execute("UPDATE native_reader_records SET record_type='other',derivative_sha256=?",(sha,))
    with pytest.raises(ValueError):verify_compact_rows(conn)
    conn.close()
