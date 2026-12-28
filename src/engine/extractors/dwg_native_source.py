"""Reviewed direct DWG original object packet, separate from converted DXF."""
from __future__ import annotations
import math,re
from pathlib import Path
from src.workers.document_reader_worker import strict_json
from src.infra.persistence.original_archive import sha256_file

REVISION="efa49d8054bc5de81ad7d025b8f2bba7351def23"
CONTRACT="AC1032_CIRCLE_LWPOLYLINE_V1"
MAX_PACKET_BYTES=16*1024*1024
MAX_HANDLES=50_000
MAX_RAW_BYTES=64*1024
KINDS={18:"CIRCLE",77:"LWPOLYLINE"}

def helper_capability(helper,helper_sha):
    """Old two-argument helpers remain derivative-only; only exact app-owned capability permits sidecar."""
    marker=helper.parent/"dwg-native-source-contract.json"
    if not marker.is_file() or marker.is_symlink() or getattr(marker.lstat(),"st_file_attributes",0)&0x400 or marker.lstat().st_nlink!=1 or marker.stat().st_size>2048:return False
    try:
        return strict_json(marker.read_bytes())=={"schema":1,"revision":REVISION,"contract":CONTRACT,"helper_sha256":helper_sha}
    except (ValueError,TypeError,UnicodeError,OSError):return False

def _integer(v,low,high):return type(v)is int and low<=v<=high

def _number(v):return type(v)in(int,float) and (type(v)is int and -10**100<=v<=10**100 or type(v)is float and math.isfinite(v))

def _vec(v):return isinstance(v,list) and len(v)==3 and all(_number(x)for x in v)

def _handle(v):return isinstance(v,str) and bool(re.fullmatch(r"[0-9A-F]{1,16}",v))

def parse_source_packet(path):
    """Fail closed on shape/count/budget mismatch before trusting native source records."""
    path=Path(path)
    if not path.is_file() or path.is_symlink() or path.lstat().st_nlink!=1 or getattr(path.lstat(),"st_file_attributes",0)&0x400 or path.stat().st_size>MAX_PACKET_BYTES:raise ValueError("Native DWG source packet absent/unsafe/over budget")
    d=strict_json(path.read_bytes())
    if not isinstance(d,dict) or type(d.get("schema"))is not int or d.get("schema")!=1 or d.get("revision")!=REVISION:raise ValueError("Native DWG packet schema/revision differs")
    if d.get("status")=="HOLD":
        if set(d)!={"schema","revision","status","reason","rows"} or d.get("rows")!=[] or d.get("reason") not in ("SOURCE_PACKET_UNAVAILABLE","SOURCE_VERSION_OR_SECURITY_UNQUALIFIED","HANDLE_BUDGET"):raise ValueError("Invalid native DWG hold packet")
        return d
    if set(d)!={"schema","revision","status","dwg_version","mapped_handles","type_prefix_held","object_type_counts","eligible_native_rows","held_native_rows","layer_refs_held","layers","rows"} or d["status"]!="REVIEW_ONLY" or d["dwg_version"]!="AC1032":raise ValueError("Unqualified native DWG source scope")
    c=d["object_type_counts"];rows=d["rows"]
    if not isinstance(c,dict) or len(c)>MAX_HANDLES or any(not isinstance(k,str) or not re.fullmatch(r"-?\d{1,5}",k) or not -32768<=int(k)<=32767 or not _integer(v,1,MAX_HANDLES) for k,v in c.items()) or any(not _integer(d[k],0,MAX_HANDLES)for k in ("mapped_handles","type_prefix_held","eligible_native_rows","held_native_rows")) or sum(c.values())+d["type_prefix_held"]!=d["mapped_handles"] or sum(c.get(str(k),0)for k in KINDS)!=d["eligible_native_rows"] or not isinstance(rows,list) or len(rows)+d["held_native_rows"]!=d["eligible_native_rows"]:raise ValueError("Native DWG source coverage counts differ")
    ids=set();offsets=set();observed={k:0 for k in KINDS}
    for row in rows:
        if not isinstance(row,dict) or set(row)!={"handle","native_type_code","entity_kind","object_offset","offset_basis","raw_merged_hex","handle_bits","layer_handle","owner_handle","entity_mode","invisible","linetype_scale","fields"}:raise ValueError("Native DWG object envelope differs")
        k=row["native_type_code"];h=row["handle"];o=row["object_offset"];raw=row["raw_merged_hex"];f=row["fields"]
        if type(k)is not int or KINDS.get(k)!=row["entity_kind"] or not _handle(h) or h=="0" or h in ids or not _integer(o,0,128*1024*1024-1) or o in offsets or row["offset_basis"]!="DECOMPRESSED_ACDB_OBJECTS" or not isinstance(raw,str) or not (2<=len(raw)<=MAX_RAW_BYTES*2) or len(raw)%2 or not re.fullmatch(r"[0-9a-f]+",raw) or not _integer(row["handle_bits"],0,len(raw)*4) or not _handle(row["layer_handle"]) or not _handle(row["owner_handle"]) or not _integer(row["entity_mode"],0,255) or type(row["invisible"])is not bool or not _number(row["linetype_scale"]) or not isinstance(f,dict):raise ValueError("Native DWG object identity/raw extent differs")
        ids.add(h);offsets.add(o);observed[k]+=1
        if k==18:
            if set(f)!={"center","radius","thickness","normal"} or not _vec(f["center"]) or not _vec(f["normal"]) or not _number(f["radius"]) or not _number(f["thickness"]):raise ValueError("Native circle source fields differ")
        else:
            if set(f)!={"flag_raw","constant_width","elevation","thickness","normal","vertices"} or not _integer(f["flag_raw"],-32768,32767) or not _vec(f["normal"]) or not all(_number(f[x])for x in ("constant_width","elevation","thickness")) or not isinstance(f["vertices"],list) or len(f["vertices"])>10000:raise ValueError("Native polyline source fields differ")
            for v in f["vertices"]:
                if not isinstance(v,dict) or set(v)!={"x","y","bulge","start_width","end_width","vertex_id"} or not all(_number(v[x])for x in ("x","y","bulge","start_width","end_width")) or not _integer(v["vertex_id"],-2**31,2**31-1):raise ValueError("Native polyline vertex fields differ")
    if any(observed[k]>c.get(str(k),0)for k in KINDS):raise ValueError("Native DWG source type denominator differs")
    layer_handles={row['layer_handle']for row in rows};layers=d['layers'];present=set()
    if not isinstance(layers,list) or not _integer(d['layer_refs_held'],0,len(layer_handles)) or len(layers)+d['layer_refs_held']!=len(layer_handles) or len(layers)>c.get('51',0):raise ValueError("Native DWG layer disposition differs")
    for layer in layers:
        if not isinstance(layer,dict) or set(layer)!={'handle','native_type_code','object_offset','raw_merged_hex','handle_bits','name'}:raise ValueError("Native DWG layer record differs")
        h=layer['handle'];raw=layer['raw_merged_hex'];o=layer['object_offset']
        if not _handle(h) or h not in layer_handles or h in present or h in ids or layer['native_type_code']!=51 or not _integer(o,0,128*1024*1024-1) or o in offsets or not isinstance(raw,str) or not 2<=len(raw)<=MAX_RAW_BYTES*2 or len(raw)%2 or not re.fullmatch(r'[0-9a-f]+',raw) or not _integer(layer['handle_bits'],0,len(raw)*4) or not isinstance(layer['name'],str) or len(layer['name'].encode('utf-8'))>4096:raise ValueError("Native DWG layer identity/source fields differ")
        present.add(h);offsets.add(o)
    return d
