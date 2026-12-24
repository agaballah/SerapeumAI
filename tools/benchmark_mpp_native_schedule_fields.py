"""Audit exact restored native schedule fields vs publisher companion XML.

MSPDI values are independently compared, never used to manufacture native
records. Total slack min(start,finish) is a diagnostic, not a native field.
"""
import argparse
import collections
import hashlib
import json
import re
import sqlite3
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from tools.benchmark_mpp_native_fixed import source_verify,metric,sha,NS
from src.engine.extractors.mpp_native_values import FIELDS_V2,decode_source_observation

XML_FIELDS={"constraint_type_code":"ConstraintType","constraint_date":"ConstraintDate","priority":"Priority",
 "actual_duration":"ActualDuration","scheduled_duration":"Duration","remaining_duration":"RemainingDuration",
 "percent_complete":"PercentComplete","percent_work_complete":"PercentWorkComplete","scheduled_start":"Start","scheduled_finish":"Finish",
 "early_start":"EarlyStart","early_finish":"EarlyFinish","late_start":"LateStart","late_finish":"LateFinish",
 "actual_start":"ActualStart","actual_finish":"ActualFinish","created_date":"CreateDate","resume_date":"Resume","stop_date":"Stop",
 "outline_level":"OutlineLevel","calendar_uid":"CalendarUID","deadline":"Deadline"}
DUR={"actual_duration","scheduled_duration","remaining_duration"}


def xml_duration(x):
    m=re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?",x)
    return None if not m else (Decimal(m[1] or 0)*3600+Decimal(m[2] or 0)*60+Decimal(m[3] or 0))/Decimal(6)


def expected(t,key,xmlfield):
    manual=t.findtext("m:Manual",namespaces=NS)
    if key in ("scheduled_duration","scheduled_start","scheduled_finish") and manual in ("1","true"):
        xmlfield={"scheduled_duration":"ScheduledDuration","scheduled_start":"ScheduledStart","scheduled_finish":"ScheduledFinish"}[key]
    raw=t.findtext("m:"+xmlfield,namespaces=NS)
    if raw in (None,""):return None
    if key in DUR:
        v=xml_duration(raw)
        return None if v is None else str(v)
    if FIELDS_V2[key][2]==19:return raw
    return int(raw)


def score(work,corpus):
    results=[]
    for op in json.loads((work/"operation-results.json").read_text()):
        path=corpus/op["file"];name=path.stem
        assert sha(path)==op["expected_sha256"] and op["archive_exact"] and op["independent_restore_exact"]
        ref=corpus/(("mspdiduration" if name.startswith("mpp") and name.endswith("duration") else
                     "task-links" if name=="task-links-modern-variant" else name)+".xml")
        root=next(x for x in work.glob("project_"+op["expected_sha256"][:12]+"_mpp_*") if not x.name.endswith("__original"))
        db=next(root.rglob("*.sqlite3"))
        with sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True) as c:
            assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
            info=json.loads(c.execute("select diagnostics_json from extraction_runs").fetchone()[0])
            assert info["mpp_native_fixed_status"]=="REVIEW_ONLY",info.get("coverage_holds")
            q="select source_uid,raw_json from mspdi_records where record_kind='mpp_native_fixed_field' order by ordinal"
            rr=c.execute(q).fetchall()
            old=work/(root.name+"__original")/db.relative_to(root)
            with sqlite3.connect(old.resolve().as_uri()+"?mode=ro",uri=True) as d: assert rr==d.execute(q).fetchall()
        rows={uid:json.loads(raw) for uid,raw in rr}
        summary=info["mpp_native_fixed_summary"]
        assert summary["field_contract"]==2 and len(rows)==info["mpp_native_fixed_count"]
        count,total_declared=source_verify(path,summary,rows)
        for row in rows.values():
            for key,obs in row["fields"].items():
                if obs is None:continue
                assert obs["field_map"]["category"]==FIELDS_V2[key][2]
                assert obs["decoded_source_observation"]==decode_source_observation(key,obs)
        root_xml=ET.parse(ref).getroot()
        tasks={t.findtext("m:UID",namespaces=NS):t for t in root_xml.findall("m:Tasks/m:Task",NS) if t.findtext("m:UID",namespaces=NS) not in ("0",None)}
        assert all(rows[u]["id"]==int(t.findtext("m:ID",namespaces=NS)) for u,t in tasks.items() if u in rows)
        fields={}
        for key,tag in XML_FIELDS.items():
            exp={u:v for u,t in tasks.items() if (v:=expected(t,key,tag)) is not None}
            obs={}
            for u,t in rows.items():
                if u=="0":continue
                raw=t["fields"][key]
                if raw is None:continue
                v=raw["decoded_source_observation"]
                value=(str(v["tenths_minute"]) if key in DUR else v["value_iso"] if FIELDS_V2[key][2]==19 else raw["value"])
                if value is not None:obs[u]=value
            fields[key]=metric(exp,obs)
        total={u:int(x) for u,t in tasks.items() if (x:=t.findtext("m:TotalSlack",namespaces=NS)) is not None}
        diag={}
        for u,row in rows.items():
            a,b=row["fields"]["start_slack"],row["fields"]["finish_slack"]
            if u!="0" and a is not None and b is not None:diag[u]=min(a["value"],b["value"])
        result={"file":path.name,"source_sha256":sha(path),"reference_sha256":sha(ref),"reference":ref.name,"operation":op,
                "native_records":len(rows),"source_byte_observations_verified":count,"raw_total_slack_declared":total_declared,
                "fields":fields,"min_start_finish_slack_diagnostic_only":metric(total,diag),
                "restored_native_records_exact":True,"map_receipt":summary,
                "reference_lane":"MS_PROJECT_GENERATOR" if name in ("task-durations","task-links","calendar-calendars") else "DISTINCT_FORMAT_VARIANT" if name=="task-links-modern-variant" or name.startswith("mpp") else "ONPLANA_PUBLISHED_COMPANION_NOT_DIRECT_MS_PROJECT_XML_PROVEN"}
        results.append(result)
    return results


if __name__=="__main__":
    p=argparse.ArgumentParser()
    for key in ("work","corpus","output"):p.add_argument(key,type=Path)
    a=p.parse_args();r=score(a.work,a.corpus);a.output.write_text(json.dumps(r,ensure_ascii=False,indent=2)+"\n")
    agg=collections.defaultdict(collections.Counter)
    for x in r:
        for k,v in x["fields"].items():
            for field in ("expected","correct","emitted_in_reference_scope"):agg[k][field]+=v[field]
        print(x["file"],x["source_byte_observations_verified"],x["min_start_finish_slack_diagnostic_only"]["correct"],x["min_start_finish_slack_diagnostic_only"]["expected"])
    print("TOTAL",{k:dict(v) for k,v in agg.items()})
