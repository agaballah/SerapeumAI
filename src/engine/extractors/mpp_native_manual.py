"""Strict review-only observations from MPP14 secondary and variable streams."""
import re
from src.engine.extractors.mpp_native_values import decode_source_observation

MANUAL_FIELDS={"displayed_start":(1283,4,19),"displayed_finish":(1284,4,19),
               "manual_duration":(1288,4,3),"manual_duration_units_code":(1289,2,2)}
TEXT_IDS={"start_text":1285,"finish_text":1286,"duration_text":1287}


def flag_layout(version):
    if version==14:return {"manual":(8,8),"active":(8,4),"show_start_text":(86,4),"show_finish_text":(86,8),"show_duration_text":(86,16)}
    if version==15:return {"manual":(8,128),"active":(8,64),"show_start_text":(87,2),"show_finish_text":(87,4),"show_duration_text":(87,8)}
    if version==16:return {"manual":(8,128),"active":(8,64),"show_start_text":(87,64),"show_finish_text":(87,128),"show_duration_text":(88,1)}
    raise ValueError("Unqualified native manual flag version")


def u(b):return int.from_bytes(b,"little")


def decode_text(record):
    payload=record[4:]
    if len(record)<4 or u(record[:4])!=len(payload) or len(payload)%2:raise ValueError("Native text record length mismatch")
    try:literal=payload.decode("utf-16-le",errors="strict")
    except UnicodeDecodeError:return {"status":"SOURCE_TEXT_ENCODING_HOLD","value":None}
    value,sep,tail=literal.partition("\0")
    return {"status":"SOURCE_TEXT_REVIEW_ONLY" if value else "SOURCE_EXPLICIT_EMPTY_TEXT",
            "value":value,"nul_terminated":bool(sep),"trailing_chars":len(tail)}


def _map(f,field,width,category,block):
    raw=bytes.fromhex(f["map_record_hex"])
    if (len(raw)!=28 or f["field_id"]!=188743680+field or u(raw[12:16])!=f["field_id"] or
            f["category"]!=category or u(raw[20:22])!=category or f["block"]!=block or
            u(raw[4:6])!=f["data_offset"] or u(raw[22:24])!=f["size_bytes"] or
            (width is not None and f["size_bytes"]!=width)):
        raise ValueError("Native manual field map identity mismatch")


def validate_manual_receipt(receipt,primary_rows,project_storage):
    if receipt["status"]!="MPP_NATIVE_MANUAL_SOURCE_REVIEW_ONLY" or project_storage!="   114":
        raise ValueError("Unqualified secondary source receipt")
    version=receipt["application_version"];flags=flag_layout(version)
    version_record=bytes.fromhex(receipt["compobj_version_record_hex"])
    if (receipt["compobj_offset"]!=28 or len(version_record)<6 or u(version_record[:4])!=len(version_record)-4 or
            version_record[-1]!=0 or not re.fullmatch(r"Microsoft[. ]Project[. ]"+str(version)+r"\.0",version_record[4:-1].decode("ascii"))):
        raise ValueError("Native application version mismatch")
    for k in ("compobj_sha256","fixed2_meta_sha256","fixed2_data_sha256","var_meta_sha256","var_data_sha256"):
        if not isinstance(receipt[k],str) or not re.fullmatch("[0-9a-f]{64}",receipt[k]):raise ValueError("Source digest unavailable")
    primary={r["uid"]:r for r in primary_rows}
    rows=receipt["tasks"];uids=[r["uid"] for r in rows];held=receipt["held_uids"]
    if len(uids)!=len(set(uids)) or len(held)!=len(set(held)) or set(uids)&set(held) or set(uids)|set(held)!=set(primary):
        raise ValueError("Secondary primary-identity accounting mismatch")
    width=receipt["fixed2_meta_width"];count=receipt["primary_row_count"]
    if not 92<=width<=96 or not 0<count<=100003:raise ValueError("Secondary metadata layout mismatch")
    base=project_storage+"/TBkndTask/"
    for row in rows:
        uid=row["uid"];ref=primary[uid];pp=row["primary_fixed_meta_offset"]
        index=(pp-16)//47;mp=row["fixed2_meta_offset"]
        if ref["id"]!=row["id"] or ref["fixed_meta_offset"]!=pp or pp<16 or (pp-16)%47 or not 0<=index<count or mp!=16+width*index:
            raise ValueError("Secondary task row identity mismatch")
        meta=bytes.fromhex(row["fixed2_meta_row_hex"]);st=row["fixed2_data_start"];en=row["fixed2_data_end"]
        if len(meta)!=width or u(meta[4:8])!=st or not 0<=st<en:raise ValueError("Secondary source row range mismatch")
        if set(row["fields"])!=set(MANUAL_FIELDS) or set(row["texts"])!=set(TEXT_IDS) or set(row["flags"])!=set(flags):raise ValueError("Secondary source fields mismatch")
        for key,obs in row["fields"].items():
            if obs is None:continue
            fid,size,cat=MANUAL_FIELDS[key];f=obs["field_map"];_map(f,fid,size,cat,1)
            raw=bytes.fromhex(obs["bytes_hex"])
            if (len(raw)!=size or obs["size_bytes"]!=size or obs["value"]!=int.from_bytes(raw,"little",signed=size==4) or
                obs["stream"]!=base+"Fixed2Data" or obs["offset"]!=st+f["data_offset"] or not st<=obs["offset"]<=en-size):
                raise ValueError("Secondary fixed observation mismatch")
            semantic={"displayed_start":"scheduled_start","displayed_finish":"scheduled_finish","manual_duration":"scheduled_duration","manual_duration_units_code":"duration_units_code"}[key]
            obs["decoded_source_observation"]=decode_source_observation(semantic,obs)
        for key,obs in row["flags"].items():
            rel,mask=flags[key];v=meta[rel]
            if (obs["stream"]!=base+"Fixed2Meta" or obs["offset"]!=mp+rel or obs["mask"]!=mask or
                obs["byte_value"]!=v or obs["bytes_hex"]!=bytes([v]).hex() or obs["value"] is not bool(v&mask)):
                raise ValueError("Native manual flags do not match source metadata")
        for key,obs in row["texts"].items():
            if obs is None:continue
            fid=TEXT_IDS[key];_map(obs["field_map"],fid,None,8,1)
            rec=bytes.fromhex(obs["record_hex"]);vm=bytes.fromhex(obs["var_meta_record_hex"])
            if (len(vm)!=12 or u(vm[:4])!=int(uid) or u(vm[4:8])!=obs["offset"] or u(vm[8:10])!=fid or
                obs["stream"]!=base+"Var2Data" or obs["field_map"]["data_offset"]!=65535 or
                obs["var_meta_offset"]<24 or (obs["var_meta_offset"]-24)%12 or not 0<=obs["size_bytes"]<=65536 or len(rec)!=4+obs["size_bytes"]):
                raise ValueError("Native manual variable metadata mismatch")
            obs["decoded_source_observation"]=decode_text(rec)
    return rows
