"""Literal native ISFF V7 reference-file attachment fields.

Decode source metadata only. Attachment paths are untrusted opaque strings:
never resolve, canonicalize, open, follow, or combine external geometry.
The type/level identities are documented by Bentley's public element-family
list; field layout is the published V7 ISFF reference attachment layout
independently checked against original source records. No V8 assumptions.
"""
from __future__ import annotations
import hashlib
import math
import struct

SCHEMA="dgn-v7-reference-source/v1"
FAMILIES={(5,9),(66,5)}
MIN_BYTES=494
MAX_CLIP=8192

def capture_reference(raw,index,offset,element_type,level,deleted=False,words_to_follow=None):
    if (element_type,level) not in FAMILIES:return None
    b=bytes(raw)
    result={"schema":SCHEMA,"record_index":index,"record_offset":offset,
            "record_length":len(b),"element_type":element_type,"level":level,
            "record_sha256":hashlib.sha256(b).hexdigest(),"deleted":bool(deleted),
            "use":"SOURCE_REVIEW_ONLY","dependency_status":"NOT_RESOLVED_OR_OPENED",
            "can_govern_measurement":False}
    if deleted:return {**result,"status":"DELETED_SOURCE_REVIEW_ONLY"}
    try:
        if (len(b)<MIN_BYTES or len(b)%2 or (b[1]&127,b[0]&63)!=(element_type,level) or bool(b[1]&128)!=bool(deleted)
            or (struct.unpack_from("<H",b,2)[0]+2)*2!=len(b)
            or (words_to_follow is not None and (words_to_follow+2)*2!=len(b))):
            raise ValueError("V7_REFERENCE_FRAMING_OR_FIXED_FIELDS_INVALID")
        spans={}
        def span(name,start,size):
            if size<0 or start<0 or start+size>len(b):raise ValueError("V7_REFERENCE_FIELD_BOUNDS")
            spans[name]=[offset+start,offset+start+size]
            return b[start:start+size]
        def short(name,at):
            return struct.unpack("<H",span(name,at,2))[0]
        def native_i32(q):
            # ISFF high 16-bit word first, each word little-endian.
            return int.from_bytes(q[2:4]+q[:2],"little",signed=True)
        def i32(name,at):return native_i32(span(name,at,4))
        def ints(name,at,count):
            data=span(name,at,count*4)
            return [native_i32(data[i:i+4]) for i in range(0,len(data),4)]
        def vax_d(q):
            h,w1,w2,w3=struct.unpack("<4H",q)
            exp=(h>>7)&0xff
            fraction=((h&0x7f)<<48)|(w1<<32)|(w2<<16)|w3
            if exp==0:
                if h&0x8000:raise ValueError("V7_REFERENCE_RESERVED_VAX_FLOAT")
                return 0.0
            v=math.ldexp(float((1<<55)|fraction),exp-184)
            return -v if h&0x8000 else v
        def real(name,at):return vax_d(span(name,at,8))
        def reals(name,at,count):
            data=span(name,at,count*8)
            return [vax_d(data[i:i+8]) for i in range(0,len(data),8)]
        text_meta={};text_holds=[]
        def text(name,count_at,text_at,limit):
            n=short(name+"_byte_count",count_at)
            if n>limit:raise ValueError("V7_REFERENCE_TEXT_LENGTH_INVALID")
            data=span(name+"_source_bytes",text_at,n)
            text_meta[name]={"declared_byte_count":n,"raw_hex":data.hex()}
            if b'\0' in data:
                text_holds.append(name+"_EMBEDDED_NUL_REVIEW");return None
            try:return data.decode("ascii","strict")
            except UnicodeDecodeError:
                text_holds.append(name+"_SOURCE_CODEPAGE_UNKNOWN");return None
        fields={}
        fields["file"]=text("file",36,38,65)
        fields["logical_name"]=text("logical_name",292,294,22)
        fields["description"]=text("description",316,318,42)
        fields["file_number"]=span("file_number",103,1)[0]
        fields["conversion"]=real("conversion",272)
        fields["reference_origin_uor"]=ints("reference_origin_uor",188,3)
        fields["master_origin_uor"]=ints("master_origin_uor",280,3)
        fields["matrix_raw"]=reals("matrix_raw",200,9)
        fields["z_delta_uor"]=i32("z_delta_uor",488)
        count=short("clip_count",492)
        if count>MAX_CLIP or MIN_BYTES+count*8>len(b):raise ValueError("V7_REFERENCE_CLIP_COUNT_INVALID")
        pts=ints("clip_polygon_uor",MIN_BYTES,count*2)
        fields["clip_polygon_uor"]=[pts[j:j+2] for j in range(0,len(pts),2)]
        fields["clip_count"]=count
        fields["builder_options"]=short("builder_options",104)
        fields["display_options"]=short("display_options",106)
        fields["display_words"]=list(struct.unpack("<8H",span("display_words",108,16)))
        group_words=list(struct.unpack("<32H",span("level_groups",124,64)))
        fields["level_groups"]=[group_words[i:i+4] for i in range(0,32,4)]
        fields["level_symbology_mask"]=short("level_symbology_mask",360)
        if fields["file_number"]==0 or not text_meta["file"]["declared_byte_count"]:
            text_holds.append("V7_REFERENCE_FILE_IDENTITY_INCOMPLETE")
        return {**result,"status":"PARTIAL_SOURCE_HOLD" if text_holds else "SOURCE_V7_REFERENCE_REVIEW_ONLY",
                "encoded_text":text_meta,"fields":fields,"field_source_spans":spans,
                "holds":text_holds,"field_scope":"Authored literal file identity/options, raw UOR and VAX transform/clip. No effective display, reference loading, path normalization, model composition or measurement."}
    except (ValueError,struct.error,OverflowError,TypeError) as exc:
        return {**result,"status":"SOURCE_V7_REFERENCE_LAYOUT_HELD","reason":str(exc)[:160]}

def observe_record(record):
    return capture_reference(record.raw_view,record.index,record.offset,record.element_type,record.level,record.deleted,record.words_to_follow)

def needs_reference_backfill(info):
    """One source-version backfill for V7 only; an attempted hold is durable."""
    native=info.get("native_ezdgn") or {}
    fmt=native.get("format") or {}
    return bool(info.get("dgn_status")=="read_only" and fmt.get("kind")=="V7" and
                "v7_reference_source_status_counts" not in info)
