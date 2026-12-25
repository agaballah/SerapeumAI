import csv,io,json,hashlib
from pathlib import Path
import pytest
from src.engine.extractors.structured_source import extract_literal,validate_chunks,RECORD_TYPE
from src.engine.extractors.csv_extractor import CsvExtractor
from src.engine.extractors.json_extractor import JsonExtractor
from src.engine.extractors.yaml_extractor import YamlExtractor
from src.engine.extractors.xml_extractor import XmlExtractor
from src.engine.extractors.text_extractor import TextExtractor

def read(tmp_path,name,data,reader):
    p=tmp_path/name;p.write_bytes(data)
    r=reader.extract(str(p),{"run_id":"proof","source_sha256":hashlib.sha256(data).hexdigest()})
    assert r.success,r.diagnostics
    validate_chunks(r.records,r.metadata["structured_literal_source"],hashlib.sha256(data).hexdigest())
    return r,[i for rec in r.records if rec["type"]=="native_reader_record" for i in rec["data"]["raw"]["items"]]

def test_csv_multiline_empty_and_utf16(tmp_path):
    text='A,B,C\r\n"x\r\ny",,001\r\n"quoted, value",\r\n\r\n'
    r,a=read(tmp_path,'source.csv',b'\xff\xfe'+text.encode('utf-16-le'),CsvExtractor())
    assert [i["cells"] for i in a]==[['A','B','C'],['x\r\ny','','001'],['quoted, value',''],[]]
    assert [(i["line_start"],i["line_end"]) for i in a]==[(1,1),(2,3),(4,4),(5,5)]
    assert r.metadata["encoding"]=="utf-16-le" and r.records[0]["data"]["text_content"]==text

def test_json_duplicate_keys_and_exact_number(tmp_path):
    r,a=read(tmp_path,'test.json',b'{"x":1.00000000000000000001,"x":null,"list":[true,"001",{}]}',JsonExtractor())
    assert r.metadata["partial"]
    assert a[1]=={"path":[{"member":0,"key":"x"}],"kind":"number","value":"1.00000000000000000001"}
    assert a[2]["path"]==[{"member":1,"key":"x"}] and a[2]["value"] is None
    assert [i["kind"] for i in a]==['object','number','null','array','boolean','string','object']

def test_yaml_anchor_cycle_multidoc_preserved_not_expanded(tmp_path):
    r,a=read(tmp_path,'test.yaml',b'---\nloop: &a [*a]\nx: 001\nx: null\n---\nmessage: |\n  hi\n  there\n',YamlExtractor())
    assert r.metadata["partial"]
    assert len([x for x in a if x["event"]=="DocumentStartEvent"])==2
    alias=next(x for x in a if x["event"]=="AliasEvent")
    assert alias["anchor"]=="a" and alias["char_span"][1]-alias["char_span"][0]==2
    assert any(x.get("value")=="hi\nthere\n" for x in a)
    assert any("Duplicate YAML" in h for h in r.metadata["coverage_holds"])

def test_xml_namespace_mixed_text_and_tail(tmp_path):
    r,a=read(tmp_path,'test.xml',b'<a xmlns="urn:a" xmlns:b="urn:b">one<b:x optional=""/>two<b:x n="0"/>three</a>',XmlExtractor())
    assert a[0]["text"]=="one" and a[0]["namespaces"]==[["","urn:a"],["b","urn:b"]]
    assert a[1]["path"]==[0] and a[1]["tag"]=="{urn:b}x" and a[1]["tail"]=="two"
    assert a[2]["path"]==[1] and a[2]["tail"]=="three" and a[2]["attributes"]==[("n","0")]

def test_text_byte_location_and_unresolved_charset(tmp_path):
    text="Arabic العربية\r\nline\r\n"
    raw=b'\xef\xbb\xbf'+text.encode()
    _,a=read(tmp_path,'text.log',raw,TextExtractor())
    assert b''.join(raw[x["byte_span"][0]:x["byte_span"][1]] for x in a)==raw[3:]
    r,_=read(tmp_path,'text.txt',b'\x80\xff',TextExtractor())
    assert r.metadata["partial"] and "charset" in r.metadata["coverage_holds"][0]

@pytest.mark.parametrize("name,raw,reader",[('mal.csv',b'"unclosed',CsvExtractor()),('mal.json',b'{"x":NaN}',JsonExtractor()),('mal.xml',b'<!DOCTYPE a [<!ENTITY x "bad">]><a>&x;</a>',XmlExtractor())])
def test_malformed_rejected(tmp_path,name,raw,reader):
    p=tmp_path/name;p.write_bytes(raw)
    r=reader.extract(str(p))
    assert not r.success and not r.records

def test_record_corruption_rejected(tmp_path):
    r,_=read(tmp_path,'source.txt',b'line\n',TextExtractor())
    r.records[1]["data"]["raw"]["items"][0]["text"]="changed"
    with pytest.raises(ValueError,match="digest mismatch"):validate_chunks(r.records,r.metadata["structured_literal_source"],hashlib.sha256(b'line\n').hexdigest())


def test_yaml_custom_tag_is_held_without_construction(tmp_path):
    r,a=read(tmp_path,"test.yml",b"sample: !!python/object:unknown.Class {name: example}\n",YamlExtractor())
    assert r.metadata["partial"]
    assert any("Custom YAML tag" in h for h in r.metadata["coverage_holds"])
    assert any(x.get("tag")=="tag:yaml.org,2002:python/object:unknown.Class" for x in a)


def test_existing_source_backfill_once(tmp_path):
    from uuid import uuid4
    from types import SimpleNamespace
    from src.application.jobs.ingest_file_job import IngestFileJob
    from src.application.jobs.extract_job import ExtractJob
    from src.tests.test_real_legacy_office import run_ingest
    p=tmp_path/"source.csv";p.write_bytes(b"a,b\n1,2\n")
    db=run_ingest(tmp_path,[p])
    try:
        run=db.execute("SELECT run_id,diagnostics_json FROM extraction_runs").fetchone()
        old=json.loads(run[1]);old.pop("structured_literal_source")
        db.execute("UPDATE extraction_runs SET diagnostics_json=? WHERE run_id=?",(json.dumps(old),run[0]))
        db.execute("DELETE FROM native_reader_records WHERE record_type=?",(RECORD_TYPE,));db.commit()
        jobs=[];ctx={"db":db,"manager":SimpleNamespace(submit=jobs.append)}
        IngestFileJob(uuid4().hex,"offline",str(p)).run(ctx)
        extracts=[j for j in jobs if isinstance(j,ExtractJob)]
        assert len(extracts)==1
        extracts[0].run(ctx)
        assert db.execute("SELECT COUNT(*) FROM native_reader_records WHERE record_type=?",(RECORD_TYPE,)).fetchone()[0]==1
        jobs.clear()
        IngestFileJob(uuid4().hex,"offline",str(p)).run(ctx)
        assert not any(isinstance(j,ExtractJob) for j in jobs)
        assert db.execute("SELECT COUNT(*) FROM extraction_runs").fetchone()[0]==2
    finally:db.close_all_connections()


def test_exact_trimmed_index_and_one_time_repair(tmp_path):
    from uuid import uuid4
    from types import SimpleNamespace
    from src.application.jobs.ingest_file_job import IngestFileJob
    from src.application.jobs.extract_job import ExtractJob
    from src.tests.test_real_legacy_office import run_ingest
    from tools.benchmark_new_structured_corpus import index_coverage
    raw="  \n"+"    "+("Value 123 mm\n    "*100)+"\n\t"+" العربية \u2003\n"+("A"*1900)+"\n "
    p=tmp_path/"source.txt";p.write_bytes(raw.encode("utf-8"))
    db=run_ingest(tmp_path,[p])
    try:
        def check():
            score=index_coverage(raw,list(db.execute("SELECT heading_title,text FROM doc_blocks")))
            assert score["recall_pct"]==score["block_precision_pct"]==100
        check()
        run=db.execute("SELECT run_id,diagnostics_json FROM extraction_runs").fetchone()
        info=json.loads(run[1]);assert info.pop("structured_index_version")==2
        db.execute("UPDATE extraction_runs SET diagnostics_json=? WHERE run_id=?",(json.dumps(info),run[0]))
        db.execute("UPDATE doc_blocks SET heading_title='stale source span'");db.commit()
        original=[tuple(r) for r in db.execute("SELECT raw_json,derivative_sha256 FROM native_reader_records ORDER BY ordinal")]
        jobs=[];ctx={"db":db,"manager":SimpleNamespace(submit=jobs.append)}
        IngestFileJob(uuid4().hex,"offline",str(p)).run(ctx)
        assert not any(isinstance(j,ExtractJob) for j in jobs)
        check()
        assert [tuple(r) for r in db.execute("SELECT raw_json,derivative_sha256 FROM native_reader_records ORDER BY ordinal")]==original
        assert db.execute("SELECT COUNT(*) FROM extraction_runs").fetchone()[0]==1
        assert json.loads(db.execute("SELECT diagnostics_json FROM extraction_runs").fetchone()[0])["structured_index_version"]==2
        jobs.clear()
        IngestFileJob(uuid4().hex,"offline",str(p)).run(ctx)
        assert not any(isinstance(j,ExtractJob) for j in jobs)
        check()
    finally:db.close_all_connections()
