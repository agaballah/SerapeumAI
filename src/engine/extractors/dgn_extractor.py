# -*- coding: utf-8 -*-
"""
DGNExtractor — BaseExtractor wrapper for .dgn (MicroStation) files.

Delegates processing to src.document_processing.dgn_processor.
Since DGN files are binary CAD formats, text extraction is minimal:
we surface XREF links and ODA conversion status as a metadata record.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from typing import Any, Dict, List, Optional

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)


class DGNExtractor(BaseExtractor):
    """Extracts metadata and XREF links from .dgn files via dgn_processor."""

    maturity = "EXPERIMENTAL"

    @property
    def id(self) -> str:
        return "dgn-extractor-v1"

    @property
    def version(self) -> str:
        return "1.3.3"

    @property
    def supported_extensions(self) -> List[str]:
        return [".dgn"]

    def extract(self, file_path: str, context: Optional[Dict[str, Any]] = None) -> ExtractionResult:
        context = context or {}
        source_path = os.path.abspath(file_path or "")
        file_name = os.path.basename(source_path)
        doc_id = context.get("doc_id", "unknown")

        def update_stage(stage: str, msg: str = "", **extra: Any) -> None:
            cb = context.get("on_stage")
            if callable(cb):
                cb(stage, msg, **extra)

        try:
            if not os.path.exists(source_path):
                raise FileNotFoundError(f"File not found: {source_path}")

            update_stage("INITIALIZING", "Loading DGN processor", source_path=source_path)

            from src.document_processing.ezdgn_reader import read_dgn
            spool=context.get("dgn_record_spool") if context.get("run_id") else None
            def sink(item,ordinal,digest):
                spool.append({"type":"native_reader_record","data":{
                    "run_id":context["run_id"],"ordinal":ordinal,"native_or_derivative_id":item["identifier"],
                    "record_type":item["type"],"raw":item["raw"],"derivative_sha256":digest}})
            native_meta = read_dgn(source_path, include_records=True,record_sink=sink if spool is not None else None)
            if context.get("source_sha256") and native_meta.get("source_sha256") != context["source_sha256"]:
                raise ValueError("Native DGN source does not match registered original")
            result = {"status": native_meta.get("status", "hold"), "meta": native_meta}

            status = result.get("status", "unknown")
            native_meta = result.get("meta", {})
            xrefs: List[str] = []
            dxf_path: Optional[str] = None

            # Build a human-readable summary as the page text
            parts = [f"DGN file: {file_name}", f"Processing status: {status}"]
            if dxf_path:
                parts.append(f"Converted DXF: {os.path.basename(dxf_path)}")
            if xrefs:
                parts.append(f"XREF links ({len(xrefs)}):")
                for xref in xrefs[:50]:
                    parts.append(f"  - {xref}")
            elif native_meta.get("v7_reference_source_count"):
                parts.append(f"Native V7 source reference attachments ({native_meta['v7_reference_source_count']}): exact authored paths and transforms are review-only; external dependencies are not resolved or opened.")
            elif native_meta.get("raw_reference_attachment_record_count"):
                parts.append("Native V8 reference attachment records exist; external paths are not decoded.")
            else:
                parts.append("No decoded XREF paths; reference coverage is review-only.")

            summary_text = "\n".join(parts)

            update_stage("EXTRACTING_TEXT", f"DGN status={status}, xrefs={len(xrefs)}")

            records: List[Dict[str, Any]] = []
            # Native decoded records are review-only, separate from certified
            # CAD/BIM projections or facts. The historical hash column is
            # bound to the original source here, not a nonexistent derivative.
            decoded=native_meta.pop("decoded_records",[])
            if spool is not None and not native_meta.get("decoded_record_hold"):
                if len(spool)!=native_meta.get("decoded_record_count"):raise ValueError("DGN staging count mismatch")
                records=spool
            elif context.get("run_id"):
                digest=native_meta.get("source_sha256")
                for ordinal,item in enumerate(decoded):
                    records.append({"type":"native_reader_record","data":{
                        "run_id":context["run_id"],"ordinal":ordinal,
                        "native_or_derivative_id":item["identifier"],"record_type":item["type"],
                        "raw":item["raw"],"derivative_sha256":digest}})


            update_stage("FINALIZING", "DGN extraction complete")

            return ExtractionResult(
                records=records,
                diagnostics=[f"DGNExtractor: status={status}, xrefs={len(xrefs)}"],
                metadata={
                    "page_count": 1,
                    "char_count": len(summary_text),
                    "dgn_status": status,
                    "xref_count": native_meta.get("v7_reference_source_status_counts",{}).get("SOURCE_V7_REFERENCE_REVIEW_ONLY",len(xrefs)),
                    "v7_reference_source_count":native_meta.get("v7_reference_source_count",0),
                    "v7_reference_source_status_counts":native_meta.get("v7_reference_source_status_counts",{}),

                    "raw_reference_attachment_record_count":native_meta.get("raw_reference_attachment_record_count"),
                    "raw_reference_override_record_count":native_meta.get("raw_reference_override_record_count"),
                    "xref_decode_status":"V7_AUTHORED_SOURCE_REFERENCES_UNRESOLVED" if native_meta.get("v7_reference_source_count") else "RAW_ATTACHMENTS_PRESENT_UNRESOLVED" if native_meta.get("raw_reference_attachment_record_count") else "REFERENCE_PATHS_NOT_QUALIFIED",
                    "doc_id": doc_id,
                    "source_path": source_path,
                    "file_name": file_name,
                    "file_size": self._safe_size(source_path),
                    "native_ezdgn": native_meta,
                    "partial": True,
                    "native_reader_status":"NATIVE_REVIEW_ONLY" if records else "ARCHIVE_OR_SUMMARY_ONLY",
                    "raw_record_count":len(records),
                    "source_text_layout_status_counts":native_meta.get("source_text_layout_status_counts",{}),
                    "source_text_layout_type_counts":native_meta.get("source_text_layout_type_counts",{}),
                    "source_text_layout_font_counts":native_meta.get("source_text_layout_font_counts",{}),
                    "native_record_storage_mode":"BOUNDED_DISK_STAGING" if spool is not None else "BOUNDED_MEMORY",
                    "source_record_hash_kind":"ORIGINAL_SHA256",
                    "native_inventory_version":native_meta.get("native_inventory_version",1),
                    "coverage_holds":["Decoded native geometry and properties are review-only; no certified takeoff."]+
                       ([f"{native_meta['unsupported_count']} native objects remain unsupported by the base reader; raw payloads and qualified source observations retained."]
                        if native_meta.get("unsupported_count") else [])+
                       ([f"{native_meta['v7_unprojected_raw_record_count']} V7 native source records are retained without reader projection; unsupported payload semantics remain held."]
                        if native_meta.get("v7_unprojected_raw_record_count") else [])+
                       ([f"{native_meta['v7_declared_framing_hold_count']} V7 native record lengths disagree with the declared framing; exact observed bytes retained, interpretation held."]
                        if native_meta.get("v7_declared_framing_hold_count") else [])+
                       (["V7 3D convenience geometry is not a complete source projection; original UOR vertex observations and raw records govern source review only."]
                        if isinstance(native_meta.get("format"),dict) and native_meta["format"].get("kind")=="V7" and native_meta["format"].get("dimension")==3 else [])+
                       ([f"{sum(native_meta['source_spline_scalar_record_counts'].values())} native B-spline knot/weight arrays retained with exact parent links; no reconstructed curve or quantity authority."]
                        if native_meta.get("source_spline_scalar_record_counts") else [])+
                       ([f"{native_meta['dimension_source_count']} type-33 dimension records retained; displayed dimension values not decoded."]
                        if native_meta.get("dimension_source_count") else [])+
                       ([f"{native_meta['v7_reference_source_count']} V7 source attachment records retained; original named external dependencies and raw transform/clip fields review-only, actual referenced geometry not loaded or certified."]
                        if native_meta.get("v7_reference_source_count") else [])+
                       (["Native V8 attachment/override records retained; external reference paths and transforms not qualified."]
                        if native_meta.get("raw_reference_attachment_record_count") else [])+
                       ([f"{native_meta['dimension_linear_candidate_count']} linear source geometry candidates retained; scaling/axis observed, displayed text and overrides remain unqualified."] if native_meta.get("dimension_linear_candidate_count") else [])+
                       ([f"{native_meta['dimension_linear_3d_raw_frame_count']} bounded 3D linear dimension raw frames retained; point roles, rotation, displayed value and overrides remain unqualified."] if native_meta.get("dimension_linear_3d_raw_frame_count") else [])+
                       ([f"{native_meta['dimension_angular_candidate_count']} ordered-ray angular candidates retained; displayed text and overrides remain unqualified."] if native_meta.get("dimension_angular_candidate_count") else [])+
                       ([f"{native_meta['source_level_entry_status_counts'].get('SOURCE_LEVEL_ENTRY_REVIEW_ONLY',0)} source level definitions retained; raw symbology is not effective rendering or visibility."] if native_meta.get("source_level_entry_status_counts") else [])+
                       ([f"{native_meta['source_level_symbology_status_counts'].get('SOURCE_LEVEL_SYMBOLOGY_LAYOUT_HELD',0)} source level symbology layouts held; names and IDs do not establish visual appearance."] if native_meta.get("source_level_symbology_status_counts",{}).get("SOURCE_LEVEL_SYMBOLOGY_LAYOUT_HELD") else [])+
                       ([f"{native_meta['source_element_level_binding_status_counts'].get('SOURCE_LEVEL_BINDING_HELD',0)} graphical level references unresolved or ambiguous; do not assign inherited or default levels."] if native_meta.get("source_element_level_binding_status_counts",{}).get("SOURCE_LEVEL_BINDING_HELD") else [])+
                       ([f"{native_meta['source_text_font_binding_status_counts'].get('SOURCE_FONT_BINDING_REVIEW_ONLY',0)} native text-to-font-table bindings retained; font names do not establish glyph mapping or displayed dimensions."] if native_meta.get("source_text_font_binding_status_counts") else [])+
                       ([f"{native_meta['source_text_font_binding_status_counts'].get('SOURCE_FONT_BINDING_HELD',0)} source font bindings unresolved."] if native_meta.get("source_text_font_binding_status_counts",{}).get("SOURCE_FONT_BINDING_HELD") else [])+
                       ([f"{native_meta['legacy_glyph_mapping_hold_count']} legacy text records have unverified font glyph mappings; retain original bytes and decoded candidate, do not treat as literal engineering values."] if native_meta.get("legacy_glyph_mapping_hold_count") else [])+
                       ([f"{native_meta['source_text_layout_font_counts'].get('UNRESOLVED_OR_AMBIGUOUS',0)} native text run/node font declarations unresolved; authored layout retained, glyph mapping not approved."] if native_meta.get("source_text_layout_font_counts",{}).get("UNRESOLVED_OR_AMBIGUOUS") else [])+
                       ([native_meta["decoded_record_hold"]] if native_meta.get("decoded_record_hold") else []),
                    "review_only": True,
                },
                success=True,
            )

        except Exception as exc:
            logger.exception("[DGNExtractor] Failed on %s", source_path)
            return ExtractionResult(
                success=True,
                diagnostics=[str(exc)],
                metadata={
                    "page_count": 0,
                    "char_count": 0,
                    "doc_id": doc_id,
                    "source_path": source_path,
                    "file_name": file_name,
                    "file_size": self._safe_size(source_path),
                    "dgn_status": "hold",
                    "partial": True,
                    "review_only": True,
                    "hold_reason": str(exc),
                },
            )

    # ------------------------------------------------------------------
    def _safe_size(self, path: str) -> int:
        try:
            return int(os.path.getsize(path))
        except Exception:
            return 0
