"""Audit restored native layer records and independently published IFC names.

No derivative names are accepted in either native observation lane.
Layer candidate values remain review-only even when publisher pairs agree.
"""
import argparse
import collections
import hashlib
import json
import sqlite3
import struct
from pathlib import Path

import olefile
from scripts.native_readers.rvt_compound_source import capture_windows,layout_for
from tools.benchmark_rvt_independent import material_names,material_metric,sha


def audit(work,oracle_path):
    oracle=json.loads(oracle_path.read_text())
    op=json.loads((work/"operation-results.json").read_text())[0]
    assert op["archive_exact"] and op["independent_restore_exact"]
    root=next(p for p in work.glob("project_*") if not p.name.endswith("__original"))
    original=next(root.glob("*.rvt"));assert sha(original)==oracle["source_sha256"]==op["expected_sha256"]
    db=next(root.rglob("*.sqlite3"))
    with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as c:
        assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert not c.execute("pragma foreign_key_check").fetchall()
        rec=[(k,json.loads(x)) for k,x in c.execute("select record_type,raw_json from native_reader_records order by ordinal")]
        old=work/(root.name+"__original")/db.relative_to(root)
        with sqlite3.connect(old.resolve().as_uri()+"?mode=ro",uri=True) as d:
            q="select record_type,raw_json from native_reader_records where record_type like 'rvt_native_compound_layer_%' order by ordinal"
            assert c.execute(q).fetchall()==d.execute(q).fetchall()
    types={r["type_id"]:r for k,r in rec if k=="rvt_native_compound_layer_type"}
    links=[r for k,r in rec if k=="rvt_native_compound_layer_link"]
    summary=[r for k,r in rec if k=="rvt_native_compound_layer_summary"]
    if not summary:
        return {"status":"NO_COMPOUND_INVENTORY","operation":op,"source_sha256":sha(original)}
    summary,=summary
    assert len(types)==summary["recovered_types"] and len(links)==summary.get("recovered_host_links",summary["recovered_wall_links"])
    by_stream=collections.defaultdict(list)
    for t in types.values():by_stream[t["stream"]].append(t)
    cats={r["category_id"]:r for k,r in rec if k=="rvt_native_compound_layer_category"}
    cat_by_stream=collections.defaultdict(list)
    for cat in cats.values():
        for row in cat["source_copies"]:cat_by_stream[row["stream"]].append(row)
    checked=checked_categories=0
    with olefile.OleFileIO(str(original)) as f:
        for stream in set(by_stream)|set(cat_by_stream):
            rows=by_stream[stream];category_rows=cat_by_stream[stream]
            raw=f.openstream(stream).read()
            windows,receipt=capture_windows(raw,[t["source_type_header_offset"] for t in rows]+[r["inflated_offset"] for r in category_rows])
            for row in category_rows:
                span=windows[row["inflated_offset"]][:36]
                assert span.hex()==row["bytes_hex"] and hashlib.sha256(span).hexdigest()==row["source_span_sha256"]
                assert struct.unpack_from("<q",span)[0]==row["category_id"]
                assert struct.unpack_from("<Q",span,28)[0]==row["material_id_raw"]
                assert receipt["stored_stream_sha256"]==row["stored_stream_sha256"]
                checked_categories+=1
            for t in rows:
                offset=t["source_type_header_offset"];w=windows[offset]
                version=t.get("revit_year",2024)
                header,tag,stride,wide=layout_for(version)
                assert w[:10]==header and struct.unpack_from("<Q" if wide else "<I",w,10)[0]==t["type_id"]
                assert receipt["stored_stream_sha256"]==t["stored_stream_sha256"]
                start=t["source_count_offset"]-offset
                span=w[start:start+t["source_span_bytes"]]
                assert hashlib.sha256(span).hexdigest()==t["source_span_sha256"]
                assert struct.unpack_from("<I",span)[0]==len(t["rows"])
                for j,row in enumerate(t["rows"]):
                    b=span[4+stride*j:4+stride*(j+1)]
                    assert b.hex()==row["bytes_hex"]
                    if wide:
                        width,mat,deck,fn=struct.unpack_from("<dQQI",b)
                        if stride==41:assert struct.unpack_from("<I",b,28)[0]==row["secondary_function_raw"]
                    else:
                        width=struct.unpack_from("<d",b)[0]
                        fn=struct.unpack_from("<I",b,8)[0]
                        mat,deck=struct.unpack_from("<II",b,16)
                        mat=2**64-1 if mat==2**32-1 else mat
                        deck=2**64-1 if deck==2**32-1 else deck
                    assert width==row["width_feet"] and fn==row["function_code"]
                    assert (None if mat==2**64-1 else mat)==row["material_element_id"]
                    assert (None if deck==2**64-1 else deck)==row["deck_profile_element_id"]
                    checked+=1
    records=[r for _,r in rec if "id" in r and "class_name" in r]
    native=material_names(records)
    ids=set(oracle["elements"]); baseline=material_metric(ids,oracle["elements"],native)
    lanes=collections.defaultdict(set);by_category_count=resolved_category_count=0
    for link in links:
        t=types[link["type_id"]];assert link["source_span_sha256"]==t["source_span_sha256"]
        for row in t["rows"]:
            if row["material_element_id"] is None:
                cat=link.get("category_material")
                if cat:
                    assert cats[link["category_id"]]["resolved_material"]==cat
                    assert cats[link["category_id"]]["status"]=="NATIVE_CATEGORY_MATERIAL_ID"
                    resolved_category_count+=1
                    if row["width_feet"]>0:lanes[str(link["element_id"])].add(cat["material_name_reader_observation"])
                else:by_category_count+=1
            # Publisher layer comparison excludes widthless membranes and unknown category assignment.
            if row["material_name_reader_observation"] is not None and row["width_feet"]>0:
                lanes[str(link["element_id"])].add(row["material_name_reader_observation"])
    comparable=ids&lanes.keys()
    layer_metric=material_metric(comparable,oracle["elements"],lanes)
    for id_,vals in lanes.items():native[id_].update(vals)
    combined=material_metric(ids,oracle["elements"],native)
    return {"status":"REVIEW_ONLY","operation":op,"source_sha256":sha(original),"oracle_sha256":sha(oracle_path),
            "summary":summary,"byte_verified_source_layers":checked,"linked_by_category_unresolved":by_category_count,"linked_by_category_resolved":resolved_category_count,"byte_verified_category_source_frames":checked_categories,
            "restored_native_records_identical":True,"link_evidence_counts":dict(collections.Counter(r["link_evidence"] for r in links)),
            "independent_named_layer_pairs":layer_metric,"native_baseline":baseline,"native_explicit_plus_compound":combined,
            "layers_named_comparable_element_count":len(comparable),"no_quantity_authority":True}

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("work",type=Path);p.add_argument("oracle",type=Path);p.add_argument("output",type=Path)
    a=p.parse_args();r=audit(a.work,a.oracle);a.output.write_text(json.dumps(r,indent=2,ensure_ascii=False)+"\n")
    print({k:v for k,v in r.items() if k not in ("operation","summary","native_baseline","native_explicit_plus_compound")})
    print("native combined",r.get("native_explicit_plus_compound"))
