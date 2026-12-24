"""Validate source-located MPP14 resource values and calendar links."""
import math
import re
import struct
from decimal import Decimal
from .mpp_native_assignments import HASHES

FIELDS={"id":(0,4,3),"uid":(27,4,3),"max_units":(4,8,102),
        "standard_rate_raw":(6,8,5),"overtime_rate_raw":(7,8,5),"cost_per_use_raw":(18,8,101),
        "actual_cost_raw":(11,8,101),"cost_raw":(12,8,101),"remaining_cost_raw":(21,8,101),
        "work":(13,8,101),"actual_work":(14,8,101),"remaining_work":(22,8,101),"regular_work":(38,8,101),
        "accrue_code":(19,2,2),"standard_rate_format_code":(70,2,2),"overtime_rate_format_code":(71,2,2)}

def decode_resource(name,b):
    if len(b)==8:
        v=struct.unpack("<d",b)[0]
        if not math.isfinite(v):return {"status":"NONFINITE_NATIVE_HOLD","value":None}
        raw=Decimal(str(v))
        if name.endswith("_raw"):
            return {"status":"NATIVE_RAW_DOUBLE_REVIEW_ONLY","value":str(raw),"unit":"unresolved_source_encoding"}
        scale=Decimal(10000 if name=="max_units" else 1000)
        return {"status":"NATIVE_VALUE_REVIEW_ONLY","raw_double":str(raw),"value":str(raw/scale),
                "unit":"fraction" if name=="max_units" else "minute"}
    return {"status":"NATIVE_CODE_REVIEW_ONLY","value":int.from_bytes(b,"little",signed=len(b)==4)}

def validate_resource_calendar(receipt):
    if receipt.get("status")!="MPP14_NATIVE_RESOURCE_CALENDAR_REVIEW_ONLY" or receipt.get("project_storage")!="   114":
        raise ValueError("Resource/calendar source layout")
    comp=bytes.fromhex(receipt["compobj_version_record_hex"])
    if len(comp)<6 or comp[-1]!=0 or struct.unpack_from("<i",comp)[0]!=len(comp)-4:
        raise ValueError("CompObj version bounds")
    app=comp[4:-1].decode("ascii")
    if app!=receipt["application_source"] or not re.fullmatch(r"Microsoft[. ]Project[. ](14|15|16)\.0",app):
        raise ValueError("Resource/calendar source version")
    for k in HASHES+("compobj_sha256","calendar_meta_sha256","calendar_data_sha256"):
        v=receipt[k]
        if not isinstance(v,str) or len(v)!=64 or any(c not in "0123456789abcdef" for c in v):
            raise ValueError("Resource/calendar source hash")
    rows=receipt["resources"];calendars=receipt["calendars"]
    counts=[receipt[k] for k in ("row_count","inactive_count","held_count","calendar_meta_rows","calendar_inactive_rows")]
    if any(type(v)!=int or v<0 for v in counts) or counts[0]>100003 or counts[3]>100004 or counts[4]>counts[3] or len(rows)+sum(counts[1:3])!=counts[0]:
        raise ValueError("Resource/calendar row accounting")
    for k in ("map_props_offset","secondary_map_props_offset"):
        if type(receipt[k])!=int or receipt[k]<28:raise ValueError("Resource source map receipt")
    seen=set();locations=set();spans=[]
    for row in rows:
        uid=row["uid"];st=row["fixed_data_start"];en=row["fixed_data_end"];mp=row["fixed_meta_offset"];vp=row["var_meta_offset"]
        meta=bytes.fromhex(row["fixed_meta_hex"]);vm=bytes.fromhex(row["var_meta_hex"])
        if (uid in seen or mp in locations or not 0<=st<en or not 16<=mp<16+counts[0]*37 or (mp-16)%37 or
            len(meta)!=37 or meta[0]!=0 or struct.unpack_from("<i",meta,4)[0]!=st or vp<24 or
            (vp-24)%12 or len(vm)!=12 or str(struct.unpack_from("<i",vm)[0])!=uid):
            raise ValueError("Resource identity or bounds")
        seen.add(uid);locations.add(mp);spans.append((st,en))
        if set(row["fields"])!=set(FIELDS):raise ValueError("Resource field contract")
        for name,(fid,width,cat) in FIELDS.items():
            o=row["fields"][name];b=bytes.fromhex(o["bytes_hex"])
            if len(b)!=width:raise ValueError("Resource field width")
            for m in (o["field_map"],o["secondary_field_map"]):
                mb=bytes.fromhex(m["map_record_hex"])
                if (len(mb)!=28 or m["map_offset"]<0 or m["map_offset"]%28 or m["field_id"]!=205520896+fid or
                    struct.unpack_from("<i",mb,12)[0]!=m["field_id"] or m["category"]!=cat or
                    struct.unpack_from("<HH",mb,20)!=(cat,width) or m["size_bytes"]!=width or m["block"]!=0 or
                    struct.unpack_from("<H",mb,4)[0]!=m["data_offset"] or o["offset"]!=st+m["data_offset"] or
                    not st<=o["offset"]<=en-width):
                    raise ValueError("Resource source map mismatch")
            o["decoded_source_observation"]=decode_resource(name,b)
        if str(row["fields"]["uid"]["decoded_source_observation"]["value"])!=uid:
            raise ValueError("Resource UID mismatch")
    spans.sort()
    if any(a[1]>b[0] for a,b in zip(spans,spans[1:])):raise ValueError("Resource source overlap")
    cids=set();source_offsets=set();active={}
    for row in calendars:
        uid=row["uid"];st=row["fixed_data_start"];en=row["fixed_data_end"];mp=row["fixed_meta_offset"];off=row["offset"]
        m=bytes.fromhex(row["fixed_meta_hex"]);b=bytes.fromhex(row["bytes_hex"])
        if (uid in cids or off in source_offsets or not 0<=st<=off<=en-12 or (en-st)%12 or (off-st)%12 or
            not 16<=mp<16+counts[3]*10 or (mp-16)%10 or len(m)!=10 or m[0]!=0 or
            struct.unpack_from("<i",m,4)[0]!=st or len(b)!=12):
            raise ValueError("Calendar source identity or bounds")
        a,b1,c=struct.unpack("<iii",b)
        u,base,res=(a,b1,c) if app.endswith("14.0") else (c,a,b1)
        if u<=0 or str(u)!=uid or row["base_uid"]!=base or row["resource_uid"]!=res:
            raise ValueError("Calendar source fields")
        if mp in active and active[mp][:2]!=(st,en):raise ValueError("Calendar metadata conflict")
        active.setdefault(mp,(st,en,set()))[2].add(off);cids.add(uid);source_offsets.add(off)
    if len(active)+counts[4]!=counts[3] or any(offsets!=set(range(st,en,12)) for st,en,offsets in active.values()):
        raise ValueError("Calendar active source row completeness")
    calendar_spans=sorted((v[0],v[1]) for v in active.values())
    if any(a[1]>b[0] for a,b in zip(calendar_spans,calendar_spans[1:])):raise ValueError("Calendar source overlap")
    return rows,calendars
