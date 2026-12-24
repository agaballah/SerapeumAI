"""Verify restored MPP14 resource and calendar source records independently."""
import argparse,collections,hashlib,json,sqlite3,struct
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET
import olefile
from tools.benchmark_mpp_native_assignments import val,metric,NS
FIELDS={"id":"ID","uid":"UID","max_units":"MaxUnits","standard_rate_raw":"StandardRate",
        "overtime_rate_raw":"OvertimeRate","cost_per_use_raw":"CostPerUse","actual_cost_raw":"ActualCost",
        "cost_raw":"Cost","remaining_cost_raw":"RemainingCost","work":"Work","actual_work":"ActualWork",
        "remaining_work":"RemainingWork","regular_work":"RegularWork","accrue_code":"AccrueAt",
        "standard_rate_format_code":"StandardRateFormat","overtime_rate_format_code":"OvertimeRateFormat"}
WORK={"work","actual_work","remaining_work","regular_work"}
def sha(b):return hashlib.sha256(b).hexdigest()
def value(k,v):
    if v in (None,""):return None
    if k in WORK:return val(k,v)
    if k in {"id","uid","accrue_code","standard_rate_format_code","overtime_rate_format_code"}:return int(v)
    return Decimal(v)
def metrics(exp,obs,tolerance=False):
    return {"expected":len(exp),"correct":sum(k in obs and (abs(obs[k]-v)<=Decimal("1e-9") if tolerance else obs[k]==v) for k,v in exp.items()),
        "emitted_in_reference_scope":sum(k in exp for k in obs)}
def run(previous,work):
    files={r["file"]:(previous/"corpus"/r["file"],r) for r in json.loads((previous/"sources.json").read_text())}
    if (work/"sources.json").exists():
        files.update({r["file"]:(work/"corpus"/r["file"],r) for r in json.loads((work/"sources.json").read_text())})
    results=[]
    for op in json.loads((work/"op"/"operation-results.json").read_text()):
        path,s=files[op["file"]]
        refname=path.with_suffix(".xml").name
        if path.name.endswith("-mpp14.mpp"):refname=path.name.replace("-mpp14.mpp","-mspdi.xml")
        if path.name=="mpp14costratetable.mpp":refname="mspdicostratetable.xml"
        ref,rs=files[refname]
        assert sha(path.read_bytes())==s["sha256"] and sha(ref.read_bytes())==rs["sha256"]
        assert op["archive_exact"] and op["independent_restore_exact"]
        root=next(p for p in (work/"op").glob("project_"+s["sha256"][:12]+"_*") if not p.name.endswith("__original"))
        db=next(root.rglob("*.sqlite3"))
        with sqlite3.connect(db.as_uri()+"?mode=ro",uri=True) as c:
            assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
            info=json.loads(c.execute("select diagnostics_json from extraction_runs").fetchone()[0])
            if info["mpp_native_resource_calendar_status"]!="REVIEW_ONLY":
                results.append({"file":path.name,"status":"NATIVE_SOURCE_LAYOUT_HELD","reason":info.get("coverage_holds"),"operation":op});continue
            groups={}
            for kind in ("mpp_native_resource_field","mpp_native_calendar_link"):
                groups[kind]={u:json.loads(j) for u,j in c.execute("select source_uid,raw_json from mspdi_records where record_kind=?",(kind,))}
            derivative=ET.parse(db.parent/info["derivative_archive_relpath"]).getroot()
            assert sha((db.parent/info["mpp_cached_observations_archive_relpath"]).read_bytes())==info["mpp_cached_observations_sha256"]
        rows=groups["mpp_native_resource_field"];cals=groups["mpp_native_calendar_link"];summary=info["mpp_native_resource_calendar_summary"]
        with olefile.OleFileIO(path) as o:
            streams={"compobj":o.openstream("\x01CompObj").read(),"props":o.openstream(["   114","Props"]).read()}
            for name,stream in (("fixed_meta","FixedMeta"),("fixed_data","FixedData"),("var_meta","VarMeta")):
                streams[name]=o.openstream(["   114","TBkndRsc",stream]).read()
            streams["calendar_meta"]=o.openstream(["   114","TBkndCal","FixedMeta"]).read()
            streams["calendar_data"]=o.openstream(["   114","TBkndCal","FixedData"]).read()
        for n,b in streams.items():assert sha(b)==summary[n+"_sha256"]
        comp=bytes.fromhex(summary["compobj_version_record_hex"])
        assert streams["compobj"][28:28+len(comp)]==comp
        props=streams["props"];maps={}
        for key,label in [(131093,"map"),(50331669,"secondary_map")]:
            a=summary[label+"_props_offset"];size,k=struct.unpack_from("<ii",props,a-12)
            assert k==key;maps[label]=props[a:a+size];assert sha(maps[label])==summary[label+"_sha256"]
        vm=streams["var_meta"];meta=streams["fixed_meta"];data=streams["fixed_data"]
        varids={struct.unpack_from("<i",vm,i)[0] for i in range(24,len(vm),12)}
        # Independently enumerate native active IDs, not MPXJ output identity.
        active=set()
        for i in range(16,len(meta),37):
            if meta[i]==0:
                st=struct.unpack_from("<i",meta,i+4)[0];u=struct.unpack_from("<i",data,st+4)[0]
                if u in varids:active.add(str(u))
        assert set(rows)==active
        fields_count=0
        for u,row in rows.items():
            for k,buf,l in [("fixed_meta",meta,37),("var_meta",vm,12)]:
                off=row[k+"_offset"];assert buf[off:off+l].hex()==row[k+"_hex"]
            for o in row["fields"].values():
                for k,label in [("field_map","map"),("secondary_field_map","secondary_map")]:
                    m=o[k];assert maps[label][m["map_offset"]:m["map_offset"]+28].hex()==m["map_record_hex"]
                b=bytes.fromhex(o["bytes_hex"]);assert data[o["offset"]:o["offset"]+len(b)]==b;fields_count+=1
        cm=streams["calendar_meta"];cv=streams["calendar_data"];actual={}
        for i in range(16,len(cm),10):
            if cm[i]!=0:continue
            st=struct.unpack_from("<i",cm,i+4)[0];en=struct.unpack_from("<i",cm,i+14)[0] if i+10<len(cm) else len(cv)
            for pos in range(st,en,12):
                a,b,c=struct.unpack_from("<iii",cv,pos)
                u,base,res=(a,b,c) if summary["application_source"].endswith("14.0") else (c,a,b)
                actual[str(u)]=(base,res,pos)
        assert set(cals)==set(actual)
        for uid,row in cals.items():
            assert actual[uid]==(row["base_uid"],row["resource_uid"],row["offset"])
            assert cv[row["offset"]:row["offset"]+12].hex()==row["bytes_hex"]
            off=row["fixed_meta_offset"];assert cm[off:off+10].hex()==row["fixed_meta_hex"]
        x=ET.parse(ref).getroot()
        refs={t.findtext("m:UID",namespaces=NS):t for t in x.findall("m:Resources/m:Resource",NS)}
        old={t.findtext("m:UID",namespaces=NS):t for t in derivative.findall("m:Resources/m:Resource",NS)}
        expcal={t.findtext("m:UID",namespaces=NS):t for t in x.findall("m:Calendars/m:Calendar",NS)}
        field_results={}
        for k,t in FIELDS.items():
            exp={u:v for u,r in refs.items() if (v:=value(k,r.findtext("m:"+t,namespaces=NS))) is not None}
            obs={u:(Decimal(v) if k in WORK else value(k,v)) for u,r in rows.items() if (v:=r["fields"][k]["decoded_source_observation"]["value"]) is not None}
            prev={u:v for u,r in old.items() if (v:=value(k,r.findtext("m:"+t,namespaces=NS))) is not None}
            # Raw rate/cost values are not a certified interpreted amount.
            # Compare literal observations only, and disclose nonzero mismatches.
            field_results[k]={"native":metrics(exp,obs,k.endswith("_raw")),"derivative":metrics(exp,prev),
              "native_mismatch":[[u,str(v),str(obs.get(u))] for u,v in exp.items() if u not in obs or (abs(obs[u]-v)>Decimal("1e-9") if k.endswith("_raw") else obs[u]!=v)]}
        reflinks={u:int(t.findtext("m:CalendarUID",namespaces=NS)) for u,t in refs.items() if t.findtext("m:CalendarUID",namespaces=NS) not in (None,"")}
        links=collections.defaultdict(list)
        for u,row in cals.items():links[str(row["resource_uid"])].append(int(u))
        oblinks={u:values[0] for u,values in links.items() if len(values)==1}
        refbase={u:int(t.findtext("m:BaseCalendarUID",namespaces=NS)) for u,t in expcal.items() if t.findtext("m:BaseCalendarUID",namespaces=NS) not in (None,"")}
        obbase={u:r["base_uid"] for u,r in cals.items()}
        result={"file":path.name,"source_sha256":s["sha256"],"reference_sha256":rs["sha256"],"reference":ref.name,
                "reference_lane":"different version companion; diagnostic only" if path.name=="mpp14costratetable.mpp" else "same-version Project VBA authoring pair",
                "native_resources":len(rows),"native_resource_byte_fields":fields_count,
                "native_calendar_rows":len(cals),"calendar_reference_ids":len(expcal),"native_calendar_extra_ids":sorted(set(cals)-set(expcal)),
                "extra_native_calendar_records":[{"uid":u,"resource_uid":cals[u]["resource_uid"],"base_uid":cals[u]["base_uid"]} for u in sorted(set(cals)-set(expcal))],
                "calendar_resource_links":metric(reflinks,oblinks),"calendar_base_ids":metric(refbase,obbase),
                "native_resource_extra_ids":sorted(set(rows)-set(refs)),"native_resource_missing_ids":sorted(set(refs)-set(rows)),
                "fields":field_results,"operation":op}
        results.append(result)
    return results
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("previous",type=Path);p.add_argument("work",type=Path);p.add_argument("output",type=Path);a=p.parse_args()
    results=run(a.previous,a.work)
    a.output.write_text(json.dumps(results,indent=2)+"\n")
    for r in results:
        print(r["file"],r.get("native_resources"),r.get("native_calendar_rows"),r.get("calendar_resource_links"),r.get("native_calendar_extra_ids"),{k:v["native_mismatch"] for k,v in r.get("fields",{}).items() if v["native_mismatch"]})
