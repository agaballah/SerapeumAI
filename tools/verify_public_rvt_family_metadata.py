"""Compare actual mounted/restored family metadata to independent original OLE streams.

Independent olefile + zlib + direct little-endian fields/ElementTree;
2020 and exact pinned 2024 source table layouts independently checked.
No physical element counts, geometry or certified material quantities inferred.
"""
import argparse,hashlib,json,sqlite3,struct,zlib
from pathlib import Path
import xml.etree.ElementTree as ET
import olefile
from tools.run_successor_operation import one

PINS={"Column_Sqaure.rfa":"0660610efb4b6c8dd8717be4c4c1b6f74f044643c7d427590e6c122a02720bf9",
      "I_Single-Flush.rfa":"66ae731f85416ba0544038d9e442aaf399ff99ae8e1f4388be980b6636549d1f",
      "2024_Core_Interior.rvt":"c805df445d613b408e37337765572021265e3f5dfdc7d1fa53b22ba1600b8014"}
A="{http://www.w3.org/2005/Atom}";P="{urn:schemas-autodesk-com:partatom}"
def sha(b):return hashlib.sha256(b).hexdigest()
def main():
    cli=argparse.ArgumentParser();cli.add_argument("--corpus",type=Path,required=True);cli.add_argument("--work",type=Path,required=True);cli.add_argument("--output",type=Path,required=True);cli.add_argument("--existing-operation",action="store_true",help="Reverify exact existing mounted/restored records, never claim a new mount");args=cli.parse_args()
    args.work.mkdir(parents=True,exist_ok=True)
    results=[];operations=[]
    existing=json.loads((args.work/"operation-results.json").read_text(encoding="utf-8")) if args.existing_operation else None
    if existing is not None:assert len(existing)==len(PINS) and {x["expected_sha256"] for x in existing}==set(PINS.values())
    for name,digest in PINS.items():
        source=args.corpus/name;assert sha(source.read_bytes())==digest
        result=next(x for x in existing if x["expected_sha256"]==digest) if existing is not None else one({"file":name,"sha256":digest,"bytes":source.stat().st_size},args.corpus,args.work)
        operations.append(result)
        if existing is None:(args.work/"operation-results.json").write_text(json.dumps(operations,indent=2)+"\n",encoding="utf-8")
        assert result.get("independent_restore_exact") and result.get("archive_exact") and result.get("required_data_presence"),result
        ext=source.suffix.lower()[1:]
        project=next(q for q in args.work.glob("project_"+digest[:12]+"_"+ext+"_*") if not q.name.endswith("__original"))
        db=next(project.rglob("*.sqlite3"))
        with sqlite3.connect(db) as c:
            summary=json.loads(c.execute("SELECT raw_json FROM native_reader_records WHERE record_type='rvt_native_element_table_summary'").fetchone()[0])
            chunks=[json.loads(x[0]) for x in c.execute("SELECT raw_json FROM native_reader_records WHERE record_type='rvt_native_element_table_chunk' ORDER BY ordinal")]
            ids=[json.loads(x[0]) for x in c.execute("SELECT raw_json FROM native_reader_records WHERE record_type='rvt_native_declared_ids_chunk' ORDER BY ordinal")]
            cat=c.execute("SELECT raw_json FROM native_reader_records WHERE record_type='rvt_native_family_catalogue'").fetchone()
            pid=c.execute("SELECT project_id FROM projects").fetchone()[0]
            vid=c.execute("SELECT file_version_id FROM file_versions").fetchone()[0]
            assert c.execute("SELECT COUNT(*) FROM facts").fetchone()[0]==0
        from src.infra.persistence.database_manager import DatabaseManager
        from src.application.services.file_inspector_presentation import build_native_reader_payload
        handle=DatabaseManager(str(db.parent),db_name=db.name,project_id=pid)
        try:
            view=build_native_reader_payload(handle,vid)
            assert "Native internal element table" in view["consolidated_review"]
            assert str(summary["row_count"]) in view["consolidated_review"]
            if ext=="rfa":
                assert "Native family catalogue" in view["consolidated_review"]
                assert "rvt_native_family_catalogue" in view["raw_deterministic_extraction"]
        finally:handle.close_all_connections()
        rows=[r for chunk in chunks for r in chunk["rows"]];declared=[i for chunk in ids for i in chunk["declared_ids"]]
        assert len(rows)==summary["row_count"] and len(declared)==summary["declared_id_count"]
        with olefile.OleFileIO(str(source)) as original:
            stream=original.openstream(["Global","ElemTable"]).read()
            assert sha(stream)==summary["stream_sha256"]
            report={"file":name,"source_sha256":digest,"original_preserved":True,"independent_restore_exact":True,
                    "table_rows_retained":len(rows),"declared_ids_retained":len(declared),
                    "table_source_status":summary["source_field_status"],"physical_element_count_verified":False,"inspector_native_metadata_visible":True}
            if ext=="rfa":
                raw=original.openstream("PartAtom").read();stored=json.loads(cat[0]);assert raw==stored["raw_xml"].encode("utf-8") and sha(raw)==stored["stream_sha256"]
                xml=ET.fromstring(raw)
                expected=[]
                for part in xml.findall(".//"+P+"family/"+P+"part"):
                    expected.append([part.findtext(A+"title"),[(x.tag,dict(x.attrib),x.text) for x in part if x.tag!=A+"title"]])
                actual=[[part["title"],[(x["tag"],x["attributes"],x["literal"]) for x in part["parameters"]]] for part in stored["variants"]]
                assert expected==actual
                # Independent 2020 raw GZIP first member (CRC checked); no
                # decoding assumptions beyond the pinned 28-byte table slots.
                gz=zlib.decompressobj(31);data=gz.decompress(stream[8:]);assert gz.eof
                assert struct.unpack_from("<H",data,2)[0]==len(rows)
                assert declared==[r["id_primary"] for r in rows]
                for i,r in enumerate(rows):
                    assert r["offset"]==6+i*28
                    fields=struct.unpack_from("<7i",data,r["offset"])
                    assert (fields[0],fields[1],None if fields[6] in (-1,0) else fields[6])==(r["id_primary"],r["id_secondary"],r["owner_id"])
                assert summary["source_field_status"]=="SOURCE_2020_FIELDS_MATCH"
                report.update(family_title=stored["family_title"],variants=len(expected),exact_variant_parameter_rows=sum(len(x[1]) for x in expected),
                              direct_table_fields_matched=len(rows),uninterpreted_trailing_bytes=len(gz.unused_data),family_stream_sha256=sha(raw))
            else:
                # Exact pinned 2024 original: two native frames separated by
                # 353 bytes of framing overhead, one CRC-checked gzip payload.
                # Independent field offsets, not decoder output as its oracle.
                assert len(stream)==125892 and stream[8:10]==b"\x1f\x8b"
                gz=zlib.decompressobj(31)
                data=gz.decompress(stream[8:64896]+stream[65249:])
                assert gz.eof and len(data)==1057030 and len(gz.unused_data)==328
                assert len(rows)==len(declared)==26425 and declared==[r["id_primary"] for r in rows]
                assert 0<=len(data)-6-40*len(rows)<40
                for i,r in enumerate(rows):
                    offset=6+i*40
                    assert r["offset"]==offset
                    primary,secondary,owner=(int.from_bytes(data[offset+j:offset+j+4],"little",signed=True) for j in (0,20,28))
                    assert (primary,secondary,None if owner in (-1,0) else owner)==(r["id_primary"],r["id_secondary"],r["owner_id"])
                assert summary["source_field_status"]=="SOURCE_2024_FIELDS_MATCH"
                assert summary["source_field_matches"]==len(rows)
                report.update(direct_table_fields_matched=len(rows),uninterpreted_trailing_bytes=len(gz.unused_data))
            results.append(report)
    if existing is None:(args.work/"operation-results.json").write_text(json.dumps(operations,indent=2)+"\n",encoding="utf-8")
    args.output.write_text(json.dumps({"scope":"Native family catalogue and internal element-table inventory only; no geometry/physical count claim","results":results},indent=2)+"\n",encoding="utf-8")
if __name__=="__main__":main()
