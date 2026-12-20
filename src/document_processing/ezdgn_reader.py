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
    counts = Counter(type(entity).__name__ for entity in entities)
    texts = []
    for entity in entities:
        if hasattr(entity, "decode_text"):
            texts.append(entity.decode_text("utf-8", "replace"))
    settings = getattr(drawing, "design_settings", None)
    raw_format = getattr(getattr(drawing, "raw_scan", None), "format", None)
    return {
        "status": "read_only", "reader": "ezdgn", "reader_version": version,
        "source_sha256": digest, "source_size": size,
        "format": asdict(raw_format) if raw_format is not None and is_dataclass(raw_format) else str(raw_format) if raw_format else None,
        "entity_count": len(entities), "entity_types": dict(sorted(counts.items())),
        "text": texts,
        "units": getattr(settings, "master_unit_label", b"").decode("ascii", "replace") if settings else None,
        "global_origin_master": getattr(settings, "global_origin_master", None),
        "unsupported_count": len(getattr(drawing, "unsupported_elements", ())),
    }
