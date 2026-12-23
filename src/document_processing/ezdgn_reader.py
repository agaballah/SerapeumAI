"""Bounded, read-only native DGN reader backed by MIT ezdgn."""
from __future__ import annotations

import hashlib
import importlib.metadata
from collections import Counter
from dataclasses import asdict, is_dataclass, fields
from enum import Enum
import json
import math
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


def read_dgn(path: str, *, max_file_size: int = 256 * 1024 * 1024, include_records: bool = False) -> dict[str, Any]:
    source = Path(path)
    size = source.stat().st_size
    if size > max_file_size:
        return {"status": "hold", "reason": "input exceeds native DGN size limit", "source_size": size}
    ezdgn = __import__("ezdgn")
    version = importlib.metadata.version("ezdgn")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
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
        for entity in entities:
            data = entity.data
            points = [point.master for point in getattr(data, "vertices", ())]
            origin = getattr(getattr(data, "origin", None), "master", None)
            if points or origin is not None or getattr(data, "text", None):
                geometry.append({"index": entity.index, "kind": data.kind,
                                 "vertices_master": points, "origin_master": origin,
                                 "text": getattr(data, "text", None),
                                 "model_index": None})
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
        "native_inventory_version":2,

    }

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
                for i,model in enumerate(drawing.models):
                    # Model-local entity indexes repeat, so use exact model
                    # storage + globally indexed raw object locator.
                    modelref=model.metadata.storage_path
                    for kind,objects in (("dgn_native_entity",model.all_entities),
                                         ("dgn_native_unknown",model.unknown_elements)):
                        for entity in objects:
                            add(kind,f"{modelref}:{entity.raw.index}",{
                                "model_storage_path":modelref,"model_index":i,
                                "interpretation_status":"UNKNOWN_RAW_ONLY" if kind=="dgn_native_unknown" else "DECODED_REVIEW_ONLY",
                                **_json_native(entity)})
                    add("dgn_native_model",modelref,model.metadata)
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
    return result
