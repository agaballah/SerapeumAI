"""Verify restored MPP14 secondary/variable observations against original streams."""
import argparse,collections,hashlib,json,sqlite3,struct
from pathlib import Path
from xml.etree import ElementTree as ET
import olefile
from tools.benchmark_mpp_native_fixed import metric,sha,NS
from tools.benchmark_mpp_native_schedule_fields import xml_duration
from src.engine.extractors.mpp_native_manual import validate_manual_receipt

def h(b):return hashlib.sha256(b).hexdigest()
def u(b):return int.from_bytes(b,"little")
XML={"displayed_start":"ManualStart","displayed_finish":"ManualFinish","manual_duration":"ManualDuration",
     "manual_duration_units_code":"ManualDurationFormat","start_text":"StartText","finish_text":"FinishText","duration_text":"DurationText",
     "manual":"Manual","active":"Active"}

def run(work,corpus):
    results=[]
    for op in json.loads((work/"operation-results.json").read_text()):
        path=corpus/op["file"];name=path.stem;assert sha(path)==op["expected_sha256"] and op["archive_exact"] and op["independent_restore_exact"]
        root=next(x for x in work.glob("project_"+op["expected_sha256"][:12]+"_mpp_*") if not x.name.endswith("__original"))
        db=next(root.rglob("*.sqlite3"))
        with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as c:
            assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
            info=json.loads(c.execute("select diagnostics_json from extraction_runs").fetchone()[0])
            if info["mpp_native_manual_status"]!="REVIEW_ONLY":
                results.append({"file":path.name,"operation":op,"status":"HOLD","holds":info.get("coverage_holds")});continue
            q="select raw_json from mspdi_records where record_kind='mpp_native_manual_field' order by ordinal"
            rr=c.execute(q).fetchall()
            prim=[json.loads(x) for x, in c.execute("select raw_json from mspdi_records where record_kind='mpp_native_fixed_field' order by ordinal")]
            old=work/(root.name+"__original")/db.relative_to(root)
            with sqlite3.connect(old.resolve().as_uri()+"?mode=ro",uri=True) as d:assert rr==d.execute(q).fetchall()
        rows=[json.loads(x) for x, in rr];summary=info["mpp_native_manual_summary"];root_=info["mpp_native_fixed_summary"]["project_storage"]
        assert len(rows)==info["mpp_native_manual_count"]
        validate_manual_receipt({**summary,"tasks":rows},prim,root_)
        source_count=fields_count=text_count=flag_count=empty_count=0
        with olefile.OleFileIO(path) as o:
            def get(n):return o.openstream([root_,"TBkndTask",n]).read()
            comp=o.openstream("\x01CompObj").read();m=get("FixedMeta");m2=get("Fixed2Meta");d2=get("Fixed2Data");vm=get("VarMeta");vd=get("Var2Data")
            for k,b in (("compobj_sha256",comp),("fixed2_meta_sha256",m2),("fixed2_data_sha256",d2),("var_meta_sha256",vm),("var_data_sha256",vd)):
                assert h(b)==summary[k]
            ver=bytes.fromhex(summary["compobj_version_record_hex"]);assert comp[28:28+len(ver)]==ver
            assert u(m[8:12])==u(m2[8:12])==summary["primary_row_count"]
            props=o.openstream([root_,"Props"]).read();assert h(props)==info["mpp_native_fixed_summary"]["props_sha256"]
            at=16;mp=None
            for _ in range(u(props[12:14])):
                size,key,_=struct.unpack_from("<III",props,at);at+=12
                if key==131092:mp=props[at:at+size]
                at+=size+(size&1)
            assert mp and h(mp)==info["mpp_native_fixed_summary"]["field_map_sha256"]
            for row in rows:
                w=summary["fixed2_meta_width"];a=row["fixed2_meta_offset"];mr=m2[a:a+w]
                assert mr.hex()==row["fixed2_meta_row_hex"] and u(mr[4:8])==row["fixed2_data_start"]
                idx=(row["primary_fixed_meta_offset"]-16)//47
                end=u(m2[a+w+4:a+w+8]) if idx+1<summary["primary_row_count"] else len(d2)
                assert end==row["fixed2_data_end"]
                source_count+=1
                for x in row["fields"].values():
                    if x is None:continue
                    f=x["field_map"];j=f["map_offset"];assert mp[j:j+28].hex()==f["map_record_hex"]
                    a=x["offset"];assert d2[a:a+x["size_bytes"]].hex()==x["bytes_hex"];fields_count+=1
                for x in row["flags"].values():
                    a=x["offset"];assert m2[a:a+1].hex()==x["bytes_hex"];flag_count+=1
                for x in row["texts"].values():
                    if x is None:continue
                    f=x["field_map"];j=f["map_offset"];assert mp[j:j+28].hex()==f["map_record_hex"]
                    a=x["var_meta_offset"];assert vm[a:a+12].hex()==x["var_meta_record_hex"]
                    a=x["offset"];assert vd[a:a+4+x["size_bytes"]].hex()==x["record_hex"]
                    text_count+=1
                    if x["decoded_source_observation"]["status"]=="SOURCE_EXPLICIT_EMPTY_TEXT":empty_count+=1
        ref=corpus/(("mspdiduration" if name.startswith("mpp") and name.endswith("duration") else name)+".xml")
        xml=ET.parse(ref).getroot();tasks={t.findtext("m:UID",namespaces=NS):t for t in xml.findall("m:Tasks/m:Task",NS) if t.findtext("m:UID",namespaces=NS) not in ("0",None)}
        observed={k:{} for k in XML}
        for row in rows:
            uid=row["uid"]
            if uid=="0":continue
            assert uid not in tasks or int(tasks[uid].findtext("m:ID",namespaces=NS))==row["id"]
            for key,x in row["fields"].items():
                if x is None:continue
                dec=x["decoded_source_observation"]
                v=dec.get("value_iso") if key in ("displayed_start","displayed_finish") else str(dec["tenths_minute"]) if key=="manual_duration" else dec["value"]
                if v is not None:observed[key][uid]=v
            for key,x in row["flags"].items():
                if key in observed:observed[key][uid]=x["value"]
            for key,x in row["texts"].items():
                if x is not None and x["decoded_source_observation"]["value"] is not None:observed[key][uid]=x["decoded_source_observation"]["value"]
        metrics={}
        for key,tag in XML.items():
            exp={}
            for uid,t in tasks.items():
                raw=t.findtext("m:"+tag,namespaces=NS)
                if raw is None:continue
                if key in ("manual","active"):value=raw in ("1","true")
                elif key=="manual_duration":value=str(xml_duration(raw))
                elif key=="manual_duration_units_code":value=int(raw)
                else:value=raw
                exp[uid]=value
            metrics[key]=metric(exp,observed[key])
        result={"file":path.name,"source_sha256":sha(path),"reference_sha256":sha(ref),"status":"REVIEW_ONLY","operation":op,
                "native_rows":len(rows),"source_rows_verified":source_count,"secondary_fields_byte_verified":fields_count,
                "flags_byte_verified":flag_count,"variable_text_records_byte_verified":text_count,"explicit_empty_text_records":empty_count,
                "nonempty_text_records":text_count-empty_count,"fields":metrics,"summary":summary,
                "independent_restore_exact":True,"reference_lane":"MS_PROJECT_GENERATOR" if name in ("task-textvalues","calendar-calendars","task-durations","task-links") else "DISTINCT_FORMAT_VARIANT" if name.startswith("mpp") else "ONPLANA_PUBLISHED_COMPANION"}
        results.append(result)
    return results

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("work","corpus","output"):p.add_argument(k,type=Path)
    a=p.parse_args();r=run(a.work,a.corpus);a.output.write_text(json.dumps(r,ensure_ascii=False,indent=2)+"\n")
    agg=collections.defaultdict(collections.Counter)
    for v in r:
        print(v["file"],v["status"],v.get("native_rows"),v.get("variable_text_records_byte_verified"))
        for k,x in v.get("fields",{}).items():
            for field in ("expected","correct","emitted_in_reference_scope"):agg[k][field]+=x[field]
    print("TOTAL",{k:dict(v) for k,v in agg.items()})
