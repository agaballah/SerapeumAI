"""Compare restored DGN source tag observations with a frozen external parser oracle.

The external parser is used only to prepare test references, not shipped with
the application. Source byte offsets and native identities are checked separately.
"""
import argparse, collections, hashlib, json, sqlite3, struct
from pathlib import Path


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def case(root,work,op):
    name=Path(op["file"]).stem
    oracle=root/(name+"-tag-oracle.json");expected=json.loads(oracle.read_text())
    assert expected["source_sha256"]==op["expected_sha256"]==sha(root/op["file"])
    assert op["archive_exact"] and op["independent_restore_exact"]
    project=next(p for p in work.glob("project_*_"+name) if not p.name.endswith("__original"))
    dbpath=next(project.rglob("*.sqlite3"))
    conn=sqlite3.connect(dbpath.resolve().as_uri()+"?mode=ro",uri=True)
    assert conn.execute("pragma integrity_check").fetchone()[0]=="ok"
    assert not conn.execute("pragma foreign_key_check").fetchall()
    vid,rel=conn.execute("select file_version_id,archive_relpath from file_versions where sha256=?",(op["expected_sha256"],)).fetchone()
    assert sha(project/".serapeum"/rel)==op["expected_sha256"]
    meta=json.loads(conn.execute("select diagnostics_json from extraction_runs where file_version_id=?",(vid,)).fetchone()[0])
    native=meta["native_ezdgn"];names={i:m["name"] for i,m in enumerate(native["models"])}
    actual=[];held=collections.Counter();set_records=[];spans=0;target_records=collections.Counter()
    for record_id,kind,raw_json,digest in conn.execute("select native_or_derivative_id,record_type,raw_json,derivative_sha256 from native_reader_records where file_version_id=?",(vid,)):
        assert digest==op["expected_sha256"]
        raw=json.loads(raw_json)
        if "common" in raw and raw.get("raw",{}).get("element_type")!=37:
            target_records[(raw["model_index"],raw["common"]["element_id"])]+=1
        if "tag_set_source_observation" in raw:
            tag=raw["tag_set_source_observation"]
            if tag["status"]=="SOURCE_TAG_SET_REVIEW_ONLY":
                payload=bytes.fromhex(raw["raw"]["raw_bytes"]["data"])
                a,b=tag["name_source_span"];assert payload[a:b].decode("ascii")==tag["name"];spans+=1
                for definition in tag["definitions"]:
                    a,b=definition["default_span"];v=payload[a:b]
                    val=v[:-1].decode("ascii") if definition["type"]==1 else struct.unpack("<i" if definition["type"]==3 else "<d",v)[0]
                    assert val==definition["default"];spans+=1
                set_records.append(tag)
            else:held["SET:"+tag["reason"]]+=1
        if "tag_source_observation" in raw:
            t=raw["tag_source_observation"]
            if t["status"] not in ("SOURCE_TAG_VALUE_REVIEW_ONLY","SOURCE_TAG_VALUE_TARGET_SENTINEL_REVIEW_ONLY"):
                held["VALUE:"+t.get("reason","unknown")]+=1;continue
            assert not t["can_govern_quantity"]
            payload=bytes.fromhex(raw["raw"]["raw_bytes"]["data"])
            a,b=t["value_source_span"];v=payload[a:b];assert v.hex()==t["value_hex"]
            val=v[:-1].decode("ascii") if t["value_type"]==1 else struct.unpack("<i" if t["value_type"]==3 else "<d",v)[0]
            assert val==t["value"];spans+=1
            for key,idkey in (("set_id_source_span","set_element_id"),("target_id_source_span","target_root_raw" if "target_root_raw" in t else "target_element_id")):
                a,b=t[key];assert struct.unpack("<Q",payload[a:b])[0]==t[idkey];spans+=1
            actual.append({"model":names[raw["model_index"]],"target":t["target_element_id"] if t["target_element_id"] is not None else t["source_tag_element_id"],"sentinel":t["target_element_id"] is None,"set":t["set_name"],"tag":t["tag_name"],"value":t["value"],"model_index":raw["model_index"],"set_id":t["set_element_id"],"definition_record_id":t["definition_record_id"],"record_id":record_id})
    set_ids={x["record_id"]:x["set_element_id"] for x in set_records}
    assert all((r["sentinel"] or target_records[(r["model_index"],r["target"])]==1) and set_ids[r["definition_record_id"]]==r["set_id"] for r in actual)
    def key(r):
        return (r["model"],r["target"],r["set"],r["tag"],json.dumps(r["value"],ensure_ascii=False,sort_keys=True))
    a=collections.Counter(key(r) for r in expected["expected"]);b=collections.Counter(key(r) for r in actual)
    matches=sum((a&b).values())
    out={"file":op["file"],"source_sha256":op["expected_sha256"],"oracle_sha256":sha(oracle),"scope":"Exact target/model/set/tag/typed value; external Cadkit parser and exact stored source-byte checks. No universal DGN or quantity certification.","expected":sum(a.values()),"emitted":sum(b.values()),"matched":matches,"recall_pct":100*matches/sum(a.values()) if a else None,"precision_pct":100*matches/sum(b.values()) if b else None,"missing":[[list(k),n] for k,n in (a-b).items()],"extras":[[list(k),n] for k,n in (b-a).items()],"held":dict(held),"source_spans_verified":spans,"target_sentinel_values":sum(r["sentinel"] for r in actual),"reference_tag_sets":expected["reference_tag_sets"],"native_tag_sets":set_records,"native_record_count":op["raw_record_count"],"record_storage_mode":meta.get("native_record_storage_mode"),"raw_record_bytes":native.get("decoded_record_bytes"),"original_restore":op["independent_restore_exact"],"operation":op}
    conn.close()
    return out


def main():
    p=argparse.ArgumentParser()
    for arg in ("root","work","output"):p.add_argument("--"+arg,type=Path,required=True)
    args=p.parse_args()
    result=[case(args.root,args.work,op) for op in json.loads((args.work/"operation-results.json").read_text())]
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    for r in result:print(r["file"],r["matched"],r["expected"],r["precision_pct"],r["held"])


if __name__=="__main__":main()
