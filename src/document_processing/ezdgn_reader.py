"""Bounded, read-only native DGN reader backed by MIT ezdgn."""
from __future__ import annotations

import hashlib
import importlib.metadata
from collections import Counter
from dataclasses import asdict, is_dataclass, fields
from enum import Enum
import json
import math
import re
import struct
from pathlib import Path
from typing import Any


def _json_native(value):
    """Preserve decoded native data including binary values; never guess."""
    if isinstance(value,Enum):
        return {"enum":type(value).__name__,"name":value.name,"value":_json_native(value.value)}
    if is_dataclass(value) and not isinstance(value,type):
        return {f.name:_json_native(getattr(value,f.name)) for f in fields(value)}
    if isinstance(value,(bytes,bytearray,memoryview)):
        return {"encoding":"hex","data":bytes(value).hex()}
    if isinstance(value,(list,tuple)):
        return [_json_native(v) for v in value]
    if isinstance(value,dict):
        if not all(isinstance(k,str) for k in value):
            return {"key_value_pairs":[[_json_native(k),_json_native(v)] for k,v in value.items()]}
        return {k:_json_native(v) for k,v in value.items()}
    if isinstance(value,float) and not math.isfinite(value):
        return {"nonfinite_float":repr(value)}
    if value is None or isinstance(value,(str,int,float,bool)):
        return value
    raise TypeError("Unsupported decoded DGN field: "+type(value).__name__)


# Public vendor element-type list identifies the record family, not its payload.
# https://bentleysystems.service-now.com/community?id=kb_article&sysparm_article=KB0055168
_DOCUMENTED_V8_FAMILY={7:"TEXT_NODE",33:"DIMENSION",39:"DGNSTORE_COMPONENT",66:"APPLICATION_ELEMENT",37:"TAG_VALUE",
                       95:"TABLE_ENTRY",96:"TABLE_HEADER",97:"VIEW_GROUP",98:"VIEW",99:"LEVEL_MASK",
                       100:"REFERENCE_ATTACHMENT",106:"GRAPHICAL_EXTENDED",107:"NON_GRAPHICAL_EXTENDED",
                       108:"REFERENCE_OVERRIDE"}


def _raw_locator(raw):
    return (raw.stream_path,raw.inflated_offset,raw.index)


def _raw_id(raw):
    return f"{raw.stream_path}:{raw.inflated_offset}:{raw.index}"


def _dimension_marker_observations(raw):
    """Escaped printable byte observations, NOT a decoded dimension field.

    ezdgn 0.3.2 FORMAT_NOTES documents ff fe 01 00 for escaped text
    elements. On this otherwise undecoded type-33 record retain only exact
    bounded, NUL-terminated printable ASCII following that marker in primary
    bytes. No inferred measured value, typography, field or layout mapping.
    """
    if raw.element_type!=33:return []
    data=raw.primary_bytes;out=[]
    for match in re.finditer(re.escape(b'\xff\xfe\x01\x00'),data):
        start=match.end();end=data.find(b'\x00',start,min(len(data),start+256))
        if end<0:continue
        payload=data[start:end]
        if not payload or not all(32<=c<127 for c in payload):continue
        out.append({"marker_offset_bytes":match.start(),"literal_offset_bytes":start,
                    "literal_end_exclusive_bytes":end,"literal_ascii":payload.decode('ascii'),
                    "literal_hex":payload.hex(),"status":"RAW_ESCAPED_TEXT_OBSERVATION_ONLY"})
        if len(out)>=128:raise ValueError("DGN dimension marker observation budget exceeded")
    return out


def _linear_dimension_source_observation(entity, metadata):
    """Bounded 2D type-1 source-geometry candidate, never displayed text.

    Observed layout verified on two FHWA publisher drawings with several
    element scales; offsets remain empirical, not a documented full schema.
    A printed dimension can override the projected geometric value.
    """
    raw=entity.raw
    b=raw.primary_bytes
    hold={"status":"LINEAR_LAYOUT_UNQUALIFIED_REVIEW_ONLY","can_govern_measurement":False}
    if metadata.dimension!=2 or len(b)<0x130 or b[0x85]!=1:return hold
    count=b[0x87]
    attr=struct.unpack_from("<I",raw.raw_bytes,8)[0]*2
    if attr!=len(b) or attr>len(raw.raw_bytes) or count<2 or 0x130+(count-1)*0x30+24>attr:return hold
    factor=struct.unpack_from("<d",b,0x78)[0]
    axes=struct.unpack_from("<4d",b,0x110)
    if not (math.isfinite(factor) and 0<factor<=1e9 and all(math.isfinite(x) for x in axes)):return hold
    a,bx,c,d=axes
    if not (math.isclose(a*a+bx*bx,1,abs_tol=1e-8) and math.isclose(c*c+d*d,1,abs_tol=1e-8) and math.isclose(a*c+bx*d,0,abs_tol=1e-8)):return hold
    points=[struct.unpack_from("<3d",b,0x130+i*0x30) for i in range(count)]
    lo,hi=entity.common.range_uor
    origin=metadata.global_origin_uor
    scale=metadata.scale
    if not (math.isfinite(scale) and scale>0 and all(math.isfinite(v) for v in origin)
            and all(math.isfinite(v) and lo[j]-2<=v<=hi[j]+2 for p in points for j,v in enumerate(p))
            and max(p[2] for p in points)-min(p[2] for p in points)<=2):return hold
    projected=[abs((q[0]-p[0])*a+(q[1]-p[1])*bx)*scale for p,q in zip(points,points[1:])]
    scaled=[v*factor for v in projected]
    if not all(math.isfinite(v) and v>0 for v in scaled):return hold
    markers=_dimension_marker_observations(raw)
    return {"status":"LINEAR_GEOMETRY_CANDIDATE_REVIEW_ONLY","can_govern_measurement":False,
            "display_value_status":"NOT_DECODED_REVIEW_ONLY","model_master_unit":metadata.master_unit,
            "model_scale":scale,"model_origin_uor":origin,"candidate_factor":factor,
            "candidate_factor_offset_bytes":0x78,"candidate_axes":axes,"candidate_axes_offset_bytes":0x110,
            "point_byte_offsets":[0x130+i*0x30 for i in range(count)],"points_uor":points,
            "points_master":[tuple((v-origin[j])*scale for j,v in enumerate(p)) for p in points],
            "unscaled_projected_master":projected,"scaled_projected_master_candidate":scaled,
            "potential_text_override_observations":[m for m in markers if m["literal_ascii"] not in ("(typ.)","* clear")],
            "warning":"Empirical type-1 geometry/scale candidate; text override, working units, style and printed rounding may differ. Never treat as authored dimension."}


def _linear_3d_dimension_source_observation(entity, metadata):
    """Exact byte-span observations for a bounded empirical V8 type-1 layout.

    Native 3D NCDOT source records exhibit the same two 48-byte point frames
    observed in 2D, but not the verified 2D axis matrix. Retain their raw
    triples and frame bytes only; neither the points' roles nor 3D rotation,
    units of the factor, displayed dimension or override semantics are proven.
    """
    hold={"status":"LINEAR_3D_LAYOUT_UNQUALIFIED_REVIEW_ONLY","can_govern_measurement":False}
    raw=entity.raw
    b=raw.primary_bytes
    if raw.element_type!=33 or metadata.dimension!=3 or len(b)<0x178 or b[0x85]!=1 or b[0x87]!=2:return hold
    if len(raw.raw_bytes)<12:return hold
    attr=struct.unpack_from("<I",raw.raw_bytes,8)[0]*2
    if attr!=len(b) or attr>len(raw.raw_bytes):return hold
    factor=struct.unpack_from("<d",b,0x78)[0]
    frame=struct.unpack_from("<4d",b,0x110)
    offsets=[0x130,0x160]
    points=[struct.unpack_from("<3d",b,i) for i in offsets]
    lo,hi=entity.common.range_uor
    if not (math.isfinite(factor) and 0<factor<=1e9 and all(math.isfinite(v) for v in frame)
            and math.isclose(sum(v*v for v in frame),1,abs_tol=1e-8)
            and all(math.isfinite(v) and lo[j]-2<=v<=hi[j]+2 for point in points for j,v in enumerate(point))
            and points[0]!=points[1]):return hold
    spans=[(0x78,0x80),(0x110,0x130),(0x130,0x148),(0x160,0x178)]
    return {"status":"LINEAR_3D_RAW_FRAME_REVIEW_ONLY","can_govern_measurement":False,
            "display_value_status":"NOT_DECODED_REVIEW_ONLY","point_roles_status":"UNQUALIFIED",
            "frame_interpretation_status":"UNQUALIFIED","factor_interpretation_status":"UNQUALIFIED",
            "source_byte_spans":[{"start":i,"end_exclusive":j,"hex":b[i:j].hex()} for i,j in spans],
            "raw_factor":factor,"raw_frame_values":frame,"raw_point_triples":points,
            "model_master_unit":metadata.master_unit,"model_scale":metadata.scale,
            "model_origin_uor":metadata.global_origin_uor,
            "warning":"Exact raw 3D subtype-1 candidate fields only. No projected, displayed or engineering dimension is established."}


def _angular_dimension_source_observation(entity, metadata):
    """Native type-5 2D angular geometry; empirical, not displayed text.

    Safe Software's published MicroStation example includes the reflex 270
    degree dimension. Ordered rays preserve the reflex sweep, unlike acos.
    Only the proven right-handed orthonormal layout is admitted.
    """
    raw=entity.raw
    b=raw.primary_bytes
    hold={"status":"ANGULAR_LAYOUT_UNQUALIFIED_REVIEW_ONLY","can_govern_measurement":False}
    if raw.element_type!=33 or metadata.dimension!=2 or len(b)<0x1a8 or b[0x85]!=5 or b[0x87]!=3:return hold
    attr=struct.unpack_from("<I",raw.raw_bytes,8)[0]*2
    if attr!=len(b) or attr>len(raw.raw_bytes):return hold
    factor=struct.unpack_from("<d",b,0x78)[0]
    axes=struct.unpack_from("<4d",b,0x110)
    a,c,d,e=axes
    if not (factor==1.0 and all(math.isfinite(v) for v in axes) and math.isclose(a*a+c*c,1,abs_tol=1e-8)
            and math.isclose(d*d+e*e,1,abs_tol=1e-8) and math.isclose(a*d+c*e,0,abs_tol=1e-8)
            and math.isclose(a*e-c*d,1,abs_tol=1e-8)):return hold
    offsets=[0x130,0x160,0x190]
    points=[struct.unpack_from("<3d",b,i) for i in offsets]
    lo,hi=entity.common.range_uor
    origin=metadata.global_origin_uor
    scale=metadata.scale
    if not (math.isfinite(scale) and scale>0 and all(math.isfinite(v) for v in origin)
            and all(math.isfinite(v) and lo[j]-2<=v<=hi[j]+2 for p in points for j,v in enumerate(p))
            and max(p[2] for p in points)-min(p[2] for p in points)<=2):return hold
    center,start,end=points
    u=(start[0]-center[0],start[1]-center[1])
    v=(end[0]-center[0],end[1]-center[1])
    if math.hypot(*u)<=2 or math.hypot(*v)<=2:return hold
    # Normalize before the determinant so exceptionally large coordinates do not overflow.
    u=tuple(q/math.hypot(*u) for q in u);v=tuple(q/math.hypot(*v) for q in v)
    sweep=math.degrees(math.atan2(u[0]*v[1]-u[1]*v[0],u[0]*v[0]+u[1]*v[1]))%360
    if not math.isfinite(sweep) or min(sweep,360-sweep)<1e-8:return hold
    return {"status":"ANGULAR_GEOMETRY_CANDIDATE_REVIEW_ONLY","can_govern_measurement":False,
            "display_value_status":"NOT_DECODED_REVIEW_ONLY","candidate_sweep_degrees":sweep,
            "point_byte_offsets":offsets,"points_uor":points,"point_roles_candidate":["vertex","start_ray","end_ray"],
            "points_master":[tuple((v-origin[j])*scale for j,v in enumerate(p)) for p in points],
            "candidate_axes":axes,"candidate_axes_offset_bytes":0x110,
            "candidate_factor":factor,"candidate_factor_offset_bytes":0x78,
            "model_master_unit":metadata.master_unit,"model_scale":scale,"model_origin_uor":origin,
            "potential_text_override_observations":_dimension_marker_observations(raw),
            "warning":"Empirical type-5 ordered rays; display style/text override remains unqualified. Never treat as authored dimension."}


def _dimension_source_observation(entity, metadata):
    """Source note-leader points only; never a generated dimension value.

    Byte-layout observations adapted from cadkit 0.5.8, note_dimension in
    crates/cadkit-dgn/src/native/decode_v8.rs (MIT, Copyright 2026 TNYCL).
    See THIRD_PARTY_NOTICES.md. Geometry stays in local model master units.
    """
    raw=entity.raw
    out={"display_value_status":"NOT_DECODED_REVIEW_ONLY",
         "escaped_marker_observations":_dimension_marker_observations(raw)}
    b=raw.primary_bytes
    if len(b)<=0x87:return out
    out["dimension_subtype_byte"]=b[0x85]
    if b[0x85]==1:
        if metadata.dimension==3:
            out["linear_3d_source_observation"]=_linear_3d_dimension_source_observation(entity,metadata)
        else:
            out["linear_geometry_observation"]=_linear_dimension_source_observation(entity,metadata)
        return out
    if b[0x85]==5:
        out["angular_geometry_observation"]=_angular_dimension_source_observation(entity,metadata)
        return out
    if b[0x85]!=53:return out
    count=b[0x87]
    attr=struct.unpack_from("<I",raw.raw_bytes,8)[0]*2
    if attr!=len(b) or attr>len(raw.raw_bytes) or count<2 or 0x130+(count-1)*0x30+24>attr:
        out["note_point_status"]="INVALID_POINT_FRAMING_REVIEW_ONLY";return out
    points=[struct.unpack_from("<3d",b,0x130+i*0x30) for i in range(count)]
    origin=metadata.global_origin_uor
    scale=metadata.scale
    lo,hi=entity.common.range_uor
    if not (math.isfinite(scale) and scale>0 and all(math.isfinite(v) for v in origin)
            and all(math.isfinite(v) and lo[j]-2<=v<=hi[j]+2 for point in points for j,v in enumerate(point))):
        out["note_point_status"]="NONFINITE_OR_OUTSIDE_SOURCE_RANGE_REVIEW_ONLY";return out
    out.update({"note_point_status":"SOURCE_NOTE_POINTS_REVIEW_ONLY","note_points_uor":points,
                "note_points_master":[tuple((v-origin[j])*scale for j,v in enumerate(point)) for point in points],
                "note_point_byte_offsets":[0x130+i*0x30 for i in range(count)],
                "model_master_unit":metadata.master_unit,"model_scale":scale,"model_origin_uor":origin,
                "can_govern_measurement":False})
    return out


def _source_ascii(data):
    if all(32<=v<=126 for v in data):
        return data.decode("ascii")
    raise ValueError("TAG_TEXT_ENCODING_UNQUALIFIED")


def _tag_typed_value(value_type, payload):
    # Bounded source-only subset. Unknown encodings remain raw, never defaults.
    if value_type==1 and payload.endswith(b"\0"):
        return _source_ascii(payload[:-1])
    if value_type==3 and len(payload)==4:
        return struct.unpack("<i",payload)[0]
    if value_type==4 and len(payload)==8:
        value=struct.unpack("<d",payload)[0]
        if math.isfinite(value):return value
    raise ValueError("TAG_VALUE_TYPE_OR_ENCODING_UNQUALIFIED")


def _v8_tag_set(raw):
    """Bounded type-39 definition source spans, not arbitrary type-39 payloads.

    Layout evidence adapted from cadkit 0.5.8 decode_v8.rs / linkage.rs (MIT).
    Only observed ASCII and exact typed spans are promoted to source review.
    """
    b=raw.primary_bytes
    if raw.element_type!=39 or len(b)<60 or b[40:44]!=b"teSt":return None
    out={"status":"TAG_SET_HELD","can_govern_quantity":False}
    try:
        end=60+struct.unpack_from("<I",b,52)[0]
        if end>len(b) or end<=60:raise ValueError("TAG_SET_LENGTH_INVALID")
        def cstr(i):
            j=b.find(b"\0",i,end)
            if j<0:raise ValueError("TAG_SET_STRING_UNTERMINATED")
            return _source_ascii(b[i:j]),j+1
        defs=[];pos=60
        while pos<end:
            start=pos;name,pos=cstr(pos)
            if pos+2>end:raise ValueError("TAG_SET_ID_TRUNCATED")
            ident=struct.unpack_from("<H",b,pos)[0];pos+=2
            prompt,pos=cstr(pos)
            if pos+7>end:raise ValueError("TAG_SET_TYPE_TRUNCATED")
            ty=struct.unpack_from("<H",b,pos)[0];flags=b[pos+2:pos+7].hex();pos+=7
            begin=pos
            if ty==1:_,pos=cstr(pos)
            elif ty in (3,4):pos+=4 if ty==3 else 8
            else:raise ValueError("TAG_SET_DEFAULT_TYPE_UNQUALIFIED")
            if pos>end or not name or len(defs)>=4096:raise ValueError("TAG_SET_DEFAULT_TRUNCATED")
            defs.append({"tag_index":ident,"name":name,"prompt":prompt,"type":ty,"default":_tag_typed_value(ty,b[begin:pos]),"flags_hex":flags,"source_span":[start,pos],"default_span":[begin,pos]})
        if len({x["tag_index"] for x in defs})!=len(defs):raise ValueError("TAG_SET_DUPLICATE_INDEX")
        attrs=raw.attribute_bytes;at=0;names=[]
        while at+4<=len(attrs):
            words,kind=struct.unpack_from("<HH",attrs,at)
            if words==kind==0:break
            size=2*((words&255)+1)
            if size<4 or at+size>len(attrs):raise ValueError("TAG_SET_LINKAGE_FRAMING")
            link=attrs[at:at+size]
            if kind==0x56d2 and len(link)>=12 and struct.unpack_from("<I",link,4)[0]==1:
                n=struct.unpack_from("<I",link,8)[0]
                if not 0<n<=len(link)-12:raise ValueError("TAG_SET_NAME_LENGTH")
                raw_name=link[12:12+n];start=len(b)+at+12
                if raw_name.startswith(b"\xff\xfe\x01\x00"):
                    literal_end=n-1 if raw_name.endswith(b"\0") else n
                    names.append((_source_ascii(raw_name[4:literal_end]),[start+4,start+literal_end],[start,start+n],"ESCAPED_ASCII_MARKER"))
                else:names.append((_source_ascii(raw_name),[start,start+n],[start,start+n],"PLAIN_ASCII"))
            at+=size
        if len(names)!=1:raise ValueError("TAG_SET_NAME_AMBIGUOUS")
        return {**out,"status":"SOURCE_TAG_SET_REVIEW_ONLY","set_element_id":raw.element_id,"name":names[0][0],"name_source_span":names[0][1],"name_raw_span":names[0][2],"name_encoding":names[0][3],"definitions":defs}
    except (ValueError,struct.error) as exc:return {**out,"reason":str(exc)}


def _v8_tag_value(entity, sets, target_ids):
    raw=entity.raw;b=raw.primary_bytes
    out={"status":"TAG_VALUE_HELD","can_govern_quantity":False}
    if raw.element_type!=37:return None
    try:
        if len(b)<0x140:raise ValueError("TAG_HEADER_TRUNCATED")
        idx,ty=struct.unpack_from("<HH",b,0xd0);length=struct.unpack_from("<I",b,0x138)[0]
        if length>len(b)-0x140 or length>65536:raise ValueError("TAG_VALUE_LENGTH_INVALID")
        payload=b[0x140:0x140+length];value=_tag_typed_value(ty,payload)
        out.update(tag_index=idx,value_type=ty,value=value,value_source_span=[0x140,0x140+length],value_hex=payload.hex())
        dep={}
        for link in entity.linkages:
            q=link.raw_bytes
            if not link.complete or len(q)<12 or q[2:4]!=b"\xd0\x56":continue
            app=struct.unpack_from("<H",q,4)[0]
            if app not in (0x2717,0x2710):continue
            root_type=q[9];count=struct.unpack_from("<H",q,10)[0]
            off=12 if root_type==2 else 20 if root_type in (9,10) else -1
            if count!=1 or off<0 or off+8>len(q) or app in dep:raise ValueError("TAG_DEPENDENCY_UNQUALIFIED")
            source_offset=len(b)+link.offset+off
            root=struct.unpack_from("<Q",q,off)[0]
            if raw.raw_bytes[source_offset:source_offset+8]!=q[off:off+8]:raise ValueError("TAG_DEPENDENCY_SPAN_MISMATCH")
            dep[app]=(root,[source_offset,source_offset+8])
        if set(dep)!={0x2717,0x2710}:raise ValueError("TAG_DEPENDENCY_MISSING")
        set_id,target=dep[0x2717][0],dep[0x2710][0]
        no_target=target==2**64-1
        out.update(set_element_id=set_id,target_element_id=None if no_target else target,target_root_raw=target,
                   source_tag_element_id=entity.common.element_id,set_id_source_span=dep[0x2717][1],target_id_source_span=dep[0x2710][1])
        choices=sets.get(set_id,[])
        if len(choices)!=1 or (not no_target and target_ids.get(target,0)!=1):raise ValueError("TAG_REFERENCE_UNRESOLVED")
        definition=choices[0]
        candidates=[x for x in definition["definitions"] if x["tag_index"]==idx and x["type"]==ty]
        if len(candidates)!=1:raise ValueError("TAG_DEFINITION_UNRESOLVED")
        return {**out,"status":"SOURCE_TAG_VALUE_TARGET_SENTINEL_REVIEW_ONLY" if no_target else "SOURCE_TAG_VALUE_REVIEW_ONLY","set_name":definition["name"],"tag_name":candidates[0]["name"],"definition_record_id":definition["record_id"]}
    except (ValueError,struct.error) as exc:return {**out,"reason":str(exc)}


def _v8_spline_source_observations(model):
    """Native type-26/28 scalar arrays, linked to a qualified type-27 header.

    Layout: cadkit 0.5.8 decode_v8.rs scalars/bspline_header (MIT).
    These component records have a 32-byte prefix, not a graphical display
    header; apparent range/style fields from the generic decoder are invalid.
    Retain actual doubles, not an interpolated curve or invented end knots.
    """
    out={}; ambiguous=set(); elements=model.elements
    for i,parent in enumerate(elements):
        raw=parent.raw; b=raw.primary_bytes
        if raw.element_type!=27 or raw.role not in ("header","header_component") or len(b)<120:continue
        count=struct.unpack_from("<I",b,0x68)[0]
        poles,knots=struct.unpack_from("<II",b,0x70)
        if count!=2 or not 0<poles<=100000 or knots>100000:continue
        children=elements[i+1:i+1+count]
        types=tuple(q.raw.element_type for q in children)
        if types not in ((26,21),(21,28)) or any(q.raw.role!="component" for q in children):continue
        if tuple(q.raw.index for q in children)!=(raw.index+1,raw.index+2):continue
        pole=children[types.index(21)]
        if len(pole.data.vertices)!=poles:continue
        child=children[0 if types[0]==26 else 1]; cr=child.raw; cb=cr.primary_bytes
        expected=knots if cr.element_type==26 else poles
        if not 0<expected<=100000 or len(cb)!=32+8*expected or cb!=cr.raw_bytes:continue
        if struct.unpack_from("<I",cb,8)[0]*2!=len(cb):continue
        values=list(struct.unpack_from("<"+"d"*expected,cb,32))
        if not all(math.isfinite(v) for v in values):continue
        if cr.element_type==26 and any(a>b for a,b in zip(values,values[1:])):continue
        if cr.element_type==28 and any(v<=0 for v in values):continue
        key=_raw_locator(cr)
        if key in out:ambiguous.add(key);continue
        out[key]={"status":"SOURCE_BSPLINE_SCALARS_REVIEW_ONLY","can_govern_measurement":False,
                  "scalar_kind":"KNOTS" if cr.element_type==26 else "WEIGHTS",
                  "values":values,"scalar_count":expected,"value_source_span":[32,len(cb)],
                  "parent_native_record_id":f"{model.metadata.storage_path}:{raw.index}",
                  "parent_element_id":parent.common.element_id,"parent_count_source_span":[0x68,0x6c],
                  "parent_poles_knots_source_span":[0x70,0x78],"parent_declared_poles":poles,
                  "parent_declared_knots":knots,"pole_native_record_id":f"{model.metadata.storage_path}:{pole.raw.index}",
                  "generic_component_display_header_status":"NOT_APPLICABLE_SCALAR_PAYLOAD",
                  "warning":"Source scalar array only; no completed knot vector, curve reconstruction or takeoff authority."}
    return {k:v for k,v in out.items() if k not in ambiguous}


def _v8_level_entry(raw, decoded=None):
    """Source V8 named level table, not computed visibility/appearance.

    The pinned ezdgn 0.3.2 V8Level exposes id, user-visible number, name and
    raw ByLevel symbology; cadkit 0.5.8 documents the 240-byte entry layout
    and string linkage IDs 1/2 (name/description). Read literal source spans
    and compare the existing parser instead of substituting a default level.
    """
    b=raw.primary_bytes
    if raw.element_type!=95 or len(b)<16 or struct.unpack_from("<I",b,12)[0]!=1:
        return None
    out={"status":"SOURCE_LEVEL_ENTRY_HELD","can_govern_visibility":False,
         "can_govern_measurement":False,"table_number_span":[12,16]}
    # Preserve an identifiable source ID even when its layout is held;
    # it must block a duplicate valid entry from becoming authoritative.
    if len(b)>=0x24:out["level_id"]=struct.unpack_from("<I",b,0x20)[0]
    try:
        full=raw.raw_bytes
        if len(b) not in (104,240) or len(full)<len(b) or struct.unpack_from("<I",full,8)[0]*2!=len(b):
            raise ValueError("LEVEL_ENTRY_LAYOUT_UNQUALIFIED")
        values={"level_id":struct.unpack_from("<I",b,0x20)[0],
                "level_number":struct.unpack_from("<I",b,0x5c)[0],
                "parent_id_raw":struct.unpack_from("<I",b,0x24)[0],
                "flags_raw":struct.unpack_from("<I",b,0x28)[0]}
        spans={"level_id":[0x20,0x24],"level_number":[0x5c,0x60],
               "parent_id_raw":[0x24,0x28],"flags_raw":[0x28,0x2c]}
        # The 104-byte layout has independently verified identity fields,
        # but documented evidence does NOT locate its level symbology.
        if len(b)==240:
            values.update(line_style_raw=struct.unpack_from("<i",b,0x40)[0],
                          line_weight_raw=struct.unpack_from("<I",b,0x44)[0],
                          color_index_raw=struct.unpack_from("<I",b,0x48)[0])
            spans.update(line_style_raw=[0x40,0x44],line_weight_raw=[0x44,0x48],color_index_raw=[0x48,0x4c])
            out["symbology_status"]="SOURCE_LEVEL_SYMBOLOGY_RAW_REVIEW_ONLY"
        else:out["symbology_status"]="SOURCE_LEVEL_SYMBOLOGY_LAYOUT_HELD"
        out.update(values,field_spans=spans,level_primary_bytes=len(b))
        pos=len(b);strings={}
        while pos<len(full):
            if len(full)-pos<4:raise ValueError("LEVEL_ATTRIBUTE_HEADER_TRUNCATED")
            header,signature=struct.unpack_from("<HH",full,pos)
            length=2*((header&255)+1)
            if length<4 or pos+length>len(full):raise ValueError("LEVEL_ATTRIBUTE_FRAME_INVALID")
            if signature==0x56d2:
                if length<12:raise ValueError("LEVEL_STRING_HEADER_TRUNCATED")
                field,n=struct.unpack_from("<II",full,pos+4)
                if n>512 or 12+n>length or pos+12+n>len(full):
                    raise ValueError("LEVEL_STRING_LENGTH_INVALID")
                if field in (1,2):
                    if field in strings:raise ValueError("LEVEL_STRING_AMBIGUOUS")
                    payload=full[pos+12:pos+12+n]
                    if payload.startswith(b"\xff\xfd"):
                        text=payload[2:].decode("utf-16le","strict").rstrip("\0")
                    elif payload.startswith(b"\xff\xfe\x01\x00"):
                        text=payload[4:].decode("ascii","strict").rstrip("\0")
                    elif payload.startswith(b"\xff\xfe"):
                        raise ValueError("LEVEL_STRING_CODEPAGE_UNQUALIFIED")
                    else:text=payload.decode("ascii","strict").rstrip("\0")
                    if (field==1 and not text) or any(ord(c)<32 for c in text):
                        raise ValueError("LEVEL_STRING_CONTROL_OR_EMPTY")
                    strings[field]=(text,payload.hex(),[pos+12,pos+12+n])
            pos+=length
        if 1 not in strings:raise ValueError("LEVEL_NAME_LINKAGE_MISSING")
        name,hex_name,span=strings[1];desc,hex_desc,desc_span=strings.get(2,(None,None,None))
        out.update(level_name=name,name_payload_hex=hex_name,name_payload_span=span,
                    description=desc,description_payload_hex=hex_desc,description_payload_span=desc_span)
        checks=[("level_id",values["level_id"]),("number",values["level_number"]),("name",name)]
        if len(b)==240:checks.extend((("line_style",values["line_style_raw"]),("line_weight",values["line_weight_raw"]),("color_index",values["color_index_raw"])))
        if decoded is None or any(getattr(decoded,attr,None)!=val for attr,val in checks):
            raise ValueError("LEVEL_READER_SOURCE_MISMATCH")
        out["status"]="SOURCE_LEVEL_ENTRY_REVIEW_ONLY"
        return out
    except (ValueError,UnicodeError,struct.error) as exc:return {**out,"reason":str(exc)}


def _v8_element_level_binding(entity,level_entries):
    """Resolve only an exact unique source level ID; never infer inherited cell
    or default-level semantics, effective ByLevel style, visibility or facts."""
    b=entity.raw.primary_bytes
    out={"status":"SOURCE_LEVEL_BINDING_HELD","can_govern_visibility":False,
         "can_govern_measurement":False}
    if len(b)<16:return {**out,"reason":"LEVEL_REFERENCE_HEADER_TRUNCATED"}
    level_id=struct.unpack_from("<I",b,12)[0]
    out.update(source_level_id=level_id,source_level_id_span=[12,16])
    if level_id!=getattr(entity.common,"level",None) or level_id!=getattr(entity.raw,"level",None):
        return {**out,"reason":"LEVEL_REFERENCE_READER_SOURCE_MISMATCH"}
    choices=level_entries.get(level_id,[])
    if len(choices)!=1:return {**out,"reason":"LEVEL_ENTRY_UNRESOLVED_OR_AMBIGUOUS"}
    entry=choices[0]
    if entry["status"]!="SOURCE_LEVEL_ENTRY_REVIEW_ONLY":
        return {**out,"reason":"LEVEL_ENTRY_SOURCE_HELD"}
    return {**out,"status":"SOURCE_LEVEL_BINDING_REVIEW_ONLY","level_record_id":entry["record_id"],
            "level_number":entry["level_number"],"level_name":entry["level_name"]}


def _v8_font_entry(raw):
    """Type-95 global font table entry, following cadkit 0.5.8 source
    table_entry(TABLE_FONTS), no inference of font family metrics or glyphs.
    """
    b=raw.primary_bytes
    if raw.element_type!=95 or len(b)<16 or struct.unpack_from("<I",b,12)[0]!=2:
        return None
    out={"status":"SOURCE_FONT_ENTRY_HELD","can_govern_glyph_mapping":False}
    try:
        if len(b)<46:raise ValueError("FONT_ENTRY_HEADER_TRUNCATED")
        number,length=struct.unpack_from("<IH",b,40)
        if not 0<length<=512 or length%2 or 46+length>len(b):
            raise ValueError("FONT_NAME_LENGTH_INVALID")
        literal=b[46:46+length];name=literal.decode("utf-16le","strict").rstrip("\0")
        if not name or any(ord(c)<32 for c in name):raise ValueError("FONT_NAME_CONTROL_OR_EMPTY")
        return {**out,"status":"SOURCE_FONT_ENTRY_REVIEW_ONLY","font_number":number,"font_name":name,
                "font_name_bytes_hex":literal.hex(),"number_span":[40,44],"length_span":[44,46],
                "name_span":[46,46+length],"table_number_span":[12,16]}
    except (ValueError,UnicodeError,struct.error) as exc:return {**out,"reason":str(exc)}


def _v8_text_font_binding(entity,fonts):
    b=entity.raw.primary_bytes
    out={"status":"SOURCE_FONT_BINDING_HELD","can_govern_glyph_mapping":False}
    if entity.raw.element_type!=17 or len(b)<108:return {**out,"reason":"FONT_SOURCE_LAYOUT_UNQUALIFIED"}
    fid=struct.unpack_from("<I",b,104)[0]
    out.update(font_number=fid,font_number_span=[104,108])
    if fid!=getattr(entity.data,"font_id",None):return {**out,"reason":"FONT_NUMBER_READER_SOURCE_MISMATCH"}
    choices=fonts.get(fid,[])
    if len(choices)!=1:return {**out,"reason":"FONT_ENTRY_UNRESOLVED_OR_AMBIGUOUS"}
    row=choices[0]
    return {**out,"status":"SOURCE_FONT_BINDING_REVIEW_ONLY","font_name":row["font_name"],
            "font_record_id":row["record_id"]}


def _v8_text_source_layout(entity,metadata,fonts):
    """Authored type-17/text-node fields, exact offsets; no glyph/scale inference.

    Layout source: cadkit 0.5.8 decode_v8.rs text()/text_node() (MIT; existing
    third-party notice). Native ezdgn text payload and IDs cross-check framing.
    """
    raw=entity.raw
    if raw.element_type not in (7,17):return None
    b=raw.primary_bytes
    out={"status":"SOURCE_TEXT_LAYOUT_HELD","source_record_id":_raw_id(raw),
         "glyph_mapping_authority":False,"effective_text_style_authority":False,
         "fields":{}}
    def take(name,offset,fmt):
        size=struct.calcsize(fmt)
        if offset+size>len(b):raise ValueError("TEXT_LAYOUT_FIELD_TRUNCATED")
        value=struct.unpack_from(fmt,b,offset)[0]
        if isinstance(value,float) and not math.isfinite(value):raise ValueError("NONFINITE_TEXT_LAYOUT_VALUE")
        out["fields"][name]={"value":value,"byte_span":[offset,offset+size],"raw_hex":b[offset:offset+size].hex()}
        return value
    try:
        if metadata.dimension not in (2,3):raise ValueError("TEXT_SOURCE_DIMENSION_UNKNOWN")
        if raw.element_type==17:
            font=take("font_id",0x68,"<I")
            just=take("justification",0x6c,"<H")
            length=take("declared_payload_bytes",0x6e,"<H")
            wm=take("width_multiplier_raw",0x70,"<d")
            hm=take("height_multiplier_raw",0x78,"<d")
            take("stored_baseline_length_raw",0x80,"<d")
            origin_off,text_off=(0xb0,0xca) if metadata.dimension==3 else (0x98,0xaa)
            if text_off+length>len(b):raise ValueError("TEXT_PAYLOAD_OUTSIDE_PRIMARY_RECORD")
            payload=b[text_off:text_off+length]
            out["text_payload"]={"byte_span":[text_off,text_off+length],"raw_hex":payload.hex(),
                                 "reader_encoding":getattr(entity.data,"encoding",None)}
            checks=(("font_id",font),("justification",just),("width_multiplier_raw",wm),("height_multiplier_raw",hm),("text_bytes",payload))
            if any(getattr(entity.data,k,None)!=v for k,v in checks):
                raise ValueError("TEXT_LAYOUT_READER_SOURCE_MISMATCH")
            out["text_kind"]="NATIVE_TEXT_RUN"
        else:
            children=take("declared_child_count",0x68,"<I")
            node=take("node_number",0x6c,"<I")
            font=take("font_id",0x70,"<I")
            take("justification",0x76,"<H")
            take("line_spacing_raw",0x78,"<d")
            take("width_multiplier_raw",0x80,"<d")
            take("height_multiplier_raw",0x88,"<d")
            origin_off=0xb0 if metadata.dimension==3 else 0x98
            if (getattr(entity.data,"child_count",None),getattr(entity.data,"node_number",None))!=(children,node):
                raise ValueError("TEXT_NODE_READER_SOURCE_MISMATCH")
            out["text_kind"]="NATIVE_TEXT_NODE"
        for axis,offset in zip("xyz",range(origin_off,origin_off+8*metadata.dimension,8)):
            take("origin_"+axis+"_uor_raw",offset,"<d")
        # Preserve exact native rotation bytes without converting their meaning.
        rs=8 if metadata.dimension==2 else 32
        if 0x90+rs>len(b):raise ValueError("TEXT_ROTATION_TRUNCATED")
        out["rotation_source"]={"byte_span":[0x90,0x90+rs],"raw_hex":b[0x90:0x90+rs].hex()}
        choices=fonts.get(font,[])
        out["font_binding"]={"status":"UNRESOLVED_OR_AMBIGUOUS"}
        if len(choices)==1:
            out["font_binding"]={"status":"UNIQUE_DECLARATION_ONLY","font_record_id":choices[0]["record_id"],"font_name":choices[0]["font_name"]}
        out["status"]="SOURCE_TEXT_LAYOUT_REVIEW_ONLY"
        return out
    except (ValueError,TypeError,struct.error) as exc:
        return {**out,"reason":str(exc)}


def _glyph_mapping_status(text,encoding):
    # ezdgn 0.3.2 uses v8-escaped-windows-1252 for the actual public drawings.
    # Do not treat the escaped legacy-byte case as a verified Unicode font map.
    if any(ord(c)>127 or (ord(c)<32 and c not in "\t\r\n") for c in text):
        codec=(encoding or "").casefold()
        if "utf-16" not in codec and "utf16" not in codec:
            return "LEGACY_NON_ASCII_FONT_MAPPING_UNVERIFIED"
    return "DECODED_SOURCE_TEXT_REVIEW_ONLY"


def _v8_native_inventory(drawing):
    """Partition exactly all parsed graphical/control/named and auxiliary records."""
    raw_models={m.storage_path:m for m in drawing.raw.models}
    if drawing.raw.skipped_models or len(raw_models)!=len(drawing.models):raise ValueError("DGN source model coverage incomplete")
    structural=[];controls=[];named=[];aux=[];graph_count=0;dimensions=[];text_observations=[];pairs=[]
    font_entries={};font_numbers={};level_entries={};level_ids={};level_binding_counts=Counter()
    decoded_levels={_raw_locator(q.raw):q for q in getattr(drawing,"levels",())}
    for page in drawing.raw.named_pages:
        named.extend((None,None,q) for q in page.objects)
    for _,_,q in named:
        level=_v8_level_entry(q,decoded_levels.get(_raw_locator(q)))
        if level is not None:
            key="dgn_raw_named:"+_raw_id(q)
            level["record_id"]=key
            level_entries[key]=level
            # Keep held records in the ID bucket, so an invalid duplicate
            # is not silently ignored as if the valid record were unique.
            if "level_id" in level:
                level_ids.setdefault(level["level_id"],[]).append(level)
        entry=_v8_font_entry(q)
        if entry is not None:
            key="dgn_raw_named:"+_raw_id(q)
            entry["record_id"]=key
            font_entries[key]=entry
            if entry["status"]=="SOURCE_FONT_ENTRY_REVIEW_ONLY":
                font_numbers.setdefault(entry["font_number"],[]).append(entry)
    for i,model in enumerate(drawing.models):
        ref=model.metadata.storage_path;rm=raw_models.get(ref)
        if rm is None:raise ValueError("DGN semantic and raw model identity mismatch")
        raw_objects={_raw_locator(q):q.raw_bytes for q in rm.graphical_objects}
        element_objects={_raw_locator(e.raw):e.raw.raw_bytes for e in model.elements}
        if len(raw_objects)!=len(rm.graphical_objects) or len(element_objects)!=len(model.elements) or raw_objects!=element_objects:
            raise ValueError("DGN graphical object framing/semantic inventory mismatch")
        graph_count+=len(raw_objects)
        known={_raw_locator(e.raw) for e in model.all_entities};unknown={_raw_locator(e.raw) for e in model.unknown_elements}
        if known&unknown:raise ValueError("DGN decoded and unknown inventories overlap")
        st=[e for e in model.elements if _raw_locator(e.raw) not in known|unknown]
        structural.extend((i,ref,e) for e in st)
        for e in model.elements:
            level_binding_counts[_v8_element_level_binding(e,level_ids)["status"]]+=1
            if getattr(e.data,"text",None):
                text_observations.append({"model_storage_path":ref,"model_index":i,"raw_index":e.raw.index,
                    "element_index":e.index,"element_id":e.common.element_id,"source_text":e.data.text,"native_record_id":f"{ref}:{e.raw.index}",
                    "font_id":getattr(e.data,"font_id",None),"text_encoding":getattr(e.data,"encoding",None),
                    "source_text_bytes":_json_native(getattr(e.data,"text_bytes",None)),
                                        "glyph_mapping_status":_glyph_mapping_status(e.data.text,getattr(e.data,"encoding",None)),
                    "source_font_binding":_v8_text_font_binding(e,font_numbers)})
            if e.raw.element_type==33:
                dimensions.append({"model_storage_path":ref,"model_index":i,"raw_index":e.raw.index,"element_id":e.common.element_id,
                    "raw_type":33,"documented_type_family":"DIMENSION","decoded_kind":e.data.kind,
                    "native_display_value_status":"NOT_DECODED_REVIEW_ONLY",**_dimension_source_observation(e,model.metadata)})
        controls.extend((i,ref,q) for q in rm.control_objects)
        for page in rm.graphical_auxiliary_pages+rm.control_auxiliary_pages:
            aux.extend((i,ref,q) for q in page.records)
        pairs.append((i,model,rm,st))
    for page in drawing.raw.named_auxiliary_pages:aux.extend((None,None,q) for q in page.records)
    if graph_count!=drawing.raw.graphical_object_count or graph_count+len(controls)+len(named)!=drawing.raw.total_object_count:
        raise ValueError("DGN raw graphical/control/named inventory count mismatch")
    if len({_raw_locator(q) for _,_,q in controls+named})!=len(controls)+len(named) or len({_raw_locator(q) for _,_,q in aux})!=len(aux):
        raise ValueError("DGN raw record locators not unique")
    return {"pairs":pairs,"structural":structural,"controls":controls,"named":named,"auxiliary":aux,"dimensions":dimensions,"text_observations":text_observations,"graph_count":graph_count,"font_entries":font_entries,"level_entries":level_entries,"level_ids":level_ids,"level_binding_counts":dict(level_binding_counts),"font_numbers":font_numbers}


def _v7_source_vertices(record, dimension):
    """Retain native signed word-swapped UOR coordinates, never infer geometry.

    V7 simple line/type 3 and multipoint types 4/6/11/21 use the original
    element offsets documented by GDAL DGNLib dgnread.cpp (MIT).
    Keep the byte spans independently of the reader's 2D convenience view;
    no world-coordinate conversion, classification or quantity authority.
    """
    if record.element_type not in (3, 4, 6, 11, 21):
        return None
    out = {"status":"SOURCE_V7_VERTEX_LAYOUT_HELD",
           "source_dimension":dimension,"can_govern_measurement":False}
    b = record.raw_bytes
    if dimension not in (2,3) or len(b) < 38:
        return {**out,"reason":"SOURCE_HEADER_OR_DIMENSION_UNQUALIFIED"}
    if (record.words_to_follow+2)*2!=len(b):
        return {**out,"reason":"SOURCE_RECORD_FRAMING_UNQUALIFIED"}
    if record.element_type == 3:
        count, off = 2, 36
    else:
        count, off = struct.unpack_from("<H", b, 36)[0], 38
    end = off + count * dimension * 4
    if not 0 < count <= 10000 or end > len(b):
        return {**out,"reason":"DECLARED_VERTEX_COUNT_OUTSIDE_SOURCE_RECORD"}
    coords=[]
    for n in range(count):
        point=[]
        for axis in range(dimension):
            start=off+(n*dimension+axis)*4
            high,low=struct.unpack_from("<HH",b,start)
            value=(high<<16)|low
            point.append(value-(1<<32) if value&(1<<31) else value)
        coords.append(point)
    return {**out,"status":"SOURCE_V7_VERTICES_REVIEW_ONLY",
            "coordinate_frame":"NATIVE_V7_UOR","vertex_count":count,
            "vertices_uor":coords,"source_byte_span":[off,end],
            "source_geometry_hex":b[off:end].hex()}


def _v7_complete_inventory(drawing, known, unknown):
    """Partition the complete bounded scan without dropping filtered children."""
    raw = list(drawing.raw_scan.records)
    by_index = {r.index:r for r in raw}
    if len(by_index)!=len(raw):
        raise ValueError("V7 raw scan source identity duplicated")
    seen=set()
    for entity in (*known,*unknown):
        r=entity.record
        if r.index in seen or r.index not in by_index or r.raw_bytes!=by_index[r.index].raw_bytes:
            raise ValueError("V7 projected entity is not unique in original raw scan")
        seen.add(r.index)
    return [r for r in raw if r.index not in seen], len(raw)


def read_dgn(path: str, *, max_file_size: int = 256 * 1024 * 1024, include_records: bool = False, record_sink=None) -> dict[str, Any]:
    source = Path(path)
    size = source.stat().st_size
    if size > max_file_size:
        return {"status": "hold", "reason": "input exceeds native DGN size limit", "source_size": size}
    ezdgn = __import__("ezdgn")
    version = importlib.metadata.version("ezdgn")
    from src.infra.persistence.original_archive import sha256_file
    digest = sha256_file(source)
    drawing = ezdgn.open_document(str(source), max_file_size=max_file_size)
    entities = list(getattr(drawing, "entities", ()))
    is_v8 = hasattr(drawing, "models") and hasattr(drawing, "raw")
    geometry = []
    models = []
    if is_v8:
        metadata = [model.metadata for model in drawing.models]
        models = [{"name": m.name, "description": m.description, "dimension": m.dimension,
                   "master_unit": m.master_unit, "sub_unit": m.sub_unit,
                   "global_origin_uor": m.global_origin_uor,
                   "extents_master": m.extents_master} for m in metadata]
        counts = Counter(getattr(entity.data, "kind", type(entity).__name__) for entity in entities)
        texts = [entity.data.text for entity in entities if getattr(entity.data, "text", None)]
        for model_index,model in enumerate(drawing.models):
            for entity in model.entities:
                data=entity.data
                points=[point.master for point in getattr(data,"vertices",())]
                origin=getattr(getattr(data,"origin",None),"master",None)
                if points or origin is not None or getattr(data,"text",None):
                    geometry.append({"index":entity.index,"kind":data.kind,"vertices_master":points,"origin_master":origin,
                                     "text":getattr(data,"text",None),"model_index":model_index,"model_storage_path":model.metadata.storage_path,
                                     "native_record_id":f"{model.metadata.storage_path}:{entity.raw.index}","element_id":entity.common.element_id})
        fmt = {"kind": "V8", "dimension": max((m.dimension for m in metadata), default=None)}
        units = [{"master": m.master_unit, "sub": m.sub_unit} for m in metadata]
    else:
        counts = Counter(type(entity).__name__ for entity in entities)
        texts = [entity.decode_text("utf-8", "replace") for entity in entities if hasattr(entity, "decode_text")]
        fmt_obj = getattr(getattr(drawing, "raw_scan", None), "format", None)
        fmt = asdict(fmt_obj) if fmt_obj is not None and is_dataclass(fmt_obj) else str(fmt_obj) if fmt_obj else None
        settings = getattr(drawing, "design_settings", None)
        units = getattr(settings, "master_unit_label", b"").decode("ascii", "replace") if settings else None
        # V7 decoder exposes native coordinates, but the previous summary
        # discarded those fields before reporting extraction coverage.
        known_ids={e.record.index:str(getattr(e,"index",i)) for i,e in enumerate(getattr(drawing,"all_entities",entities))}
        for entity in entities:
            points=list(getattr(entity,"vertices_master",()) or ())
            if not points and hasattr(entity,"start_master") and hasattr(entity,"end_master"):
                points=[entity.start_master,entity.end_master]
            origin=getattr(entity,"origin_master",None)
            origin=origin if origin is not None else getattr(entity,"center_master",None)
            geometry.append({"kind":type(entity).__name__,"index":entity.record.index,
                             "native_record_id":known_ids[entity.record.index],"deleted":entity.record.deleted,
                             "complex_component":entity.record.complex_component,"can_govern_measurement":False,
                             "vertices_master":points,"origin_master":origin,
                             "text":entity.decode_text("utf-8","replace") if hasattr(entity,"decode_text") else None})
    # V8 document.entities is a filtered projection, not every decoded
    # child or every unrecognized graphical object. Count each independently.
    all_known=sum((list(m.all_entities) for m in drawing.models),[]) if is_v8 else list(getattr(drawing,"all_entities",entities))
    all_unknown=sum((list(m.unknown_elements) for m in drawing.models),[]) if is_v8 else list(getattr(drawing,"unsupported_elements",()))
    result = {
        "status": "read_only", "reader": "ezdgn", "reader_version": version,
        "source_sha256": digest, "source_size": size,
        "format": fmt,
        "entity_count": len(entities), "entity_types": dict(sorted(counts.items())),
        "text": texts,
        "units": units,
        "models": models,
        "geometry": geometry,
        "global_origin_uor": (models[0]["global_origin_uor"] if models else None),
        "global_origin_master": None,
        "all_decoded_entity_count":len(all_known),
        "unsupported_count":len(all_unknown),
        "unknown_type_counts":dict(sorted(Counter(str(getattr(getattr(e,"raw",None),"element_type",getattr(getattr(e,"record",None),"element_type",getattr(e,"element_type",type(e).__name__)))) for e in all_unknown).items())),
        "native_inventory_version":3,

    }

    inventory=None
    if is_v8:
        try:
            inventory=_v8_native_inventory(drawing)
            dims=inventory["dimensions"]
            result.update({"source_level_entry_count":len(inventory["level_entries"]),
                           "source_level_entry_status_counts":dict(Counter(x["status"] for x in inventory["level_entries"].values())),
                           "source_element_level_binding_status_counts":inventory["level_binding_counts"],
                           "source_level_symbology_status_counts":dict(Counter(x.get("symbology_status","SOURCE_LEVEL_SYMBOLOGY_LAYOUT_HELD") for x in inventory["level_entries"].values()))})
            result.update({"source_font_entry_count":len(inventory["font_entries"]),
                           "source_font_entry_status_counts":dict(Counter(x["status"] for x in inventory["font_entries"].values())),
                           "source_text_font_binding_status_counts":dict(Counter(x["source_font_binding"]["status"] for x in inventory["text_observations"]))})
            result.update({"complete_graphical_inventory_count":inventory["graph_count"],"structural_graphical_count":len(inventory["structural"]),
                           "raw_control_object_count":len(inventory["controls"]),"raw_named_object_count":len(inventory["named"]),
                           "raw_auxiliary_record_count":len(inventory["auxiliary"]),"raw_object_count":drawing.raw.total_object_count,
                           "structural_type_counts":dict(Counter(q.data.kind for _,_,q in inventory["structural"])),
                           "documented_unknown_families":{str(k):v for k,v in _DOCUMENTED_V8_FAMILY.items() if str(k) in result["unknown_type_counts"]},
                           "dimension_source_count":len(dims),"dimension_marker_observation_count":sum(len(x["escaped_marker_observations"]) for x in dims),
                           "dimension_source_observations":dims,"legacy_glyph_mapping_hold_count":sum(t["glyph_mapping_status"]=="LEGACY_NON_ASCII_FONT_MAPPING_UNVERIFIED" for t in inventory["text_observations"]),"dimension_note_leader_count":sum(d.get("note_point_status")=="SOURCE_NOTE_POINTS_REVIEW_ONLY" for d in dims),"dimension_linear_candidate_count":sum(d.get("linear_geometry_observation",{}).get("status")=="LINEAR_GEOMETRY_CANDIDATE_REVIEW_ONLY" for d in dims),"dimension_linear_3d_raw_frame_count":sum(d.get("linear_3d_source_observation",{}).get("status")=="LINEAR_3D_RAW_FRAME_REVIEW_ONLY" for d in dims),"dimension_angular_candidate_count":sum(d.get("angular_geometry_observation",{}).get("status")=="ANGULAR_GEOMETRY_CANDIDATE_REVIEW_ONLY" for d in dims),"all_native_text_observations":inventory["text_observations"],
                           "raw_reference_attachment_record_count":sum(q.element_type==100 for _,_,q in inventory["controls"]+inventory["named"]),
                           "raw_reference_override_record_count":sum(q.element_type==108 for _,_,q in inventory["controls"]+inventory["named"]),
                           "raw_inventory_scope":"PARSED_GRAPHICAL_CONTROL_NAMED_AUXILIARY_OBJECTS_REVIEW_ONLY"})
        except (ValueError,TypeError) as exc:result["decoded_record_hold"]=str(exc)
    if include_records:
        decoded=[]
        byte_budget=256*1024*1024 if record_sink is not None else 64*1024*1024
        used=0;count=0;tag_counts=Counter();spline_counts=Counter();text_layout_counts=Counter();text_layout_kinds=Counter();text_layout_fonts=Counter()
        def add(kind,identifier,value):
            nonlocal used,count
            raw=_json_native(value)
            size=len(json.dumps(raw,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8"))
            if used+size>byte_budget or count>=100000:
                raise ValueError("Decoded native DGN record budget exceeded")
            used+=size
            item={"type":kind,"identifier":str(identifier),"raw":raw}
            if record_sink is None:decoded.append(item)
            else:record_sink(item,count,digest)
            count+=1
        try:
            if is_v8:
                if inventory is None:raise ValueError(result.get("decoded_record_hold","Complete raw inventory unavailable"))
                sets={};source_sets={}
                text_font_observations={x["native_record_id"]:x for x in inventory["text_observations"]}
                for _,_,raw in inventory["named"]:
                    tag_set=_v8_tag_set(raw)
                    if tag_set is not None:
                        key="dgn_raw_named:"+_raw_id(raw)
                        tag_set["record_id"]=key;source_sets[key]=tag_set
                        if tag_set["status"]=="SOURCE_TAG_SET_REVIEW_ONLY":sets.setdefault(raw.element_id,[]).append(tag_set)
                for i,model,raw_model,structural in inventory["pairs"]:
                    target_ids=Counter(e.common.element_id for e in model.elements if e.raw.element_type!=37)
                    modelref=model.metadata.storage_path
                    spline_observations=_v8_spline_source_observations(model)
                    for kind,objects in (("dgn_native_entity",model.all_entities),("dgn_native_unknown",model.unknown_elements),("dgn_native_structure",structural)):
                        for entity in objects:
                            data=_json_native(entity)
                            data["source_level_binding"]=_v8_element_level_binding(entity,inventory["level_ids"])
                            text_observation=text_font_observations.get(f"{modelref}:{entity.raw.index}")
                            if text_observation:
                                data["source_font_binding"]=text_observation["source_font_binding"]
                                data["glyph_mapping_status"]=text_observation["glyph_mapping_status"]
                            if entity.raw.element_type in _DOCUMENTED_V8_FAMILY:data["documented_type_family"]=_DOCUMENTED_V8_FAMILY[entity.raw.element_type]
                            layout=_v8_text_source_layout(entity,model.metadata,inventory["font_numbers"])
                            if layout is not None:
                                data["source_text_layout"]=layout
                                text_layout_counts[layout["status"]]+=1
                                text_layout_kinds[str(entity.raw.element_type)]+=1
                                text_layout_fonts[layout.get("font_binding",{}).get("status","LAYOUT_HELD")]+=1
                            if _raw_locator(entity.raw) in spline_observations:
                                data["spline_source_observation"]=spline_observations[_raw_locator(entity.raw)]
                                spline_counts[data["spline_source_observation"]["scalar_kind"]]+=1
                            if entity.raw.element_type==33:data["dimension_source_observation"]=_dimension_source_observation(entity,model.metadata)
                            if entity.raw.element_type==37:
                                tag=_v8_tag_value(entity,sets,target_ids);data["tag_source_observation"]=tag
                                tag_counts[tag["status"]]+=1
                            add(kind,f"{modelref}:{entity.raw.index}",{"model_storage_path":modelref,"model_index":i,
                                "interpretation_status":"SOURCE_BSPLINE_SCALARS_REVIEW_ONLY" if "spline_source_observation" in data else "SOURCE_TAG_VALUE_REVIEW_ONLY" if data.get("tag_source_observation",{}).get("status") in ("SOURCE_TAG_VALUE_REVIEW_ONLY","SOURCE_TAG_VALUE_TARGET_SENTINEL_REVIEW_ONLY") else "UNKNOWN_RAW_ONLY" if kind=="dgn_native_unknown" else "DECODED_STRUCTURE_REVIEW_ONLY" if kind=="dgn_native_structure" else "DECODED_REVIEW_ONLY",**data})
                    add("dgn_native_model",modelref,{**_json_native(model.metadata),"raw_model_index":_json_native(raw_model.index),
                        "model_header_stream_path":raw_model.model_header_stream_path,"model_header_stream_bytes":raw_model.model_header_stream_bytes,
                        "model_header_bytes":raw_model.model_header_bytes})
                for kind,items in (("dgn_raw_control",inventory["controls"]),("dgn_raw_named",inventory["named"]),("dgn_raw_auxiliary",inventory["auxiliary"])):
                    for i,ref,obj in items:
                        data={"model_storage_path":ref,"model_index":i,"interpretation_status":"RAW_ONLY","raw":obj}
                        code=getattr(obj,"element_type",None)
                        if code in _DOCUMENTED_V8_FAMILY:data["documented_type_family"]=_DOCUMENTED_V8_FAMILY[code]
                        key=kind+":"+_raw_id(obj)
                        if key in inventory["level_entries"]:
                            data["level_entry_source_observation"]=inventory["level_entries"][key]
                            if data["level_entry_source_observation"]["status"]=="SOURCE_LEVEL_ENTRY_REVIEW_ONLY":
                                data["interpretation_status"]="SOURCE_LEVEL_ENTRY_REVIEW_ONLY"
                        if key in inventory["font_entries"]:
                            data["font_entry_source_observation"]=inventory["font_entries"][key]
                            if data["font_entry_source_observation"]["status"]=="SOURCE_FONT_ENTRY_REVIEW_ONLY":
                                data["interpretation_status"]="SOURCE_FONT_ENTRY_REVIEW_ONLY"
                        if key in source_sets:
                            data["tag_set_source_observation"]=source_sets[key]
                            if source_sets[key]["status"]=="SOURCE_TAG_SET_REVIEW_ONLY":data["interpretation_status"]="SOURCE_TAG_SET_REVIEW_ONLY"
                        add(kind,key,data)
                add("dgn_native_container","container",{"container":drawing.raw.container,"total_inflated_bytes":drawing.raw.total_inflated_bytes,
                        "raw_object_count":drawing.raw.total_object_count,"graphical_object_count":drawing.raw.graphical_object_count,
                        "interpretation_status":"CONTAINER_DIRECTORY_REVIEW_ONLY"})
            else:
                omitted, raw_count = _v7_complete_inventory(drawing,all_known,all_unknown)
                v7_dim=getattr(drawing.raw_scan.format,"dimension",None)
                settings=getattr(drawing,"design_settings",None)
                if settings is not None and getattr(settings,"dimension",None)!=v7_dim:
                    v7_dim=None
                vertex_counts=Counter()
                reference_counts=Counter()
                reference_preview=[]
                from src.document_processing.dgn_v7_reference_source import observe_record
                def enriched(value,record):
                    data=_json_native(value)
                    observation=_v7_source_vertices(record,v7_dim)
                    if observation is not None:
                        data["v7_source_vertex_observation"]=observation
                        vertex_counts[observation["status"]]+=1
                    reference=observe_record(record)
                    if reference is not None:
                        data["v7_reference_attachment_observation"]=reference
                        reference_counts[reference["status"]]+=1
                        if len(reference_preview)<25:
                            reference_preview.append({"record_index":record.index,"record_offset":record.offset,
                                                      "status":reference["status"],"file":reference.get("fields",{}).get("file"),
                                                      "file_number":reference.get("fields",{}).get("file_number"),
                                                      "dependency_status":reference["dependency_status"]})
                    return data
                for i,entity in enumerate(all_known):
                    add("dgn_native_entity",getattr(entity,"index",i),enriched(entity,entity.record))
                for i,entity in enumerate(all_unknown):
                    add("dgn_native_unknown",f"unknown:{i}",enriched(entity,entity.record))
                for record in omitted:
                    value={"record":_json_native(record),"interpretation_status":"V7_UNPROJECTED_RAW_ONLY"}
                    add("dgn_v7_unprojected_raw",f"v7-raw:{record.index}",enriched(value,record))
                result.update(v7_complete_raw_record_count=raw_count,
                              v7_unprojected_raw_record_count=len(omitted),
                              v7_unprojected_raw_type_counts=dict(Counter(str(r.element_type) for r in omitted)),
                              v7_source_vertex_status_counts=dict(vertex_counts),
                              v7_reference_source_status_counts=dict(reference_counts),
                              v7_reference_source_count=sum(reference_counts.values()),
                              v7_reference_source_preview=reference_preview,

                              v7_declared_framing_hold_count=sum((r.words_to_follow+2)*2!=len(r.raw_view) for r in drawing.raw_scan.records))
                if settings is not None:
                    add("dgn_native_design_settings",0,settings)
            result["decoded_records"]=decoded
            result["decoded_record_count"]=count
            result["source_tag_value_status_counts"]=dict(tag_counts)
            result["source_text_layout_status_counts"]=dict(text_layout_counts)
            result["source_text_layout_type_counts"]=dict(text_layout_kinds)
            result["source_text_layout_font_counts"]=dict(text_layout_fonts)
            result["source_spline_scalar_record_counts"]=dict(spline_counts)
            result["source_tag_set_count"]=len(source_sets) if is_v8 else 0
            result["source_tag_set_status_counts"]=dict(Counter(x["status"] for x in source_sets.values())) if is_v8 else {}
            result["decoded_record_bytes"]=used
        except (ValueError,TypeError,OSError) as exc:
            result["decoded_records"]=[]
            result["decoded_record_count"]=0
            result["decoded_record_hold"]=str(exc)
    if sha256_file(source)!=digest:raise ValueError("DGN source changed during native extraction")
    return result

