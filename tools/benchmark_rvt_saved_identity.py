"""Verify restored RVT saved IDs against original native slots and publisher IFC IDs."""
import argparse
import hashlib
import json
import sqlite3
import struct
import zlib
from pathlib import Path

import ifcopenshell.guid
import olefile


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def audit(work, oracle_path):
    oracle=json.loads(oracle_path.read_text())
    op=json.loads((work/"operation-results.json").read_text())[0]
    assert op["archive_exact"] and op["independent_restore_exact"]
    project=next(p for p in work.glob("project_*") if not p.name.endswith("__original"))
    source=next(project.glob("*.rvt"))
    assert sha(source)==oracle["source_sha256"]==op["expected_sha256"]
    db=next(project.rglob("*.sqlite3"))
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as c:
        assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not c.execute("pragma foreign_key_check").fetchall()
        records={}
        for kind,raw in c.execute("select record_type,raw_json from native_reader_records order by ordinal"):
            if kind.startswith("rvt_native_"):
                records.setdefault(kind,[]).append(json.loads(raw))
        saved=[]
        for chunk in records["rvt_native_saved_element_chunk"]:
            assert chunk["first_ordinal"]==len(saved)
            saved.extend(chunk["rows"])
        table=[]
        for chunk in records["rvt_native_element_table_chunk"]:
            assert chunk["first_ordinal"]==len(table)
            table.extend(chunk["rows"])
        summary,=records["rvt_native_saved_element_summary"]
        tsummary,=records["rvt_native_element_table_summary"]
        original=work/(project.name+"__original")/db.relative_to(project)
        with sqlite3.connect(original.resolve().as_uri()+"?mode=ro",uri=True) as old:
            query="select record_type,raw_json from native_reader_records where record_type like 'rvt_native_%' order by ordinal"
            assert c.execute(query).fetchall()==old.execute(query).fetchall()
    # Independent compressed stream reading, requiring gzip CRC/length, for this 2024 source.
    with olefile.OleFileIO(str(source)) as f:
        raw=f.openstream("Global/ElemTable").read()
    assert hashlib.sha256(raw).hexdigest()==tsummary["stream_sha256"]
    payload=b"".join(raw[offset:offset+64896] for offset in range(0,len(raw),65249))
    d=zlib.decompressobj(31)
    inflated=d.decompress(payload[8:],4*1024*1024+1)
    assert d.eof and len(inflated)<=4*1024*1024
    assert len(inflated)==tsummary["header"]["decompressed_bytes"]
    assert 0<=len(inflated)-6-40*len(table)<40
    native_rows=[]
    for i,t in enumerate(table):
        offset=6+i*40
        a=struct.unpack_from("<i",inflated,offset)[0]
        secondary=struct.unpack_from("<i",inflated,offset+20)[0]
        owner=struct.unpack_from("<i",inflated,offset+28)[0]
        assert (offset,a,secondary,None if owner in (0,-1) else owner)==(t["offset"],t["id_primary"],t["id_secondary"],t["owner_id"])
        native_rows.append(a)
    lookup={str(r["id"]):r for r in saved}
    assert len(lookup)==len(saved)==len(set(native_rows))==summary["row_count"]
    assert {int(k) for k in lookup}==set(native_rows)
    matched=0
    mismatches=[]
    for key,expected in oracle["elements"].items():
        row=lookup.get(key)
        if not row:
            mismatches.append(key)
            continue
        episode,suffix=row["unique_id"].rsplit("-",1)
        h=episode.replace("-","")
        assert int(suffix,16)==row["id"]
        guid=ifcopenshell.guid.compress(h[:24]+f"{int(h[24:],16)^int(suffix,16):08x}")
        if guid==expected["global_id"]:
            matched+=1
        else:
            mismatches.append(key)
    return {"source_sha256":sha(source),"oracle_sha256":sha(oracle_path),"saved_rows":len(saved),
            "direct_source_table_matches":len(table),"source_inflated_bytes":len(inflated),
            "source_inflated_sha256":hashlib.sha256(inflated).hexdigest(),
            "source_gzip_integrity":True,"restored_native_rows_identical":True,
            "saved_inventory":summary,"table_inventory":tsummary,
            "publisher_ifc_guid_matches":matched,"publisher_ifc_guid_expected":len(oracle["elements"]),
            "publisher_ifc_guid_mismatches":mismatches,"can_govern_quantity":False}

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("work",type=Path);p.add_argument("oracle",type=Path);p.add_argument("output",type=Path)
    a=p.parse_args(); result=audit(a.work,a.oracle);a.output.write_text(json.dumps(result,indent=2)+"\n")
    print({k:v for k,v in result.items() if not isinstance(v,dict)})
