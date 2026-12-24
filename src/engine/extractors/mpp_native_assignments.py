"""Validate isolated native MPP14 assignment evidence, without schedule computation."""
import math
import struct
from decimal import Decimal
from datetime import datetime,timedelta

FIELDS={"uid":(0,4,3),"task_uid":(1,4,3),"resource_uid":(2,4,3),
        "units":(7,8,102),"work":(8,8,101),"actual_work":(10,8,101),
        "regular_work":(11,8,101),"remaining_work":(12,8,101),
        "start":(20,4,19),"finish":(21,4,19),
        "cost":(26,8,101),"actual_cost":(28,8,101),"remaining_cost":(29,8,101)}
WORK={"work","actual_work","regular_work","remaining_work"}
HASHES=("props_sha256","fixed_meta_sha256","fixed_data_sha256","var_meta_sha256","map_sha256","secondary_map_sha256")

def _decode(name,b):
    if len(b)==8:
        v=struct.unpack("<d",b)[0]
        if not math.isfinite(v):
            return {"status":"NONFINITE_NATIVE_HOLD","value":None}
        # MPXJ FieldMap 16.11 defines work as raw / 60000 hours,
        # currency as raw / 100, and units as raw / 100 percent.
        # Keep the original raw value; do not apply MPXJ's small-value truncation.
        raw=Decimal(str(v))
        scale=Decimal(1000 if name in WORK else 10000 if name=="units" else 100)
        return {"status":"NATIVE_VALUE_REVIEW_ONLY","raw_double":str(raw),
                "value":str(raw/scale),"unit":"minute" if name in WORK else "fraction" if name=="units" else "source_currency"}
    v=struct.unpack("<i",b)[0]
    if name in ("start","finish"):
        days=(v&0xffffffff)>>16;ticks=v&65535
        value=None if days in (0,1,65535) or ticks>=14400 else (datetime(1983,12,31)+timedelta(days=days,seconds=ticks*6)).isoformat()
        return {"status":"NATIVE_TIMESTAMP_REVIEW_ONLY" if value else "SOURCE_TIMESTAMP_UNRESOLVED","value":value}
    return {"status":"NATIVE_ID_REVIEW_ONLY","value":v}

def validate_assignments(receipt):
    if receipt.get("status")!="MPP14_NATIVE_ASSIGNMENTS_REVIEW_ONLY" or receipt.get("project_storage")!="   114":
        raise ValueError("Unqualified assignment source layout")
    for k in HASHES:
        v=receipt[k]
        if not isinstance(v,str) or len(v)!=64 or any(c not in "0123456789abcdef" for c in v):
            raise ValueError("Assignment source hash")
    rows=receipt["assignments"]
    counts=[receipt[k] for k in ("row_count","inactive_count","held_count")]
    if not isinstance(rows,list) or any(type(v)!=int or v<0 for v in counts) or counts[0]>100000 or len(rows)+sum(counts[1:])!=counts[0]:
        raise ValueError("Assignment source row accounting")
    for k in ("map_props_offset","secondary_map_props_offset"):
        if type(receipt[k])!=int or receipt[k]<28:raise ValueError("Assignment source map receipt")
    seen=set();positions=set();metadata=set()
    for row in rows:
        uid=row["uid"];start=row["fixed_data_start"];mp=row["fixed_meta_offset"];vp=row["var_meta_offset"]
        meta=bytes.fromhex(row["fixed_meta_hex"]);vm=bytes.fromhex(row["var_meta_hex"])
        if (uid in seen or start in positions or mp in metadata or not 0<=start<counts[0]*110 or start%110 or
            not 16<=mp<16+counts[0]*34 or (mp-16)%34 or len(meta)!=34 or meta[0]!=0 or
            struct.unpack_from("<i",meta,4)[0]!=start or vp<24 or (vp-24)%12 or len(vm)!=12 or
            str(struct.unpack_from("<i",vm)[0])!=uid):
            raise ValueError("Assignment source identity or bounds")
        seen.add(uid);positions.add(start);metadata.add(mp)
        if set(row["fields"])!=set(FIELDS):raise ValueError("Assignment field contract")
        for name,(fid,width,cat) in FIELDS.items():
            o=row["fields"][name];b=bytes.fromhex(o["bytes_hex"])
            if len(b)!=width:raise ValueError("Assignment source field width")
            for m in (o["field_map"],o["secondary_field_map"]):
                mb=bytes.fromhex(m["map_record_hex"])
                if (len(mb)!=28 or m["map_offset"]<0 or m["map_offset"]%28 or m["field_id"]!=255852544+fid or
                    struct.unpack_from("<i",mb,12)[0]!=m["field_id"] or m["category"]!=cat or
                    struct.unpack_from("<HH",mb,20)!=(cat,width) or m["size_bytes"]!=width or m["block"]!=0 or
                    struct.unpack_from("<H",mb,4)[0]!=m["data_offset"] or o["offset"]!=start+m["data_offset"] or
                    not start<=o["offset"]<=start+110-width):
                    raise ValueError("Assignment source map mismatch")
            o["decoded_source_observation"]=_decode(name,b)
        if str(row["fields"]["uid"]["decoded_source_observation"]["value"])!=uid:
            raise ValueError("Assignment UID mismatch")
    return rows
