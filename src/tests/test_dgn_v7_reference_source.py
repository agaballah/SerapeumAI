import struct
from src.document_processing.dgn_v7_reference_source import capture_reference, needs_reference_backfill

def src(typ=5,level=9):
    b=bytearray(534);b[0]=level;b[1]=typ
    struct.pack_into("<H",b,2,len(b)//2-2)
    for offset,start,s in ((36,38,b'..\\reference.dgn'),(292,294,b'ATT1'),(316,318,b'Architectural')):
        struct.pack_into("<H",b,offset,len(s));b[start:start+len(s)]=s
    b[103]=1;struct.pack_into("<H",b,492,5)
    struct.pack_into("<4H",b,272,0x4080,0,0,0) # VAX 1.0
    struct.pack_into("<4H",b,200,0xc080,0,0,0) # VAX -1.0
    struct.pack_into("<HH",b,494,0xffff,0xffff) # -1 UOR
    return b

def capture(b,t=5,l=9,deleted=False):
    return capture_reference(b,3,1000,t,l,deleted)

def test_native_reference_identity_geometry_source():
    b=src();o=capture(b);f=o["fields"]
    assert o["status"]=="SOURCE_V7_REFERENCE_REVIEW_ONLY"
    assert f["file"]==r"..\reference.dgn" and f["conversion"]==1.0 and f["matrix_raw"][0]==-1.0
    assert f["clip_count"]==5 and f["clip_polygon_uor"][0]==[-1,0]
    assert o["field_source_spans"]["file_source_bytes"]==[1038,1054]
    assert not o["can_govern_measurement"] and o["dependency_status"]=="NOT_RESOLVED_OR_OPENED"

def test_type66_and_absolute_path_are_unresolved():
    b=src(66,5)
    name=b"C:\\not-there\\original.dgn";struct.pack_into("<H",b,36,len(name));b[38:38+len(name)]=name
    o=capture(b,66,5)
    assert o["fields"]["file"]==name.decode() and o["dependency_status"]=="NOT_RESOLVED_OR_OPENED"
    assert capture(b,66,6) is None

def test_deleted_and_unknown_encoding():
    b=src();b[1]|=128
    assert capture(b,deleted=True)["status"]=="DELETED_SOURCE_REVIEW_ONLY"
    b=src();b[38]=0xff;o=capture(b)
    assert o["status"]=="PARTIAL_SOURCE_HOLD" and o["fields"]["file"] is None and o["encoded_text"]["file"]["raw_hex"].startswith("ff")

def test_invalid_framing_count_text_and_reserved_real():
    for at,val in ((2,4),(36,66),(492,8193),(272,0x8000)):
        b=src();struct.pack_into("<H",b,at,val)
        assert capture(b)["status"]=="SOURCE_V7_REFERENCE_LAYOUT_HELD"
    assert capture(src()[:-2])["status"]=="SOURCE_V7_REFERENCE_LAYOUT_HELD"

def test_backfill_once_only_v7_prior_attempt_absent():
    info={"dgn_status":"read_only","native_ezdgn":{"format":{"kind":"V7"}}}
    assert needs_reference_backfill(info)
    assert not needs_reference_backfill({**info,"v7_reference_source_status_counts":{}})
    assert not needs_reference_backfill({**info,"native_ezdgn":{"format":{"kind":"V8"}}})

def test_archive_bound_source_record_integrity_and_tamper(tmp_path):
    import sqlite3,json,hashlib
    from src.application.services.dgn_reference_source_review import read_references
    b=bytes(src());archive=tmp_path/'source.dgn';archive.write_bytes(bytes(1000)+b)
    digest=hashlib.sha256(archive.read_bytes()).hexdigest()
    db=sqlite3.connect(":memory:")
    db.execute("CREATE TABLE native_reader_records(run_id,file_version_id,ordinal,raw_json,derivative_sha256)")
    payload={"v7_reference_attachment_observation":capture(b)}
    db.execute("INSERT INTO native_reader_records VALUES(?,?,?,?,?)",("r","v",1,json.dumps(payload),digest))
    version={"file_version_id":"v","sha256":digest};run={"run_id":"r","status":"PARTIAL"}
    info={"v7_reference_source_count":1,"v7_reference_source_status_counts":{"SOURCE_V7_REFERENCE_REVIEW_ONLY":1}}
    assert read_references(db,version,run,archive,info)["status"]=="SOURCE_V7_REFERENCES_REVIEW_ONLY"
    payload["v7_reference_attachment_observation"]["fields"]["file"]="tampered"
    db.execute("UPDATE native_reader_records SET raw_json=?",(json.dumps(payload),))
    assert read_references(db,version,run,archive,info)["reason"]=="REFERENCE_RECORD_ARCHIVE_MISMATCH"
    db.close()
