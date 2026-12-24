"""Review-only version-framed native Revit compound types, not derivative quantities.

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
# Exact release-specific CellList / VerticalRegionsStructure tags and layer
# layouts from Apache-2.0 rvt-rs 0.31.0; do not infer an unknown release.
LAYOUTS={
    2022:(0x028d,0x1003,29,False),
    2024:(0x02d3,0x10a6,37,True),
    2025:(0x02ef,0x110e,37,True),
    2026:(0x02fd,0x1165,41,True),
    2027:(0x0310,0x11ab,41,True),
}
def layout_for(version):
    cell,tag,stride,wide=LAYOUTS[version]
    return b"\xff"*4+struct.pack("<H",cell)+b"\x01\0\0\0", b"\xff"*4+struct.pack("<H",tag),stride,wide
WINDOW=8192
MAX_PARTITION_STORED=128*1024*1024
MAX_PARTITION_INFLATED=512*1024*1024
MAX_MEMBER=32*1024*1024
MAX_TYPES=4096
U64_MAX=2**64-1
REVIEW="NATIVE_COMPOUND_LAYER_REVIEW_ONLY"


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _verified_members(raw):
    if len(raw)>MAX_PARTITION_STORED:
        raise ValueError("Compound partition stored budget exceeded")
    framed=b"".join(raw[i:i+64896] for i in range(0,len(raw),65249))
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
        yield total,member
        members+=1;total+=len(member)
    if not members:raise ValueError("Compound source has no verified members")


def capture_windows(raw,offsets):
    """CRC-checked windows in concatenated native member coordinates."""
    if len(offsets)>MAX_TYPES or any(type(x) is not int or not 0<=x<MAX_PARTITION_INFLATED for x in offsets):
        raise ValueError("Compound partition budget/offset hold")
    offsets=sorted(set(offsets));windows={x:bytearray() for x in offsets}
    total=members=0
    for base,member in _verified_members(raw):
        for x in offsets[bisect.bisect_right(offsets,base-WINDOW):bisect.bisect_left(offsets,base+len(member))]:
            lo=max(x,base);hi=min(x+WINDOW,base+len(member))
            if lo<hi:windows[x].extend(member[lo-base:hi-base])
        members+=1;total=base+len(member)
    if not members or any(len(b)<18 for b in windows.values()):
        raise ValueError("Compound source frame not located")
    return windows,{"stored_stream_sha256":_digest(raw),"stored_stream_bytes":len(raw),
                    "inflated_bytes":total,"crc_verified_members":members}


CATEGORY_FRAME=b"\xff"*8+b"\x01\x00\x00\x00"+b"\xff"*8
MAX_DISCOVERY_COPIES=4096

def discover_type_and_category_frames(raw,wanted_types,categories,version=2024):
    """Discover exact type and object-style frames in CRC-verified members.

    Preserve every candidate copy, including unset category values. Match
    across member boundaries; retain only small windows and the category spans.
    """
    if len(wanted_types)>MAX_TYPES or len(categories)>16:raise ValueError("Native discovery budget")
    header,_,_,wide=layout_for(version)
    patterns={struct.pack("<q",cat)+CATEGORY_FRAME:cat for cat in categories}
    windows={};category_hits={};active=[];tail=b"";total=members=0
    for base,member in _verified_members(raw):
        for off in active:
            buf=windows[off][1]
            buf.extend(member[:WINDOW-len(buf)])
        active=[off for off in active if len(windows[off][1])<WINDOW]
        chunk=tail+member;base0=base-len(tail)
        pos=0
        while wanted_types and (hit:=chunk.find(header,pos))>=0:
            pos=hit+len(header)
            if hit+18>len(chunk):continue
            t=struct.unpack_from("<Q" if wide else "<I",chunk,hit+10)[0];off=base0+hit
            if t not in wanted_types or off in windows:continue
            if len(windows)>=MAX_DISCOVERY_COPIES:raise ValueError("Native type copy budget exceeded")
            windows[off]=(t,bytearray(chunk[hit:hit+WINDOW]))
            if len(windows[off][1])<WINDOW:active.append(off)
        for pattern,cat in patterns.items():
            pos=0
            while (hit:=chunk.find(pattern,pos))>=0:
                pos=hit+len(pattern)
                if hit+36>len(chunk):continue
                offset=base0+hit
                key=(cat,offset)
                if key in category_hits:continue
                if len(category_hits)>=MAX_DISCOVERY_COPIES:raise ValueError("Native category copy budget exceeded")
                span=bytes(chunk[hit:hit+36])
                category_hits[key]={"category_id":cat,"inflated_offset":offset,"material_id_raw":struct.unpack_from("<Q",span,28)[0],"bytes_hex":span.hex(),"source_span_sha256":_digest(span)}
        tail=bytes(chunk[-35:])
        total=base+len(member);members+=1
    return windows,list(category_hits.values()),{"stored_stream_sha256":_digest(raw),"stored_stream_bytes":len(raw),
                                                "inflated_bytes":total,"crc_verified_members":members}


def _framing(data,at,tag=TAG,version=2024):
    if data[at-6:at]==tag:return "TYPE_TAG_"+str(version)
    if data[at-4:at]!=b"\x00"*4:return None
    # Exact counted UTF-16 type-name frame, not arbitrary numeric scanning.
    for k in range(1,min(256,(at-8)//2)+1):
        start=at-8-2*k
        if struct.unpack_from("<I",data,start)[0]==k and all(struct.unpack_from("<H",data,start+4+2*i)[0]>=32 for i in range(k)):
            return "COUNTED_TYPE_NAME"
    return None


def parse_type(window,type_id,offset,materials,declared,version=2024):
    header,tag,stride,wide=layout_for(version)
    if window[:10]!=header or struct.unpack_from("<Q" if wide else "<I",window,10)[0]!=type_id:
        raise ValueError("Compound native type identity mismatch")
    data=window[18:]
    nxt=data.find(header)
    if nxt>=0:data=data[:nxt]
    candidates=[]
    for at in range(6,len(data)-4):
        # Check the count first to avoid expensive name search on arbitrary bytes.
        n=struct.unpack_from("<I",data,at)[0]
        if not 1<=n<=32 or at+4+n*stride>len(data):continue
        framing=_framing(data,at,tag,version)
        if not framing:continue
        rows=[]
        for j in range(n):
            pos=at+4+j*stride
            if wide:
                width,mat,deck,fn=struct.unpack_from("<dQQI",data,pos)
                if stride==41:
                    repeated_fn=struct.unpack_from("<I",data,pos+28)[0]
                    # Fresh 2026/27 saved membrane rows use literal 999 in
                    # this secondary field, unlike positive geometry rows.
                    if repeated_fn!=fn and not (fn==100 and width==0 and repeated_fn==999):break
            else:
                width=struct.unpack_from("<d",data,pos)[0]
                fn=struct.unpack_from("<I",data,pos+8)[0]
                mat,deck=struct.unpack_from("<II",data,pos+16)
                mat=U64_MAX if mat==2**32-1 else mat
                deck=U64_MAX if deck==2**32-1 else deck
            if not (math.isfinite(width) and width<10 and (width>=.001 or (fn in (100,200) and width==0)) and
                    (mat in materials or mat==U64_MAX) and (deck in declared or deck==U64_MAX) and fn in (0,1,2,3,4,5,100,200)):break
            rows.append({"ordinal":j,"width_feet":width,"material_element_id":None if mat==U64_MAX else mat,
                         "material_name_reader_observation":materials.get(mat),
                         "material_resolution":"BY_CATEGORY_UNRESOLVED" if mat==U64_MAX else "NATIVE_MATERIAL_ID",
                         "deck_profile_element_id":None if deck==U64_MAX else deck,"function_code":fn,
                         **({"secondary_function_raw":repeated_fn} if stride==41 else {}),
                         "inflated_offset":offset+18+pos,"bytes_hex":data[pos:pos+stride].hex()})
        else:
            span=data[at:at+4+n*stride]
            candidates.append({"type_id":type_id,"source_type_header_offset":offset,"source_count_offset":offset+18+at,
                               "source_span_sha256":_digest(span),"source_span_bytes":len(span),"framing":framing,"revit_year":version,"record_stride_bytes":stride,"element_id_width_bytes":8 if wide else 4,"rows":rows})
    # Distinct valid framed possibilities are ambiguous, even if the first matches.
    if len(candidates)!=1:raise ValueError("Compound layer frame absent or ambiguous")
    return candidates[0]


def capture_compound_layers(reader,elements,provenance,declared_ids,saved_rows=None):
    version=reader.version
    if version not in LAYOUTS:return None
    declared=set(declared_ids)
    mats={e["id"]:e["typed"].get("name") for e in elements if e.get("class_name")=="Material" and isinstance(e.get("typed"),dict)}
    saved_class={row["id"]:row["class_name"] for row in (saved_rows or [])}
    elig={}
    for e in elements:
        cls=e.get("class_name")
        if cls not in ("Wall","Floor"):continue
        fields={v["name"]:v for v in e.get("fields",[]) if isinstance(v,dict) and "name" in v}
        t=fields.get("m_type_id",{}).get("id")
        category=fields.get("m_builtinCategory",{}).get("value")
        if cls=="Wall":
            n=fields.get("m_wall_layers",{}).get("len")
            confirmed=fields.get("m_wall_type_confirmed",{}).get("value") is True
            # Historical provenance-backed wall lane is unchanged.
        else:
            n=fields.get("m_slab_layers",{}).get("len")
            confirmed=(saved_class.get(t)=="FloorAttributes" and category==-2000032
                       and fields.get("m_slab_type_layer_count",{}).get("value")==n)
        if type(t) is int and t in declared and type(n) is int and 1<=n<=32 and confirmed:
            elig[e["id"]]=(t,n,cls,category,fields.get("m_slab_type_thickness",{}).get("value"))
    direct={};type_sources=collections.defaultdict(set)
    for id_,(t,n,cls,category,thickness) in elig.items():
        for source in provenance.get(str(id_),{}).get("value_sources",[]):
            if source.get("reader")!="wall_type_layers" or source.get("rule") not in ("agreeing","current"):continue
            parts=source.get("parts",[])
            if len(parts)!=1:continue
            part=parts[0];stream=part.get("stream");off=part.get("offset")
            if part.get("element_id")==t and isinstance(stream,str) and stream.startswith("Partitions/") and stream[11:].isdigit() and type(off) is int:
                type_sources[t].add((stream,off));direct[id_]=(stream,off)
    # Discover exact missing type frames and category object-style assignments.
    # All partitions must be CRC-verified before selecting an unprovenanced copy
    # or a category assignment; never infer from IFC or an unset category value.
    wanted={v[0] for v in elig.values()}
    category_ids={v[3] for v in elig.values() if v[3] in (-2000011,-2000032)}
    category_scan_ids=category_ids if version==2024 else set()
    copies=collections.defaultdict(list);unread_copies=collections.defaultdict(int)
    category_copies=collections.defaultdict(list);receipts={};stream_holds={}
    streams=sorted(x for x in reader.stream_names() if x.startswith("Partitions/") and x[11:].isdigit()) if hasattr(reader,"stream_names") else sorted({s for v in type_sources.values() for s,_ in v})
    total_stored=0;total_inflated=0
    for stream in streams:
        try:
            raw=reader.read_stream(stream);total_stored+=len(raw)
            if total_stored>256*1024*1024:raise ValueError("Aggregate partition source budget exceeded")
            windows,categories,receipt=discover_type_and_category_frames(raw,wanted,category_scan_ids,version)
            receipts[stream]=receipt;total_inflated+=receipt["inflated_bytes"]
            if total_inflated>1024*1024*1024:raise ValueError("Aggregate partition inflated budget exceeded")
            for off,(t,window) in windows.items():
                try:
                    obj=parse_type(window,t,off,mats,declared,version)
                    copies[t].append({"use":REVIEW,"stream":stream,**obj,**receipt})
                except (ValueError,struct.error):
                    unread_copies[t]+=1
            for row in categories:
                category_copies[row["category_id"]].append({"use":"NATIVE_CATEGORY_MATERIAL_REVIEW_ONLY","stream":stream,**row,**receipt})
        except (ValueError,TypeError,RuntimeError,OverflowError,struct.error,zlib.error) as exc:
            stream_holds[stream]=str(exc)[:150]
    types={};holds={}
    for t in wanted:
        found=copies[t];sources=type_sources.get(t,set())
        if len(sources)==1:
            selected=[x for x in found if (x["stream"],x["source_type_header_offset"])==next(iter(sources))]
            if len(selected)==1:
                types[t]={**selected[0],"selection":"READER_SELECTED_SOURCE"}
                continue
            holds[str(t)]="Reader-selected native type source not recovered";continue
        elif len(sources)>1:
            holds[str(t)]="Conflicting native type source locations";continue
        if not found or stream_holds or unread_copies[t]:
            holds[str(t)]="Native type source absent, unread or incomplete";continue
        def signature(x):
            return [(r["width_feet"],r["material_element_id"],r["deck_profile_element_id"],r["function_code"]) for r in x["rows"]]
        if any(signature(x)!=signature(found[0]) for x in found[1:]):
            holds[str(t)]="Native type copies disagree; current copy not proven";continue
        types[t]={**found[0],"selection":"ALL_DISCOVERED_TYPE_COPIES_AGREE","agreeing_copy_count":len(found),
                  "agreeing_copy_sources":[{"stream":x["stream"],"source_type_header_offset":x["source_type_header_offset"],"source_span_sha256":x["source_span_sha256"]} for x in found]}
    category_records=[];category_matches={};category_holds={}
    for cat in category_ids:
        rows=category_copies[cat]
        values={x["material_id_raw"] for x in rows}
        status="UNRESOLVED" if version==2024 else "SOURCE_CATEGORY_LAYOUT_UNQUALIFIED"
        if not stream_holds and rows and len(values)==1:
            val=next(iter(values))
            if val in mats and mats[val]:
                status="NATIVE_CATEGORY_MATERIAL_ID"
                category_matches[cat]={"material_id":val,"material_name_reader_observation":mats[val],
                                      "source_span_sha256":rows[0]["source_span_sha256"]}
            elif val in (0,U64_MAX):
                status="SOURCE_CATEGORY_UNSET"
        if status!="NATIVE_CATEGORY_MATERIAL_ID":category_holds[str(cat)]=status
        category_records.append({"use":"NATIVE_CATEGORY_MATERIAL_REVIEW_ONLY","category_id":cat,"status":status,
                                 "copy_count":len(rows),"source_copies":rows,"resolved_material":category_matches.get(cat)})
    links=[]
    for id_,(t,n,cls,category,thickness) in elig.items():
        obj=types.get(t)
        if obj is None:continue
        native_count=len(obj["rows"])
        # rvt-rs 0.31 layer_bands_field filters width_feet > 0.0. The
        # original type table may additionally contain explicit zero-width
        # membrane/non-geometric rows. Preserve them, but only bridge this
        # count discrepancy when the exact reader-selected native source is
        # attributable to this host, or all discovered native copies agree
        # and the host has a confirmed saved BasicWallType ID.
        positive_count=sum(r["width_feet"]>0 for r in obj["rows"])
        zero_width_bridge=(cls=="Wall" and native_count>n and positive_count==n
                           and ((direct.get(id_)==(obj["stream"],obj["source_type_header_offset"])
                                 and obj["selection"]=="READER_SELECTED_SOURCE")
                                or (obj["selection"]=="ALL_DISCOVERED_TYPE_COPIES_AGREE"
                                    and saved_class.get(t)=="BasicWallType")))
        if native_count!=n and not zero_width_bridge:continue
        if cls=="Floor" and (not isinstance(thickness,(float,int)) or not math.isfinite(thickness) or abs(sum(r["width_feet"] for r in obj["rows"])-thickness)>1e-5):continue
        if obj["selection"]!="READER_SELECTED_SOURCE":
            expected_class="BasicWallType" if cls=="Wall" else "FloorAttributes"
            if saved_class.get(t)!=expected_class:continue
        cat=category_matches.get(category) if any(r["material_element_id"] is None for r in obj["rows"]) else None
        links.append({"use":REVIEW,"element_id":id_,"type_id":t,"layer_count":native_count,"reader_geometry_layer_count":n,"positive_width_layer_count":positive_count,
                      "zero_width_source_rows":native_count-positive_count,"count_bridge": "READER_GEOMETRY_EXCLUDES_ZERO_WIDTH" if zero_width_bridge else "EXACT_NATIVE_ROW_COUNT",
                      "host_class":cls,"category_id":category,
                      "category_material":cat,
                      "link_evidence":"READER_VALUE_SOURCE" if direct.get(id_)==(obj["stream"],obj["source_type_header_offset"]) else "CONFIRMED_NATIVE_TYPE_ID_AND_LAYER_COUNT",
                      "stream":obj["stream"],"source_span_sha256":obj["source_span_sha256"]})
    wall_count=sum(v[2]=="Wall" for v in elig.values())
    return {"use":REVIEW,"eligible_walls":wall_count,"source_types":len(type_sources),"recovered_types":len(types),
            "recovered_wall_links":sum(x["host_class"]=="Wall" for x in links),"eligible_hosts":len(elig),"recovered_host_links":len(links),
            "type_holds":holds,"stream_holds":stream_holds,"stream_receipts":receipts,"category_holds":category_holds,
            "category_record_count":len(category_records),"types":list(types.values()),"links":links,"categories":category_records}
