"""Actual mounted source jobs: avoid duplicate deterministic reader work,
but never reuse file-version identity, raw run envelopes or facts."""
import json
from src.tests.test_engineering_document_workflow import run_ingest

def test_mounted_exact_literal_copies_keep_separate_versions_and_runs(tmp_path,monkeypatch):
    first=tmp_path/"first.csv";second=tmp_path/"Second.csv";changed=tmp_path/"Changed.csv";different=tmp_path/"Other.tsv"
    first.write_text("item,qty\nDoor,12\nWindow,3\n")
    second.write_bytes(first.read_bytes());changed.write_text("item,qty\nDoor,13\nWindow,3\n");different.write_bytes(first.read_bytes())
    files=[first,second,changed,different]
    from src.infra.services import document_reader_process as proc
    original=proc.execute_reader
    launches=[]
    def capture(route,source,context,**kw):
        launches.append((route,context["source_sha256"],context["run_id"]))
        return original(route,source,context,**kw)
    monkeypatch.setattr(proc,"execute_reader",capture)
    db=run_ingest(tmp_path,files)
    try:
        rows=db.execute("""SELECT v.source_path,v.file_version_id,v.sha256,e.run_id,e.status,e.diagnostics_json
          FROM file_versions v JOIN extraction_runs e ON e.file_version_id=v.file_version_id ORDER BY v.source_path""").fetchall()
        assert len(rows)==4 and len({r[1] for r in rows})==4 and len({r[3] for r in rows})==4
        assert len(launches)==3 # changed bytes and distinct extension read fresh
        pair=[r for r in rows if r[0] in (str(first),str(second))]
        assert pair[0][2]==pair[1][2]
        rebound=[r for r in pair if json.loads(r[5]).get("exact_content_reuse")]
        assert len(rebound)==1 and all(r[4]=="SUCCESS" for r in pair)
        reused=rebound[0];origin=next(r for r in pair if r[1]!=reused[1])
        meta=json.loads(reused[5]);receipt=meta["exact_content_reuse"]
        assert receipt["origin_file_version_id"]==origin[1] and receipt["origin_extraction_run_id"]==origin[3]
        assert receipt["new_file_version_id"]==reused[1] and receipt["new_extraction_run_id"]==reused[3] and not receipt["facts_reused"]
        assert meta["source_path"]==reused[0]
        raws=[]
        for row in pair:
            values=db.execute("SELECT run_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? ORDER BY ordinal",(row[1],)).fetchall()
            assert values and all(v[0]==row[3] for v in values)
            raws.append([(v[1],v[2]) for v in values])
        assert raws[0]==raws[1]
        for f in files:
            assert db.execute("SELECT COUNT(*) FROM documents WHERE abs_path=?",(str(f),)).fetchone()[0]==1
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:db.close_all_connections()

def test_each_other_enabled_literal_route_uses_one_verified_reader(tmp_path,monkeypatch):
    content={"txt":"Door 900 mm\n","json":'{"door":"900 mm","qty":2}\n',"yaml":"door: 900 mm\nqty: 2\n"}
    files=[]
    for ext,text in content.items():
        first=tmp_path/f"First.{ext}";second=tmp_path/f"Second.{ext}"
        first.write_text(text);second.write_bytes(first.read_bytes());files.extend((first,second))
    from src.infra.services import document_reader_process as proc
    original=proc.execute_reader
    launches=[]
    def capture(route,source,context,**kw):
        launches.append(route);return original(route,source,context,**kw)
    monkeypatch.setattr(proc,"execute_reader",capture)
    db=run_ingest(tmp_path,files)
    try:
        assert sorted(launches)==["json","text","yaml"]
        for ext in content:
            rows=db.execute("""SELECT v.file_version_id,er.run_id,er.diagnostics_json
                FROM file_versions v JOIN extraction_runs er ON er.file_version_id=v.file_version_id WHERE v.file_ext=?""",("."+ext,)).fetchall()
            assert len(rows)==2 and sum(bool(json.loads(r[2]).get("exact_content_reuse")) for r in rows)==1
            first,second=[db.execute("SELECT raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? ORDER BY ordinal",(r[0],r[1])).fetchall() for r in rows]
            assert first and list(map(tuple,first))==list(map(tuple,second))
    finally:db.close_all_connections()

def test_memory_and_partial_receipt_limits():
    from src.application.services.exact_content_reuse import ExactContentCache,key,MAX_MEMORY,MAX_ENTRY
    from src.engine.extractors.text_extractor import TextExtractor
    from src.engine.extractors.base import ExtractionResult
    cache=ExactContentCache();k=key("text",".txt",TextExtractor(),"a"*64)
    assert cache.snapshot(k,ExtractionResult(metadata={"partial":True}),{}) is None
    for i in range(4):cache.remember(str(i),b"x"*MAX_ENTRY)
    assert cache._size<=MAX_MEMORY and len(cache._entries)==2
    cache.clear();assert not cache._entries and cache._size==0
