"""Measured Revit 2024–2027 native active-site observations, review only.

Measured source groups/field anchors are based on rvt-rs Apache-2.0
native_segments.rs, native_document.rs, geo_location.rs. This is a
conservative explicitly release-framed reader; no fitted IFC transform or location
inference. Coordinates are project-local sensitive data, never telemetry.
"""
import collections
import hashlib
import math
import struct
import zlib

try:
    from .rvt_compound_source import MAX_PARTITION_STORED, MAX_PARTITION_INFLATED, MAX_MEMBER
except ImportError:
    from rvt_compound_source import MAX_PARTITION_STORED, MAX_PARTITION_INFLATED, MAX_MEMBER

TAGS={"ActiveGeoLocationTrackingElement":0x0084,"GeoLocation":0x0882,"GeoSite":0x0883}
MAX_GROUP=64*1024*1024
MAX_SITE_ROWS=256
MAX_SITE_RECORD=65536
USE="NATIVE_ACTIVE_SITE_REVIEW_ONLY"
SITE_ANGLE_MARK=bytes.fromhex("ffffffffdb0f")+b"\xff"*16
MATRIX_MARKS=(bytes.fromhex("01000000ffffffff")+b"\x00"*12,
              bytes.fromhex("01000000ffffffff4901"))
# Exact segment/checkback and native site class tags observed and checked
# against each release's original records, not inferred by a version offset.
# 2027 GeoSite has one of two explicitly measured optional-object prefixes
# after the angle marker; their semantics are not inferred.
SITE_LAYOUTS={
    2024:(3708,3701,TAGS,0x0149,0x0fdb,0),
    2025:(3801,3794,{"ActiveGeoLocationTrackingElement":0x0089,"GeoLocation":0x08b8,"GeoSite":0x08b9},0x015c,0x103c,0),
    2026:(3880,3873,{"ActiveGeoLocationTrackingElement":0x0089,"GeoLocation":0x08e0,"GeoSite":0x08e1},0x0164,0x1090,0),
    2027:(3939,3932,{"ActiveGeoLocationTrackingElement":0x0088,"GeoLocation":0x0908,"GeoSite":0x0909},0x0168,0x10d7,4),
}


def sha(data):return hashlib.sha256(data).hexdigest()


def read_site_record_groups(raw,stream,wanted,version=2024):
    """Match only complete channel-102 group records, CRC/checkback/count/size checked."""
    if version not in SITE_LAYOUTS:raise ValueError("Unsupported native site release")
    seg,check,tags,_,_,_=SITE_LAYOUTS[version]
    if len(raw)>MAX_PARTITION_STORED:raise ValueError("Site partition budget")
    framed=b"".join(raw[i:i+64896] for i in range(0,len(raw),65249))
    pos=base=members=0;active=None;records=[];raw_digest=sha(raw)
    while (at:=framed.find(b"\x1f\x8b\x08",pos))>=0:
        if at<26:raise ValueError("Site segment marker absent")
        tag,flags,count,size,bodybytes,channel=struct.unpack_from("<HIIIIQ",framed,at-26)
        end=at+size-8
        if not (tag==seg and flags>>2 and size>=18 and end+6<=len(framed) and
                channel in (101,102,103) and struct.unpack_from("<HI",framed,end)==(check,size)):
            raise ValueError("Unsupported site release segment/checkback")
        pos=end+6
        d=zlib.decompressobj(31);data=d.decompress(framed[at:end],MAX_MEMBER+1)
        if not d.eof or d.unused_data or len(data)>MAX_MEMBER:raise ValueError("Site member CRC/size/budget")
        members+=1
        if base+len(data)>MAX_PARTITION_INFLATED:raise ValueError("Site partition inflated budget")
        if channel==102:
            if bool(flags&1)!=(active is not None):raise ValueError("Site group continuation mismatch")
            if active is None:active=[base,bytearray(),0,0,at-26]
            if len(active[1])+len(data)>MAX_GROUP:raise ValueError("Site record group budget")
            active[1].extend(data);active[2]+=count;active[3]+=bodybytes
            if not flags&2:
                start,buf,cnt,bs,marker=active;active=None;offset=rows=sizes=0
                while offset<len(buf):
                    if offset+20>len(buf):raise ValueError("Truncated site group record")
                    id_,word,n=struct.unpack_from("<QII",buf,offset);b=offset+16;end_=b+n
                    if end_+4>len(buf) or struct.unpack_from("<I",buf,end_)[0]!=n:raise ValueError("Site group dual lengths")
                    if id_ in wanted:
                        if n>MAX_SITE_RECORD or len(records)>=MAX_SITE_ROWS:raise ValueError("Site record budget")
                        body=bytes(buf[b:end_]);record=bytes(buf[offset:end_+4])
                        if len(body)<2 or struct.unpack_from("<H",body)[0]!=tags[wanted[id_]]:
                            raise ValueError("Native site class tag mismatch")
                        records.append({"use":USE,"element_id":id_,"class_name":wanted[id_],"stream":stream,
                                        "inflated_record_offset":start+offset,"group_marker_offset_prepared":marker,
                                        "record_header_word":word,"record_sha256":sha(record),"record_bytes_hex":record.hex(),
                                        "body_sha256":sha(body),"body_bytes":len(body),"stored_stream_sha256":raw_digest})
                    offset=end_+4;rows+=1;sizes+=n
                if rows!=cnt or sizes!=bs:raise ValueError("Site group declared count/body size mismatch")
        elif active is not None:raise ValueError("Site continuation interrupted")
        base+=len(data)
    if active is not None or not members:raise ValueError("Site incomplete native group inventory")
    return records,{"stored_stream_sha256":raw_digest,"crc_verified_members":members,"inflated_bytes":base}


def _body(row):
    raw=bytes.fromhex(row["record_bytes_hex"]);body=raw[16:-4]
    if sha(raw)!=row["record_sha256"] or sha(body)!=row["body_sha256"]:raise ValueError("Site record digest mismatch")
    return body


def _field(row,body,offset,size):
    span=body[offset:offset+size]
    if len(span)!=size:raise ValueError("Site field truncated")
    return {"element_id":row["element_id"],"stream":row["stream"],"inflated_offset":row["inflated_record_offset"]+16+offset,
            "body_offset":offset,"bytes_hex":span.hex(),"sha256":sha(span)}


def _rotation(m):
    if not all(math.isfinite(x) for row in m for x in row):return False
    for i in range(3):
        for j in range(3):
            if abs(sum(m[i][k]*m[j][k] for k in range(3))-(1 if i==j else 0))>1e-9:return False
    det=m[0][0]*(m[1][1]*m[2][2]-m[1][2]*m[2][1])-m[0][1]*(m[1][0]*m[2][2]-m[1][2]*m[2][0])+m[0][2]*(m[1][0]*m[2][1]-m[1][1]*m[2][0])
    return abs(det-1)<=1e-9


def decode_active_site(records,wanted,version=2024):
    if version not in SITE_LAYOUTS:raise ValueError("Unsupported native site release")
    _,_,_,matrix_tag,angle_tag,extra_angle_bytes=SITE_LAYOUTS[version]
    matrix_marks=(MATRIX_MARKS[0],bytes.fromhex("01000000ffffffff")+struct.pack("<H",matrix_tag))
    angle_mark=b"\xff"*4+struct.pack("<H",angle_tag)+b"\xff"*16
    by_id=collections.defaultdict(list)
    for row in records:by_id[row["element_id"]].append(row)
    if set(by_id)!=set(wanted):raise ValueError("Native saved site record coverage incomplete")
    def current(id_):
        copies=by_id[id_]
        if len({r["body_sha256"] for r in copies})!=1:raise ValueError("Native site copies disagree; current revision unproven")
        return copies[0],_body(copies[0])
    trackers=[i for i,c in wanted.items() if c=="ActiveGeoLocationTrackingElement"]
    if len(trackers)!=1:raise ValueError("Unique active site tracker required")
    tr,t=current(trackers[0])
    # Measured 2024 tracker root and final two schema ElementIds.
    if len(t)!=121 or struct.unpack_from("<Q",t,38)[0]!=trackers[0] or t[102:105]!=b"\x00"*3:
        raise ValueError("Unsupported active site tracker layout")
    active,project=struct.unpack_from("<QQ",t,105)
    if wanted.get(active)!="GeoLocation" or wanted.get(project)!="GeoLocation":raise ValueError("Native site tracker reference unresolved")
    loc,b=current(active)
    if not any(struct.unpack_from("<Q",b,k)[0]==active for k in (40,42) if len(b)>=k+8):
        raise ValueError("Site location root self ID mismatch")
    candidates=[]
    for marker in matrix_marks:
        pos=0
        while (hit:=b.find(marker,pos))>=0:
            pos=hit+len(marker);off=pos
            if off+104>len(b):continue
            v=struct.unpack_from("<12d",b,off);m=[list(v[k:k+3]) for k in (0,3,6)]
            origin=list(v[9:]);sid=struct.unpack_from("<Q",b,off+96)[0]
            if wanted.get(sid)=="GeoSite" and _rotation(m) and all(math.isfinite(x) for x in origin):
                candidates.append((off,m,origin,sid))
    if len(candidates)!=1:raise ValueError("Native InstanceInfo transform absent or ambiguous")
    off,m,origin,sid=candidates[0]
    gs,g=current(sid)
    if not any(struct.unpack_from("<Q",g,k)[0]==sid for k in (38,40) if len(g)>=k+8):raise ValueError("GeoSite root self ID mismatch")
    hit=g.find(angle_mark)
    if hit<0 or g.find(angle_mark,hit+1)>=0:raise ValueError("GeoSite angle field absent or ambiguous")
    prefix_end=hit+len(angle_mark)
    if version==2027:
        # The source has either the observed null-pointer frame or the exact
        # present-object tag. Do not pick an offset by numeric plausibility.
        if g[prefix_end:prefix_end+4]==b"\0"*4:
            extra_angle_bytes=4
        elif g[prefix_end:prefix_end+6]==b"\xff"*4+b"\x57\x06":
            extra_angle_bytes=6
        else:raise ValueError("Unqualified 2027 GeoSite angle prefix")
    angle_off=prefix_end+extra_angle_bytes;lat,lon=struct.unpack_from("<dd",g,angle_off)
    if not (math.isfinite(lat) and math.isfinite(lon) and abs(lat)<=math.pi/2 and abs(lon)<=math.pi):raise ValueError("Native site angle outside bounds")
    shared_origin=[-sum(m[k][i]*origin[k] for k in range(3)) for i in range(3)]
    return {"use":USE,"tracker_element_id":trackers[0],"active_geo_location_id":active,"project_geo_location_id":project,
            "geo_site_id":sid,"shared_to_internal_matrix":m,"shared_to_internal_origin_feet":origin,
            "internal_origin_in_shared_feet":shared_origin,"internal_x_axis_turn_degrees":math.degrees(math.atan2(m[0][1],m[0][0])),
            "latitude_radians":lat,"longitude_radians":lon,"latitude_degrees":math.degrees(lat),"longitude_degrees":math.degrees(lon),
            "source_fields":{"tracker_ids":_field(tr,t,105,16),"transform_and_symbol":_field(loc,b,off,104),
                             "site_angles":_field(gs,g,angle_off,16)},
            "source_layout_revit_year":version,"site_angle_prefix_observation":_field(gs,g,hit,len(angle_mark)+extra_angle_bytes),
            "can_govern_absolute_placement":False}


def capture_site_source(reader,saved_rows):
    if reader.version not in SITE_LAYOUTS:return None
    wanted={r["id"]:r["class_name"] for r in saved_rows if r.get("class_name") in TAGS}
    if not wanted:return {"use":USE,"records":[],"status":"NO_MEASURED_SITE_RECORDS"}
    if len(wanted)>MAX_SITE_ROWS:raise ValueError("Native site record inventory budget")
    records=[];receipts={};total=0
    for stream in sorted(reader.stream_names()):
        if not stream.startswith("Partitions/") or not stream[11:].isdigit():continue
        rows,info=read_site_record_groups(reader.read_stream(stream),stream,wanted,reader.version)
        records.extend(rows);receipts[stream]=info;total+=info["inflated_bytes"]
        if len(records)>MAX_SITE_ROWS or total>1024*1024*1024:raise ValueError("Aggregate site source budget")
    result={"use":USE,"records":records,"record_count":len(records),"stream_receipts":receipts,"saved_site_ids":sorted(wanted)}
    try:
        result.update({"status":"NATIVE_SOURCE_FRAME_REVIEW_ONLY","site":decode_active_site(records,wanted,reader.version)})
    except (ValueError,struct.error) as exc:
        result.update({"status":"HOLD","hold":str(exc)})
    return result
