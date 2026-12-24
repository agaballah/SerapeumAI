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
_DOCUMENTED_V8_FAMILY={7:"TEXT_NODE",33:"DIMENSION",39:"DGNSTORE_COMPONENT",66:"APPLICATION_ELEMENT",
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
        out["linear_geometry_observation"]=_linear_dimension_source_observation(entity,metadata)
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


def _v8_native_inventory(drawing):
    """Partition exactly all parsed graphical/control/named and auxiliary records."""
    raw_models={m.storage_path:m for m in drawing.raw.models}
    if drawing.raw.skipped_models or len(raw_models)!=len(drawing.models):raise ValueError("DGN source model coverage incomplete")
    structural=[];controls=[];named=[];aux=[];graph_count=0;dimensions=[];text_observations=[];pairs=[]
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
            if getattr(e.data,"text",None):
                text_observations.append({"model_storage_path":ref,"model_index":i,"raw_index":e.raw.index,
                    "element_index":e.index,"element_id":e.common.element_id,"source_text":e.data.text,"native_record_id":f"{ref}:{e.raw.index}",
                    "font_id":getattr(e.data,"font_id",None),"text_encoding":getattr(e.data,"encoding",None),
                    "source_text_bytes":_json_native(getattr(e.data,"text_bytes",None)),
                    "glyph_mapping_status":"LEGACY_NON_ASCII_FONT_MAPPING_UNVERIFIED" if getattr(e.data,"encoding",None) in ("windows-1252","latin-1") and any(ord(c)>127 or ord(c)<32 for c in e.data.text) else "DECODED_SOURCE_TEXT_REVIEW_ONLY"})
            if e.raw.element_type==33:
                dimensions.append({"model_storage_path":ref,"model_index":i,"raw_index":e.raw.index,"element_id":e.common.element_id,
                    "raw_type":33,"documented_type_family":"DIMENSION","decoded_kind":e.data.kind,
                    "native_display_value_status":"NOT_DECODED_REVIEW_ONLY",**_dimension_source_observation(e,model.metadata)})
        controls.extend((i,ref,q) for q in rm.control_objects)
        for page in rm.graphical_auxiliary_pages+rm.control_auxiliary_pages:
            aux.extend((i,ref,q) for q in page.records)
        pairs.append((i,model,rm,st))
    for page in drawing.raw.named_pages:named.extend((None,None,q) for q in page.objects)
    for page in drawing.raw.named_auxiliary_pages:aux.extend((None,None,q) for q in page.records)
    if graph_count!=drawing.raw.graphical_object_count or graph_count+len(controls)+len(named)!=drawing.raw.total_object_count:
        raise ValueError("DGN raw graphical/control/named inventory count mismatch")
    if len({_raw_locator(q) for _,_,q in controls+named})!=len(controls)+len(named) or len({_raw_locator(q) for _,_,q in aux})!=len(aux):
        raise ValueError("DGN raw record locators not unique")
    return {"pairs":pairs,"structural":structural,"controls":controls,"named":named,"auxiliary":aux,"dimensions":dimensions,"text_observations":text_observations,"graph_count":graph_count}


def read_dgn(path: str, *, max_file_size: int = 256 * 1024 * 1024, include_records: bool = False) -> dict[str, Any]:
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
        geometry = [{"kind": type(entity).__name__} for entity in entities]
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
        "unknown_type_counts":dict(sorted(Counter(str(getattr(getattr(e,"raw",None),"element_type",getattr(e,"element_type",type(e).__name__))) for e in all_unknown).items())),
        "native_inventory_version":3 if is_v8 else 2,

    }

    inventory=None
    if is_v8:
        try:
            inventory=_v8_native_inventory(drawing)
            dims=inventory["dimensions"]
            result.update({"complete_graphical_inventory_count":inventory["graph_count"],"structural_graphical_count":len(inventory["structural"]),
                           "raw_control_object_count":len(inventory["controls"]),"raw_named_object_count":len(inventory["named"]),
                           "raw_auxiliary_record_count":len(inventory["auxiliary"]),"raw_object_count":drawing.raw.total_object_count,
                           "structural_type_counts":dict(Counter(q.data.kind for _,_,q in inventory["structural"])),
                           "documented_unknown_families":{str(k):v for k,v in _DOCUMENTED_V8_FAMILY.items() if str(k) in result["unknown_type_counts"]},
                           "dimension_source_count":len(dims),"dimension_marker_observation_count":sum(len(x["escaped_marker_observations"]) for x in dims),
                           "dimension_source_observations":dims,"legacy_glyph_mapping_hold_count":sum(t["glyph_mapping_status"]=="LEGACY_NON_ASCII_FONT_MAPPING_UNVERIFIED" for t in inventory["text_observations"]),"dimension_note_leader_count":sum(d.get("note_point_status")=="SOURCE_NOTE_POINTS_REVIEW_ONLY" for d in dims),"dimension_linear_candidate_count":sum(d.get("linear_geometry_observation",{}).get("status")=="LINEAR_GEOMETRY_CANDIDATE_REVIEW_ONLY" for d in dims),"all_native_text_observations":inventory["text_observations"],
                           "raw_reference_attachment_record_count":sum(q.element_type==100 for _,_,q in inventory["controls"]+inventory["named"]),
                           "raw_reference_override_record_count":sum(q.element_type==108 for _,_,q in inventory["controls"]+inventory["named"]),
                           "raw_inventory_scope":"PARSED_GRAPHICAL_CONTROL_NAMED_AUXILIARY_OBJECTS_REVIEW_ONLY"})
        except (ValueError,TypeError) as exc:result["decoded_record_hold"]=str(exc)
    if include_records:
        decoded=[]
        byte_budget=64*1024*1024
        used=0
        def add(kind,identifier,value):
            nonlocal used
            raw=_json_native(value)
            size=len(json.dumps(raw,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8"))
            if used+size>byte_budget or len(decoded)>=100000:
                raise ValueError("Decoded native DGN record budget exceeded")
            used+=size
            decoded.append({"type":kind,"identifier":str(identifier),"raw":raw})
        try:
            if is_v8:
                if inventory is None:raise ValueError(result.get("decoded_record_hold","Complete raw inventory unavailable"))
                for i,model,raw_model,structural in inventory["pairs"]:
                    modelref=model.metadata.storage_path
                    for kind,objects in (("dgn_native_entity",model.all_entities),("dgn_native_unknown",model.unknown_elements),("dgn_native_structure",structural)):
                        for entity in objects:
                            data=_json_native(entity)
                            if entity.raw.element_type in _DOCUMENTED_V8_FAMILY:data["documented_type_family"]=_DOCUMENTED_V8_FAMILY[entity.raw.element_type]
                            if entity.raw.element_type==33:data["dimension_source_observation"]=_dimension_source_observation(entity,model.metadata)
                            add(kind,f"{modelref}:{entity.raw.index}",{"model_storage_path":modelref,"model_index":i,
                                "interpretation_status":"UNKNOWN_RAW_ONLY" if kind=="dgn_native_unknown" else "DECODED_STRUCTURE_REVIEW_ONLY" if kind=="dgn_native_structure" else "DECODED_REVIEW_ONLY",**data})
                    add("dgn_native_model",modelref,{**_json_native(model.metadata),"raw_model_index":_json_native(raw_model.index),
                        "model_header_stream_path":raw_model.model_header_stream_path,"model_header_stream_bytes":raw_model.model_header_stream_bytes,
                        "model_header_bytes":raw_model.model_header_bytes})
                for kind,items in (("dgn_raw_control",inventory["controls"]),("dgn_raw_named",inventory["named"]),("dgn_raw_auxiliary",inventory["auxiliary"])):
                    for i,ref,obj in items:
                        data={"model_storage_path":ref,"model_index":i,"interpretation_status":"RAW_ONLY","raw":obj}
                        code=getattr(obj,"element_type",None)
                        if code in _DOCUMENTED_V8_FAMILY:data["documented_type_family"]=_DOCUMENTED_V8_FAMILY[code]
                        add(kind,kind+":"+_raw_id(obj),data)
                add("dgn_native_container","container",{"container":drawing.raw.container,"total_inflated_bytes":drawing.raw.total_inflated_bytes,
                        "raw_object_count":drawing.raw.total_object_count,"graphical_object_count":drawing.raw.graphical_object_count,
                        "interpretation_status":"CONTAINER_DIRECTORY_REVIEW_ONLY"})
            else:
                for i,entity in enumerate(all_known):
                    add("dgn_native_entity",getattr(entity,"index",i),entity)
                for i,entity in enumerate(all_unknown):
                    add("dgn_native_unknown",f"unknown:{i}",entity)
                if getattr(drawing,"design_settings",None) is not None:
                    add("dgn_native_design_settings",0,drawing.design_settings)
            result["decoded_records"]=decoded
            result["decoded_record_count"]=len(decoded)
            result["decoded_record_bytes"]=used
        except (ValueError,TypeError) as exc:
            result["decoded_records"]=[]
            result["decoded_record_count"]=0
            result["decoded_record_hold"]=str(exc)
    if sha256_file(source)!=digest:raise ValueError("DGN source changed during native extraction")
    return result

