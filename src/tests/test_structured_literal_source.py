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
    assert {k:a[1][k] for k in ("path","kind","value")}=={"path":[{"member":0,"key":"x"}],"kind":"number","value":"1.00000000000000000001"}
    assert a[1]["key_char_span"]==[1,4] and a[1]["char_span"]==[5,27] and a[1]["byte_span"]==[5,27]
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
    p=tmp_path/'text.txt';p.write_bytes(b'\x80\xff');r=TextExtractor().extract(str(p))
    assert not r.success and not r.records and 'charset' in r.diagnostics[0]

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


def test_csv_semicolon_decimal_comma_and_quoted_multiline(tmp_path):
    text='Key;Value;Description\r\nA;12,50;"first, line\r\nsecond; line"\r\nB;;"blank value"\r\n'
    r,a=read(tmp_path,'technical.csv',text.encode('utf-8'),CsvExtractor())
    assert r.metadata["delimiter"]==";"
    assert r.metadata["delimiter_disposition"]=="UNIQUE_CONSISTENT_MULTICOLUMN"
    assert a==[{"row":1,"line_start":1,"line_end":1,"cells":["Key","Value","Description"]},
               {"row":2,"line_start":2,"line_end":3,"cells":["A","12,50","first, line\r\nsecond; line"]},
               {"row":3,"line_start":4,"line_end":4,"cells":["B","","blank value"]}]


def test_ambiguous_delimited_source_cells_held_but_original_text_kept(tmp_path):
    text='A,B;C\n1,2;3\n'
    r,a=read(tmp_path,'ambiguous.csv',text.encode(),CsvExtractor())
    assert r.metadata["partial"] and r.metadata["delimiter"] is None and not a
    assert r.metadata["delimiter_disposition"]=="HOLD_AMBIGUOUS_OR_RAGGED_NONSTANDARD"
    assert r.records[0]["data"]["text_content"]==text and r.metadata["structured_literal_source"]["items"]==0


def test_explicit_separator_directive_retains_source_and_line_numbers(tmp_path):
    text='sep=;\r\nID;Amount;Note\r\nA;12,50;"line 1\r\nline 2"\r\nB;\r\n'
    r,a=read(tmp_path,'explicit.csv',b'\xff\xfe'+text.encode('utf-16-le'),CsvExtractor())
    assert r.metadata["delimiter_disposition"]=="EXPLICIT_SOURCE_SEPARATOR" and r.metadata["separator_directive"]=='sep=;\r\n'
    assert [(q["row"],q["line_start"],q["line_end"]) for q in a]==[(1,2,2),(2,3,4),(3,5,5)]
    assert a[-1]["cells"]==["B",""] and r.records[0]["data"]["text_content"]==text


def test_tab_route_remains_explicit_and_comma_quote_must_not_create_false_dialect(tmp_path):
    text='id\ttext\nA\t"a;b,c"\n'
    r,a=read(tmp_path,'source.tsv',text.encode(),CsvExtractor())
    assert r.metadata["delimiter"]=="\t" and a[-1]["cells"]==["A","a;b,c"]
    r,a=read(tmp_path,'source.csv',b'ID,Note\nA,"x;y"\nB,"q;v"\n',CsvExtractor())
    assert r.metadata["delimiter"]=="," and a[-1]["cells"]==["B","q;v"]


def test_protected_mounted_delimited_variants_and_ambiguous_hold(tmp_path):
    """Actual job route, independently authored deterministic source controls."""
    from src.tests.test_real_legacy_office import run_ingest
    from src.application.services.structured_register_review import _load
    files={
        'locale.csv':('sep=;\r\nID;Amount;Note\r\nA;12,50;"line 1\r\nline 2"\r\nB;\r\n', 'utf-16'),
        'unicode.tsv':('ID\tDescription\tAmount\r\nA\t"ملحوظة\r\nثانية"\t0\r\nB\t\t001\r\n','utf-16'),
        'uncertain.csv':('A,B;C\n1,2;3\n','utf-8')
    }
    for name,(text,encoding) in files.items():(tmp_path/name).write_bytes(text.encode(encoding))
    db=run_ingest(tmp_path,[tmp_path/n for n in files])
    try:
        for name,(text,encoding) in files.items():
            p=tmp_path/name;sha=hashlib.sha256(p.read_bytes()).hexdigest()
            vid,rel=db.execute("SELECT file_version_id,archive_relpath FROM file_versions WHERE sha256=?",(sha,)).fetchone()
            assert (Path(db.root_dir)/rel).read_bytes()==p.read_bytes()
            run=db.execute("SELECT run_id,status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
            assert db.execute("SELECT text_content FROM pdf_pages WHERE file_version_id=?",(vid,)).fetchone()[0]==text
            data=json.loads(run[2]);items=[]
            for raw, in db.execute("SELECT raw_json FROM native_reader_records WHERE run_id=? AND record_type=? ORDER BY ordinal",(run[0],RECORD_TYPE)):
                items.extend(json.loads(raw)["items"])
            if name=='locale.csv':
                assert run[1]=='SUCCESS' and data['delimiter']==';'
                assert items==[{'row':1,'line_start':2,'line_end':2,'cells':['ID','Amount','Note']},
                               {'row':2,'line_start':3,'line_end':4,'cells':['A','12,50','line 1\r\nline 2']},
                               {'row':3,'line_start':5,'line_end':5,'cells':['B','']}]
                _,headers,rows=_load(db,"offline",name)
                assert headers==items[0]["cells"] and rows==items[1:]
            elif name=='unicode.tsv':
                assert run[1]=='SUCCESS' and data['delimiter']=='\t'
                assert items==[{'row':1,'line_start':1,'line_end':1,'cells':['ID','Description','Amount']},
                               {'row':2,'line_start':2,'line_end':3,'cells':['A','ملحوظة\r\nثانية','0']},
                               {'row':3,'line_start':4,'line_end':4,'cells':['B','','001']}]
                _,headers,rows=_load(db,"offline",name)
                assert headers==items[0]["cells"] and rows==items[1:]
            else:
                assert run[1]=='PARTIAL' and not items and data['delimiter'] is None
                with pytest.raises(ValueError,match="Complete successful literal extraction required"):
                    _load(db,"offline",name)
    finally:db.close_all_connections()


def test_actual_malformed_csv_archived_and_held_after_isolated_reader(tmp_path):
    from tools.run_successor_operation import one
    corpus=tmp_path/'corpus';corpus.mkdir()
    work=tmp_path/'work';work.mkdir()
    data=b'ID,Value\r\nA,"unterminated'
    (corpus/'bad.csv').write_bytes(data)
    op=one({'file':'bad.csv','sha256':hashlib.sha256(data).hexdigest(),'bytes':len(data)},corpus,work,'pdfium')
    # Raw source may be safely retained as PARTIAL, but no unclosed-quote
    # row may be asserted as a complete table. Check restored database.
    assert op["extraction_status"] in ("FAILED","PARTIAL") and op["archive_exact"] and op["independent_restore_exact"]
    import sqlite3
    project=next(z for z in work.glob("project_*") if not z.name.endswith("__original"))
    with sqlite3.connect(next(project.rglob("*.sqlite3"))) as c:
        assert c.execute("SELECT COUNT(*) FROM native_reader_records WHERE record_type=?",(RECORD_TYPE,)).fetchone()[0]==0
        assert c.execute("SELECT COUNT(*) FROM extraction_runs WHERE status='SUCCESS'").fetchone()[0]==0
        if op["extraction_status"]=="PARTIAL":
            assert c.execute("SELECT text_content FROM pdf_pages").fetchone()[0]==data.decode()
            assert "separator is ambiguous" in str(op["holds"])


@pytest.mark.parametrize("declared,encoding,bom,body",[
    ("UTF-16LE","utf-16-le",b"","Größe €"),
    ("UTF-16BE","utf-16-be",b"","Größe €"),
    ("UTF-32LE","utf-32-le",b"\xff\xfe\x00\x00","Größe €"),
    ("UTF-32BE","utf-32-be",b"\x00\x00\xfe\xff","Größe €"),
    ("ISO-8859-15","iso8859-15",b"","Größe €"),
    ("windows-1252","cp1252",b"","Größe €"),
    ("GB18030","gb18030",b"","工程"),
])
def test_xml_explicit_encoding_preserves_actual_literal_fields(tmp_path,declared,encoding,bom,body):
    text=f'<?xml version="1.0" encoding="{declared}"?><a xmlns="urn:a" xmlns:b="urn:b">{body}<b:unit id="01"/>tail</a>'
    r,a=read(tmp_path,"test.xml",bom+text.encode(encoding),XmlExtractor())
    assert r.metadata["encoding"]==encoding and r.metadata["bom_bytes"]==len(bom)
    assert r.records[0]["data"]["text_content"]==text
    assert a[0]["namespaces"]==[["","urn:a"],["b","urn:b"]] and a[0]["text"]==body
    assert a[1]["path"]==[0] and a[1]["tag"]=="{urn:b}unit" and a[1]["tail"]=="tail" and a[1]["attributes"]==[("id","01")]


@pytest.mark.parametrize("raw",[
    b"\xef\xbb\xbf"+b'<?xml version="1.0" encoding="ISO-8859-1"?><a/>',
    '<?xml version="1.0" encoding="UTF-16BE"?><a/>'.encode("utf-16-le"),
    b"\xff\xfe\x00\x00"+'<?xml version="1.0" encoding="UTF-32LE"?><!DOCTYPE a [<!ENTITY x "bad">]><a>&x;</a>'.encode("utf-32-le"),
    '<?xml version="1.0" encoding="UTF-16LE"?><!DOCTYPE a SYSTEM "file:///never-read"><a/>'.encode("utf-16-le"),
])
def test_xml_conflicting_encoding_and_wide_dtd_rejected(tmp_path,raw):
    p=tmp_path/"restricted.xml";p.write_bytes(raw)
    r=XmlExtractor().extract(str(p))
    assert not r.success and not r.records
    assert r.metadata["structured_literal_source"]["status"]=="HOLD"
