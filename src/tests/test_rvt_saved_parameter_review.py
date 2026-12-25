import json
import sqlite3
from types import SimpleNamespace
import pytest
from src.application.services.file_inspector_presentation import build_rvt_element_parameter_payload
from src.infra.persistence.original_archive import capture_original


@pytest.fixture
def saved(tmp_path):
    source=tmp_path/"sample.rvt";source.write_bytes(b"original native data")
    derived=tmp_path/"sample.ifc";derived.write_bytes(b"review derivative")
    root=tmp_path/"archive"
    src,sp,*_=capture_original(source,root)
    digest,dp,*_=capture_original(derived,root)
    conn=sqlite3.connect(":memory:");conn.row_factory=sqlite3.Row
    conn.executescript("""
    CREATE TABLE file_registry(file_id TEXT,project_id TEXT);
    CREATE TABLE file_versions(file_version_id TEXT,file_id TEXT,source_path TEXT,sha256 TEXT,archive_relpath TEXT);
    CREATE TABLE extraction_runs(run_id TEXT,file_version_id TEXT,status TEXT,diagnostics_json TEXT);
    CREATE TABLE native_reader_records(run_id TEXT,file_version_id TEXT,ordinal INTEGER,
    native_or_derivative_id TEXT,record_type TEXT,raw_json TEXT,derivative_sha256 TEXT);
    """)
    conn.execute("INSERT INTO file_registry VALUES ('f','p')")
    conn.execute("INSERT INTO file_versions VALUES ('v','f',?,?,?)",(str(source),src,sp))
    info={"reader":"rvt-rs","original_sha256":src,"native_reader_status":"DERIVATIVE_REVIEW_ONLY",
          "derivative_sha256":digest,"derivative_archive_relpath":dp,"reader_revision":"0.31.0"}
    conn.execute("INSERT INTO extraction_runs VALUES ('r','v','PARTIAL',?)",(json.dumps(info),))
    params=[{"parameter_id":-1,"name":None,"value":2.5,"level":"type","source_element_id":3,"si_value":None},
            {"parameter_id":-2,"name":"Description","value":"Glass","level":"instance","source_element_id":42}]
    conn.execute("INSERT INTO native_reader_records VALUES ('r','v',201,'42','Wall',?,?)",
                 (json.dumps({"id":42,"class_name":"Wall","parameters":params}),digest))
    yield SimpleNamespace(execute=conn.execute,root_dir=root,project_id="p"),conn,params,root/sp,root/dp
    conn.close()


def test_exact_raw_parameter_lookup_beyond_preview(saved):
    db,_,params,*_=saved
    p=build_rvt_element_parameter_payload(db,"v",42)
    assert p["parameters"]==params and p["parameter_count"]==2
    assert p["record_ordinal"]==201 and p["status"].endswith("REVIEW_ONLY")
    assert p["parameters"][0]["name"] is None and p["parameters"][0]["si_value"] is None

@pytest.mark.parametrize("case",["wrong-project","missing-element","wrong-version","source-tamper","derivative-tamper","ambiguous","latest-failed","wrong-id"])
def test_lookup_fails_closed(saved,case):
    db,conn,params,src,der=saved
    version,element="v",42
    if case=="wrong-project":db.project_id="elsewhere"
    if case=="missing-element":element=99
    if case=="wrong-version":version="absent"
    if case=="source-tamper":src.chmod(0o644);src.write_bytes(b"changed")
    if case=="derivative-tamper":der.chmod(0o644);der.write_bytes(b"changed")
    if case=="ambiguous":conn.execute("INSERT INTO native_reader_records SELECT * FROM native_reader_records")
    if case=="latest-failed":conn.execute("INSERT INTO extraction_runs VALUES ('r2','v','FAILED','{}')")
    if case=="wrong-id":conn.execute("UPDATE native_reader_records SET raw_json=?", (json.dumps({"id":43,"class_name":"Wall","parameters":params}),))
    with pytest.raises(ValueError):
        build_rvt_element_parameter_payload(db,version,element)
