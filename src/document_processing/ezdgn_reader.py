"""Bounded, read-only native DGN reader backed by MIT ezdgn."""
from __future__ import annotations

import hashlib
import importlib.metadata
from collections import Counter
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any


def read_dgn(path: str, *, max_file_size: int = 256 * 1024 * 1024) -> dict[str, Any]:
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
                   "global_origin_master": m.global_origin_uor,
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
                                 "model_index": getattr(entity, "model_index", None)})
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
    return {
        "status": "read_only", "reader": "ezdgn", "reader_version": version,
        "source_sha256": digest, "source_size": size,
        "format": fmt,
        "entity_count": len(entities), "entity_types": dict(sorted(counts.items())),
        "text": texts,
        "units": units,
        "models": models,
        "geometry": geometry,
        "global_origin_uor": (models[0]["global_origin_master"] if models else None),
        "global_origin_master": None,
        "unsupported_count": len(getattr(drawing, "unsupported_elements", ())),
    }
