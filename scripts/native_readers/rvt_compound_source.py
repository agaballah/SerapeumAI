"""Review-only native Revit 2024 wall compound types, not derivative quantities.

The measured 2024 format and offsets follow the Apache-2.0 rvt-rs source
(partition_compound_structure.rs, partition_names.rs, stream_layout.rs).
We independently require exact GZIP member CRCs and a matching source type
header before retaining any material ID, layer width, or function.
"""
import bisect
import collections
import hashlib
import math
import struct
import zlib

HEADER=bytes.fromhex("ffffffffd30201000000")
TAG=bytes.fromhex("ffffffffa610")
WINDOW=8192
MAX_PARTITION_STORED=128*1024*1024
MAX_PARTITION_INFLATED=512*1024*1024
MAX_MEMBER=32*1024*1024
MAX_TYPES=4096
U64_MAX=2**64-1
REVIEW="NATIVE_COMPOUND_LAYER_REVIEW_ONLY"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def capture_windows(raw,offsets):
    """CRC-checked windows in concatenated native member coordinates.

    Do not retain entire inflated partition (real source expands 378 MB).
    Any unsupported or missing checksum holds this partition's observations.
    """
    if len(raw)>MAX_PARTITION_STORED or len(offsets)>MAX_TYPES or any(type(x) is not int or not 0<=x<MAX_PARTITION_INFLATED for x in offsets):
        raise ValueError("Compound partition budget/offset hold")
    framed=b"".join(raw[i:i+64896] for i in range(0,len(raw),65249))
    offsets=sorted(set(offsets)); windows={x:bytearray() for x in offsets}
    cursor=total=members=0
    while (at:=framed.find(b"\x1f\x8b\x08",cursor))>=0:
        if at+10>len(framed) or framed[at+3]&0xe0:
            raise ValueError("Compound partition gzip header hold")
        flags=framed[at+3];body=at+10
        if flags&4:
            n=struct.unpack_from("<H",framed,body)[0];body+=2+n
        for flag in (8,16):
            if flags&flag:
                stop=framed.find(b"\x00",body)
                if stop<0:raise ValueError("Compound gzip field unterminated")
                body=stop+1
        if flags&2:body+=2
        d=zlib.decompressobj(-15);member=bytearray();pos=body
        limit=min(MAX_MEMBER,MAX_PARTITION_INFLATED-total)
        while not d.eof and pos<len(framed) and len(member)<limit:
            stop=min(pos+65536,len(framed))
            member.extend(d.decompress(framed[pos:stop],limit-len(member)))
            pos=stop
            if d.unconsumed_tail:break
        if not d.eof:raise ValueError("Compound gzip member incomplete or over budget")
        end=pos-len(d.unused_data)
        if end+8>len(framed) or struct.unpack_from("<II",framed,end)!=(zlib.crc32(member),len(member)&0xffffffff):
            raise ValueError("Compound gzip source CRC/size hold")
        cursor=end+8
        for x in offsets[bisect.bisect_right(offsets,total-WINDOW):bisect.bisect_left(offsets,total+len(member))]:
            lo=max(x,total);hi=min(x+WINDOW,total+len(member))
            if lo<hi:windows[x].extend(member[lo-total:hi-total])
        members+=1;total+=len(member)
    if not members or any(len(b)<18 for b in windows.values()):
        raise ValueError("Compound source frame not located")
    return windows,{"stored_stream_sha256":_digest(raw),"stored_stream_bytes":len(raw),
                    "inflated_bytes":total,"crc_verified_members":members}


def _framing(data,at):
    if data[at-6:at]==TAG:return "TYPE_TAG_2024"
    if data[at-4:at]!=b"\x00"*4:return None
    # Exact counted UTF-16 type-name frame, not arbitrary numeric scanning.
    for k in range(1,min(256,(at-8)//2)+1):
        start=at-8-2*k
        if struct.unpack_from("<I",data,start)[0]==k and all(struct.unpack_from("<H",data,start+4+2*i)[0]>=32 for i in range(k)):
            return "COUNTED_TYPE_NAME"
    return None


def parse_type(window,type_id,offset,materials,declared):
    if window[:10]!=HEADER or struct.unpack_from("<Q",window,10)[0]!=type_id:
        raise ValueError("Compound native type identity mismatch")
    data=window[18:]
    nxt=data.find(HEADER)
    if nxt>=0:data=data[:nxt]
    candidates=[]
    for at in range(6,len(data)-4):
        # Check the count first to avoid expensive name search on arbitrary bytes.
        n=struct.unpack_from("<I",data,at)[0]
        if not 1<=n<=32 or at+4+n*37>len(data):continue
        framing=_framing(data,at)
        if not framing:continue
        rows=[]
        for j in range(n):
            pos=at+4+j*37
            width,mat,deck,fn=struct.unpack_from("<dQQI",data,pos)
            if not (math.isfinite(width) and width<10 and (width>=.001 or (fn in (100,200) and width==0)) and
                    (mat in materials or mat==U64_MAX) and (deck in declared or deck==U64_MAX) and fn in (0,1,2,3,4,5,100,200)):break
            rows.append({"ordinal":j,"width_feet":width,"material_element_id":None if mat==U64_MAX else mat,
                         "material_name_reader_observation":materials.get(mat),
                         "material_resolution":"BY_CATEGORY_UNRESOLVED" if mat==U64_MAX else "NATIVE_MATERIAL_ID",
                         "deck_profile_element_id":None if deck==U64_MAX else deck,"function_code":fn,
                         "inflated_offset":offset+18+pos,"bytes_hex":data[pos:pos+37].hex()})
        else:
            span=data[at:at+4+n*37]
            candidates.append({"type_id":type_id,"source_type_header_offset":offset,"source_count_offset":offset+18+at,
                               "source_span_sha256":_digest(span),"source_span_bytes":len(span),"framing":framing,"rows":rows})
    # Distinct valid framed possibilities are ambiguous, even if the first matches.
    if len(candidates)!=1:raise ValueError("Compound layer frame absent or ambiguous")
    return candidates[0]


def capture_compound_layers(reader,elements,provenance,declared_ids):
    if reader.version!=2024:return None
    declared=set(declared_ids)
    mats={e["id"]:e["typed"].get("name") for e in elements if e.get("class_name")=="Material" and isinstance(e.get("typed"),dict)}
    elig={}
    for e in elements:
        if e.get("class_name")!="Wall":continue
        fields={v["name"]:v for v in e.get("fields",[]) if isinstance(v,dict) and "name" in v}
        t=fields.get("m_type_id",{}).get("id")
        n=fields.get("m_wall_layers",{}).get("len")
        if type(t) is int and t in declared and type(n) is int and 1<=n<=32 and fields.get("m_wall_type_confirmed",{}).get("value") is True:
            elig[e["id"]]=(t,n)
    direct={};type_sources=collections.defaultdict(set)
    for id_,(t,n) in elig.items():
        for s in provenance.get(str(id_),{}).get("value_sources",[]):
            if s.get("reader")!="wall_type_layers" or s.get("rule") not in ("agreeing","current"):continue
            parts=s.get("parts",[])
            if len(parts)!=1:continue
            part=parts[0];stream=part.get("stream");off=part.get("offset")
            if part.get("element_id")==t and isinstance(stream,str) and stream.startswith("Partitions/") and stream[11:].isdigit() and type(off) is int:
                type_sources[t].add((stream,off));direct[id_]=(stream,off)
    by_stream=collections.defaultdict(list);holds={}
    for t,sources in type_sources.items():
        if len(sources)!=1:holds[str(t)]="Conflicting native type source locations";continue
        stream,off=next(iter(sources));by_stream[stream].append((t,off))
    types={};receipts={}
    for stream,pairs in by_stream.items():
        try:
            windows,receipt=capture_windows(reader.read_stream(stream),[x[1] for x in pairs])
            receipts[stream]=receipt
            for t,off in pairs:
                try:
                    obj=parse_type(windows[off],t,off,mats,declared)
                    types[t]={"use":REVIEW,"stream":stream,**obj,**receipt}
                except (ValueError,struct.error) as exc:holds[str(t)]=str(exc)
        except (ValueError,TypeError,RuntimeError,OverflowError,struct.error,zlib.error) as exc:
            for t,_ in pairs:holds[str(t)]=str(exc)[:150]
    links=[]
    for id_,(t,n) in elig.items():
        obj=types.get(t)
        if obj is None or len(obj["rows"])!=n:continue
        links.append({"use":REVIEW,"element_id":id_,"type_id":t,"layer_count":n,
                      "link_evidence":"READER_VALUE_SOURCE" if direct.get(id_)==(obj["stream"],obj["source_type_header_offset"]) else "CONFIRMED_NATIVE_TYPE_ID_AND_LAYER_COUNT",
                      "stream":obj["stream"],"source_span_sha256":obj["source_span_sha256"]})
    return {"use":REVIEW,"eligible_walls":len(elig),"source_types":len(type_sources),"recovered_types":len(types),
            "recovered_wall_links":len(links),"type_holds":holds,"stream_receipts":receipts,
            "types":list(types.values()),"links":links}
