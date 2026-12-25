# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
import math
import os
import re
import hashlib
from typing import Any, Dict, List, Optional

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)


class DXFExtractor(BaseExtractor):
    """Deterministic DXF evidence extractor.

    Extracts drawing metadata, layer inventory, entity geometry, block
    definitions and insertions, and XREF references from a DXF file using
    ezdxf only. No semantic interpretation is performed; all values are
    surfaced as raw deterministic evidence.
    """

    maturity = "VERIFIED"

    # Deterministic entity-types that carry geometry attributes.
    GEOMETRY_TYPES = frozenset({
        "LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE",
        "TEXT", "MTEXT", "INSERT", "DIMENSION",
        "XLINE", "RAY", "SOLID", "TRACE", "POINT",
        "ELLIPSE", "SPLINE", "HELIX", "WIPEOUT",
        "MULTILEADER", "LEADER", "TOLERANCE", "HATCH",
        "VIEWPORT",
        "ATTRIB", "SEQEND", "VERTEX", "ATTDEF",
    })

    # Entity types that are NOT in the ENTITIES section (symbol tables, dictionaries, etc.)
    NON_ENTITIES_SECTION_TYPES = frozenset({
        "TABLE", "VPORT", "LTYPE", "LAYER", "STYLE", "APPID", "DIMSTYLE",
        "BLOCK_RECORD", "DICTIONARY", "XRECORD", "LAYOUT", "MATERIAL",
        "MLEADERSTYLE", "MLINESTYLE", "ACDBPLACEHOLDER", "SCALE",
        "VISUALSTYLE", "DICTIONARYVAR", "BLOCKLINEARPARAMETER",
        "BLOCKLINEARGRIP", "BLOCKGRIPLOCATIONCOMPONENT", "BLOCKSTRETCHACTION",
        "BLOCKALIGNMENTPARAMETER", "BLOCKALIGNMENTGRIP",
        "ACDB_DYNAMICBLOCKPROXYNODE", "SPATIAL_FILTER", "ACDBASSOCACTION",
        "ACDBASSOCNETWORK", "ACDBDETAILVIEWSTYLE", "ACDBSECTIONVIEWSTYLE",
        "TABLESTYLE", "CELLSTYLEMAP", "ACDBASSOCARRAYACTIONBODY",
        "ACDBASSOCDEPENDENCY", "ACDBASSOCVERTEXACTIONPARAM",
        "ACDB_HATCHSCALECONTEXTDATA_CLASS", "ACDB_MTEXTOBJECTCONTEXTDATA_CLASS",
        "ACDB_HATCHVIEWCONTEXTDATA_CLASS", "ACDB_DYNAMICBLOCKPURGEPREVENTER_VERSION",
        "ACAD_EVALUATION_GRAPH", "DBCOLOR", "RASTERVARIABLES", "WIPEOUTVARIABLES",
        "SORTENTSTABLE", "ACDBDICTIONARYWDFLT",
    })

    # Maximum entities before emitting PARTIAL diagnostic.
    ENTITY_CAP = 50_000

    # Layout block names that represent layout contents (not user-defined blocks).
    LAYOUT_BLOCK_NAMES = frozenset({
        "*Model_Space", "*Paper_Space", "*Paper_Space0",
    })

    def _count_entities_section_entities(self, doc) -> int:
        """Count all entities in the ENTITIES section using direct text parsing.
        
        This matches the independent truth generation methodology.
        Uses ezdxf's layout iteration which returns all layout-owned entities.
        """
        count = 0
        for layout in doc.layouts:
            count += len(list(layout))
        return count

    @property
    def id(self) -> str:
        return "dxf-extractor-v1"

    @property
    def version(self) -> str:
        return "1.4.1"

    @property
    def supported_extensions(self) -> List[str]:
        return [".dxf"]

    def extract(self, file_path: str, context: Optional[Dict[str, Any]] = None) -> ExtractionResult:
        context = context or {}
        abs_path = os.path.abspath(file_path or "")
        file_name = os.path.basename(abs_path)

        result = ExtractionResult()
        result.diagnostics.append(f"Processing {file_name}")

        if not os.path.exists(abs_path):
            result.success = False
            result.diagnostics.append(f"File not found: {abs_path}")
            logger.error("[DXFExtractor] File not found: %s", abs_path)
            return result

        try:
            import ezdxf  # local import — dependency gate
        except ImportError:
            result.success = False
            result.diagnostics.append("ezdxf is not installed")
            logger.error("[DXFExtractor] ezdxf not available")
            return result

        try:
            from src.engine.extractors.document_preflight import check_source_size,MAX_DXF_BYTES
            check_source_size(abs_path,MAX_DXF_BYTES,"DXF")
            doc = ezdxf.readfile(abs_path)
        except Exception as exc:
            result.success = False
            result.diagnostics.append(f"ezdxf read failed: {exc}")
            logger.error("[DXFExtractor] Failed to open %s: %s", abs_path, exc, exc_info=True)
            return result

        # ── Drawing-level metadata ────────────────────────────────────────
        drawing_rec = self._extract_drawing(doc, file_name, abs_path)
        result.records.append(drawing_rec)

        # ── Layer inventory ───────────────────────────────────────────────
        for layer_rec in self._extract_layers(doc, abs_path):
            result.records.append(layer_rec)

        # ── All layout entities ───────────────────────────────────────────
        cap_reached = False
        entity_count = 0
        unsupported: Dict[str, int] = {}

        for layout in doc.layouts:
            layout_name = layout.name
            is_modelspace = getattr(layout, "is_modelspace", False)
            for idx, ent in enumerate(layout):
                if entity_count >= self.ENTITY_CAP:
                    cap_reached = True
                    break
                entity_count += 1
                try:
                    rec = self._extract_entity(ent, abs_path, doc, layout_name)
                    if rec is not None:
                        result.records.append(rec)
                except Exception as exc:
                    etype = ent.dxftype() or "UNKNOWN"
                    logger.warning(
                        "[DXFExtractor] Entity %s at index %d in layout '%s' failed: %s",
                        etype, idx, layout_name, exc, exc_info=True,
                    )
                    result.diagnostics.append(f"Entity {etype}#{idx} in layout '{layout_name}' extract error: {exc}")
                    unsupported[etype] = unsupported.get(etype, 0) + 1
            if cap_reached:
                break

        # ── Unsupported entity summary ───────────────────────────────────
        for etype, count in sorted(unsupported.items()):
            result.records.append({
                "type": "dxf_unsupported",
                "data": {"entity_type": etype, "count": count, "source_file": abs_path},
            })

        # ── Block definitions ────────────────────────────────────────────
        for blk_rec in self._extract_blocks(doc, abs_path):
            result.records.append(blk_rec)
        self._link_dimension_display_text(result.records)

        # ── Orphan entities from direct ENTITIES section parsing ──────────
        # Collect handles of already-extracted entities for deduplication
        extracted_handles = set()
        for rec in result.records:
            h = rec.get("data", {}).get("handle", "")
            if h:
                extracted_handles.add(h)

        for ent in doc.entitydb.values():
            if ent.is_alive and ent.dxftype() in ("VERTEX","ATTRIB","SEQEND"):
                owner=ent.dxf.get("owner")
                if owner in extracted_handles and ent.dxf.handle:
                    extracted_handles.add(ent.dxf.handle)

        # Parse ENTITIES section directly to find orphans
        orphan_records = []
        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                dxf_content = f.read(MAX_DXF_BYTES+1)
                if len(dxf_content)>MAX_DXF_BYTES:raise ValueError("DXF text exceeds local input budget")
            orphan_records = self._parse_entities_section(
                dxf_content, abs_path, extracted_handles
            )
            for rec in orphan_records:
                result.records.append(rec)
        except Exception as exc:
            logger.warning("[DXFExtractor] Orphan entity parsing failed: %s", exc)

        # XREF declarations already exist in native block records. Never
        # probe document-authored paths, and do not create phantom modelspace
        # objects for declarations. Independently scanned sources can be
        # reconciled later with explicit engineer review.
        xrefs=[r["data"] for r in result.records if r["type"]=="dxf_block" and r["data"].get("is_xref")]

        # ── Status ───────────────────────────────────────────────────────
        layout_count = len(list(doc.layouts))
        entities_section_count = self._count_entities_section_entities(doc)
        # Add orphan count to entity_count
        orphan_count = len(orphan_records) if 'orphan_records' in dir() else 0
        result.metadata.update({
            "source_file": abs_path,
            "file_name": file_name,
            "entity_count": entities_section_count + orphan_count,
            "layout_entity_count": entity_count,
            "layout_source_entity_count": entities_section_count,
            "orphan_entity_count": orphan_count,
            "drawing_version": str(doc.header.get("$ACADVER", "")),
            "units": str(doc.header.get("$INSUNITS", 0)),
            "insunits": int(doc.header.get("$INSUNITS", 0)),
            "measurement_system": int(doc.header.get("$MEASUREMENT", 0)),
            "cap_reached": cap_reached,
            "layout_count": layout_count,
        })

        # A run can finish successfully while leaving source entities unread.
        # Disposition is PARTIAL, not an engineering accuracy percentage.
        holds=[]
        if xrefs:
            holds.append("Authored XREF paths retained; referenced files not followed or verified")
        result.metadata["xref_declaration_count"]=len(xrefs)
        if cap_reached:
            holds.append("Layout entity cap reached")
        if unsupported:
            holds.append("One or more layout entities could not be read")
        if any(isinstance(r.get("data"),dict) and r["data"].get("error") for r in result.records):
            holds.append("One or more record geometry fields could not be read")
        if any(isinstance(r.get("data"),dict) and isinstance(r["data"].get("vertex_count"),int)
               and isinstance(r["data"].get("vertices"),list)
               and r["data"]["vertex_count"]>len(r["data"]["vertices"]) for r in result.records):
            holds.append("Polyline vertices truncated by supported record budget")
        result.metadata.update({"partial":bool(holds),"coverage_holds":holds})

        if cap_reached:
            result.diagnostics.append(
                f"Entity cap reached at {self.ENTITY_CAP}; extraction is PARTIAL "
                f"({entity_count} of {self.ENTITY_CAP} processed)."
            )
        elif not result.diagnostics or result.diagnostics == [f"Processing {file_name}"]:
            result.diagnostics.append("Extraction completed successfully")
        else:
            result.diagnostics.append("Extraction completed with warnings")

        result.success = True
        return result

    # ──────────────────────────────────────────────────────────────────────
    # Internal helpers
    # ──────────────────────────────────────────────────────────────────────

    def _extract_drawing(
        self, doc, file_name: str, abs_path: str
    ) -> Dict[str, Any]:
        msp = doc.modelspace()
        extents = None
        try:
            extents = msp.extents()
        except Exception:
            pass

        layout_names = doc.layout_names()
        layer_names = [str(l.dxf.name) for l in doc.layers]

        # Count entities by type across ALL layouts (fast, no geometry).
        type_counts: Dict[str, int] = {}
        modelspace_counts: Dict[str, int] = {}
        for entity in msp:
            kind=entity.dxftype() or "UNKNOWN"
            modelspace_counts[kind]=modelspace_counts.get(kind,0)+1
        total_entity_count = 0
        for layout in doc.layouts:
            for e in layout:
                t = e.dxftype() or "UNKNOWN"
                type_counts[t] = type_counts.get(t, 0) + 1
                total_entity_count += 1

        return {
            "type": "dxf_drawing",
            "data": {
                "source_file": abs_path,
                "file_name": file_name,
                "drawing_version": str(doc.header.get("$ACADVER", "")),
                "created": str(doc.header.get("$CREATED", "")),
                "modified": str(doc.header.get("$LASTMODIFIED", "")),
                "units": str(doc.header.get("$INSUNITS", 0)),
            "insunits": int(doc.header.get("$INSUNITS", 0)),
            "measurement_system": int(doc.header.get("$MEASUREMENT", 0)),
                "modelspace_entity_count": len(msp),
                "modelspace_entity_counts": modelspace_counts,
                "total_entity_count": total_entity_count,
                "total_entity_types": len(type_counts),
                "entity_type_counts": type_counts,
                "layout_count": len(layout_names),
                "layout_names": layout_names[:50],
                "layer_count": len(layer_names),
                "extents": (
                    {
                        "min_x": float(extents.minx),
                        "min_y": float(extents.miny),
                        "max_x": float(extents.maxx),
                        "max_y": float(extents.maxy),
                    }
                    if extents is not None
                    else None
                ),
                "has_modelspace": True,
                "has_tables": hasattr(doc, "tables"),
            },
        }

    def _extract_layers(self, doc, abs_path: str) -> List[Dict[str, Any]]:
        records = []
        for layer in doc.layers:
            try:
                layer_name = str(layer.dxf.name)
                color = getattr(layer.dxf, "color", None)
                linetype = str(getattr(layer.dxf, "linetype", ""))
                frozen = layer.is_frozen()
                locked = layer.is_locked()
                on = layer.is_on()
            except Exception as exc:
                layer_name = "??"
                color = None
                linetype = ""
                frozen = False
                locked = False
                on = True
                logger.debug(
                    "[DXFExtractor] Layer read partial: %s", exc
                )

            records.append({
                "type": "dxf_layer",
                "data": {
                    "source_file": abs_path,
                    "layer_name": layer_name,
                    "color": int(color) if color is not None else None,
                    "linetype": linetype or None,
                    "frozen": frozen,
                    "locked": locked,
                    "on": on,
                },
            })
        return records

    def _extract_entity(
        self, ent, abs_path: str, doc, layout_name: str = "modelspace"
    ) -> Optional[Dict[str, Any]]:
        etype = ent.dxftype()
        if etype is None:
            return None

        _h = getattr(ent.dxf, "handle", "")
        if not _h:
            _d = dict(ent.dxf.__dict__)
            _k = sorted(_d.keys())
            _v = [_d[k] for k in _k]
            _h = __import__("hashlib").sha1(str((abs_path, etype, _k, _v)).encode()).hexdigest()[:12]
        handle = _h
        layer = str(getattr(ent.dxf, "layer", "0"))
        # ACAD_TABLE and other DXFTagStorage wrappers can expose a default
        # namespace layer even though the actual common-entity subclass
        # retained by ezdxf contains a different source group 8.
        layer_receipt = self._tag_storage_layer(ent, layer)
        if layer_receipt is not None:
            layer = layer_receipt.get("source_layer", "")

        base = {
            "type": f"dxf_{etype.lower()}",
            "data": {
                "handle": handle,
                "entity_type": etype,
                "layer": layer,
                "layout": layout_name,
                "source_file": abs_path,
            },
        }

        if layer_receipt is not None:
            base["data"]["source_layer_observation"] = layer_receipt
            if layer_receipt["status"] != "SOURCE_COMMON_ENTITY_LAYER":
                base["data"]["error"] = "Common-entity source layer is missing or ambiguous"

        if etype == "LINE":
            try:
                s = ent.dxf.start
                e = ent.dxf.end
                base["data"].update({
                    "start_x": float(s.x if hasattr(s, "x") else s[0]),
                    "start_y": float(s.y if hasattr(s, "y") else s[1]),
                    "start_z": float(s.z if hasattr(s, "z") else (s[2] if len(s) > 2 else 0.0)),
                    "end_x": float(e.x if hasattr(e, "x") else e[0]),
                    "end_y": float(e.y if hasattr(e, "y") else e[1]),
                    "end_z": float(e.z if hasattr(e, "z") else (e[2] if len(e) > 2 else 0.0)),
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "CIRCLE":
            try:
                c = ent.dxf.center
                base["data"].update({
                    "center_x": float(c.x if hasattr(c, "x") else c[0]),
                    "center_y": float(c.y if hasattr(c, "y") else c[1]),
                    "center_z": float(c.z if hasattr(c, "z") else (c[2] if len(c) > 2 else 0.0)),
                    "radius": float(ent.dxf.radius),
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "ARC":
            try:
                c = ent.dxf.center
                base["data"].update({
                    "center_x": float(c.x if hasattr(c, "x") else c[0]),
                    "center_y": float(c.y if hasattr(c, "y") else c[1]),
                    "center_z": float(c.z if hasattr(c, "z") else (c[2] if len(c) > 2 else 0.0)),
                    "radius": float(ent.dxf.radius),
                    "start_angle_deg": float(ent.dxf.start_angle),
                    "end_angle_deg": float(ent.dxf.end_angle),
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "LWPOLYLINE":
            try:
                # Native lightweight-polyline tuples are x,y,start width,end
                # width,bulge, NOT x,y,z. All vertices lie in the entity OCS at
                # its declared elevation. Retain source arcs/widths separately.
                elevation = float(ent.dxf.elevation)
                extrusion = ent.dxf.extrusion
                points = [{"x": float(x), "y": float(y), "z": elevation,
                           "start_width": float(start), "end_width": float(end),
                           "bulge": float(bulge)}
                          for x, y, start, end, bulge in ent.get_points("xyseb")]
                base["data"].update({
                    "vertex_count": len(points), "vertices": points[:1000],
                    "closed": bool(ent.closed), "coordinate_frame": "DXF_OCS",
                    "elevation": elevation, "constant_width": float(ent.dxf.const_width),
                    "extrusion": [float(extrusion.x), float(extrusion.y), float(extrusion.z)],
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "POLYLINE":
            try:
                points = []
                for vertex in ent.vertices:
                    loc=vertex.dxf.location
                    points.append({"x":float(loc.x),"y":float(loc.y),"z":float(loc.z),
                                   "handle":str(vertex.dxf.handle),"start_width":float(vertex.dxf.start_width),
                                   "end_width":float(vertex.dxf.end_width),"bulge":float(vertex.dxf.bulge),
                                   "flags":int(vertex.dxf.flags)})
                base["data"].update({"vertex_count":len(points),"vertices":points[:1000],
                    "closed":bool(ent.is_closed),"polyline_mode":ent.get_mode(),"flags":int(ent.dxf.flags),
                    "coordinate_frame":"DXF_OCS" if ent.is_2d_polyline else "DXF_WCS",
                    "elevation":list(map(float,ent.dxf.elevation)),"extrusion":list(map(float,ent.dxf.extrusion)),
                    "default_start_width":float(ent.dxf.default_start_width),
                    "default_end_width":float(ent.dxf.default_end_width)})
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "TEXT":
            try:
                p = ent.dxf
                base["data"].update({
                    "text": str(p.text) if p.text else "",
                    "x": float(p.insert.x),
                    "y": float(p.insert.y),
                    "z": float(p.insert.z),
                    "rotation_deg": float(getattr(p, "rotation", 0.0)),
                    "height": float(getattr(p, "height", 0.0)),
                    "style": str(getattr(p, "style", "")),
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "MTEXT":
            # Literal text is independent of optional layout attributes.
            # DXF group 41 (reference rectangle width) can legally be absent.
            try:
                raw_text = str(ent.text or "")
                base["data"].update({"text":raw_text,"raw_text":raw_text,"text_length":len(raw_text)})
                p = ent.dxf
                base["data"].update({
                    "plain_text":ent.plain_text(),
                    "x": float(p.insert.x), "y": float(p.insert.y), "z": float(p.insert.z),
                    "rotation_deg": float(ent.get_rotation()), "rotation_source": "TEXT_DIRECTION" if p.hasattr("text_direction") else "ROTATION",
                    "text_direction":list(map(float,p.text_direction)) if p.hasattr("text_direction") else None,
                    "extrusion":list(map(float,p.extrusion)), "width":float(p.width) if p.width is not None else None,
                    "width_status":"SOURCE_SPECIFIED" if p.hasattr("width") and p.width is not None else "NOT_SPECIFIED",
                    "height":float(p.char_height), "style":str(p.style),
                    "attachment_point":int(p.attachment_point), "flow_direction":int(p.flow_direction),
                    "line_spacing_style":int(p.line_spacing_style), "line_spacing_factor":float(p.line_spacing_factor),
                    "text_length":len(raw_text),
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "INSERT":
            try:
                p = ent.dxf
                ins_pt = p.insert
                if len(ent.attribs)>1000:raise ValueError("INSERT attribute budget exceeded")
                attrs=[self._extract_entity(attr,abs_path,doc,layout_name)["data"] for attr in ent.attribs]
                if any(a.get("error") for a in attrs):raise ValueError("INSERT attributes incomplete")
                for attr in attrs:attr.pop("source_file",None)
                base["data"].update({
                    "block_name":str(p.name),"insert_x":float(ins_pt.x),"insert_y":float(ins_pt.y),"insert_z":float(ins_pt.z),
                    "rotation_deg":float(p.rotation),"xscale":float(p.xscale),"yscale":float(p.yscale),"zscale":float(p.zscale),
                    "row_count":int(p.row_count),"column_count":int(p.column_count),
                    "row_spacing":float(p.row_spacing),"column_spacing":float(p.column_spacing),
                    "extrusion":list(map(float,p.extrusion)),"coordinate_frame":"DXF_OCS",
                    "attributes":attrs,"attribute_count":len(attrs),"engineering_authority":"REVIEW_ONLY",
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "DIMENSION":
            try:
                p = ent.dxf
                code = int(p.dimtype)
                kind = code & 15
                names = {0: "ROTATED_LINEAR", 1: "ALIGNED_LINEAR", 2: "ANGULAR",
                         3: "DIAMETER", 4: "RADIUS", 5: "ANGULAR_3PT", 6: "ORDINATE"}
                points = {}
                for attr in ("defpoint", "defpoint2", "defpoint3", "defpoint4", "defpoint5", "text_midpoint"):
                    if p.hasattr(attr):
                        v = p.get(attr)
                        points[attr] = [float(v.x), float(v.y), float(v.z)]
                recorded = float(p.actual_measurement) if p.hasattr("actual_measurement") else None
                derived = None
                derived_vector = None
                try:
                    value = ent.get_measurement()
                    if isinstance(value, (int, float)) and math.isfinite(value):
                        derived = float(value)
                    elif hasattr(value, "xyz"):
                        derived_vector = [float(v) for v in value.xyz]
                except (TypeError, ValueError, AttributeError, ZeroDivisionError):
                    pass
                if recorded is not None and not math.isfinite(recorded):
                    recorded = None
                same = recorded is not None and derived is not None and math.isclose(recorded, derived, rel_tol=1e-9, abs_tol=1e-9)
                if same:
                    measurement, status = recorded, "SOURCE_AND_GEOMETRY_AGREE"
                elif recorded is not None and derived is not None:
                    measurement, status = None, "SOURCE_GEOMETRY_CONFLICT_HOLD"
                elif recorded is not None:
                    measurement, status = recorded, "SOURCE_RECORDED_ONLY"
                elif derived is not None:
                    measurement, status = derived, "GEOMETRY_DERIVED_ONLY"
                else:
                    measurement, status = None, "SCALAR_UNAVAILABLE"
                unit_code = int(doc.header.get("$INSUNITS", 0))
                base["data"].update({
                    "dimension_type": names.get(kind, "UNKNOWN"),
                    "dimtype_code": code, "dimension_kind_code": kind,
                    "dimension_flags": {"anonymous_geometry_block": bool(code & 32),
                                        "ordinate_x": bool(code & 64) if kind == 6 else None,
                                        "user_text_position": bool(code & 128)},
                    "measurement": measurement, "measurement_status": status,
                    "source_recorded_measurement": recorded,
                    "geometry_derived_measurement": derived,
                    "geometry_derived_ordinate_vector": derived_vector,
                    "measurement_unit": "degrees" if kind in (2, 5) else f"DXF_INSUNITS_{unit_code}" if unit_code else "DRAWING_UNITS_UNSPECIFIED",
                    "definition_points": points, "angle_deg": float(p.angle) if p.hasattr("angle") else None,
                    "text_override": str(p.text) if p.hasattr("text") else None,
                    "dimstyle": str(p.dimstyle), "geometry_block": str(p.geometry) if p.hasattr("geometry") else None,
                    "engineering_authority": "REVIEW_ONLY",
                })
                for attr in ("defpoint", "defpoint2"):
                    if attr in points:
                        base["data"].update({f"{attr}_{axis}": points[attr][i] for i, axis in enumerate("xyz")})
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "HATCH":
            try:
                p = ent.dxf
                from ezdxf.entities.boundary_paths import PolylinePath, EdgePath
                edge_fields = {
                    "LineEdge": ("start", "end"),
                    "ArcEdge": ("center", "radius", "start_angle", "end_angle", "ccw"),
                    "EllipseEdge": ("center", "major_axis", "ratio", "start_angle", "end_angle", "ccw"),
                    "SplineEdge": ("degree", "rational", "periodic", "knot_values", "control_points",
                                   "fit_points", "weights", "start_tangent", "end_tangent"),
                }
                def native(value):
                    if value is None or isinstance(value, (str, bool, int, float)):
                        return value
                    if isinstance(value, (list, tuple)) or hasattr(value, "__iter__"):
                        return [native(v) for v in value]
                    raise ValueError("Unsupported native hatch field")
                boundaries = []
                total = 0
                for path in ent.paths.paths:
                    raw = {"path_type_flags": int(path.path_type_flags),
                           "source_boundary_handles": list(path.source_boundary_objects)}
                    if isinstance(path, PolylinePath):
                        raw.update({"path_type": "POLYLINE", "closed": bool(path.is_closed),
                                    "vertices": [[float(x), float(y), float(bulge)] for x,y,bulge in path.vertices]})
                        total += len(path.vertices)
                    elif isinstance(path, EdgePath):
                        edges = []
                        for edge in path.edges:
                            kind = type(edge).__name__
                            if kind not in edge_fields:
                                raise ValueError("Unsupported native hatch edge: "+kind)
                            edges.append({"edge_type":kind, **{k:native(getattr(edge,k)) for k in edge_fields[kind]}})
                            total += 1 + len(getattr(edge,"control_points",[])) + len(getattr(edge,"fit_points",[]))
                        raw.update({"path_type":"EDGE", "edges":edges})
                    else:
                        raise ValueError("Unsupported native hatch boundary path")
                    if total > 10000 or len(boundaries)>=1000:
                        raise ValueError("Native hatch boundary review budget exceeded")
                    boundaries.append(raw)
                if ent.gradient is not None:
                    # Gradient fill has different source semantics; keep explicit
                    # coverage hold instead of asserting pattern equality.
                    base["data"]["error"] = "HATCH gradient fields require separate source qualification"
                base["data"].update({
                    "coordinate_frame":"DXF_OCS", "elevation": native(p.elevation), "extrusion":native(p.extrusion),
                    "pattern_name":str(p.pattern_name), "solid_fill":bool(p.solid_fill),
                    "associative":bool(p.associative), "hatch_style":int(p.hatch_style),
                    "pattern_type":int(p.pattern_type), "pattern_angle":float(p.pattern_angle),
                    "pattern_scale":float(p.pattern_scale), "pattern_double":bool(p.pattern_double),
                    "boundary_paths":boundaries, "pattern_lines":native(ent.pattern.as_list()) if ent.pattern else [],
                    "seed_points":native(ent.seeds), "engineering_authority":"REVIEW_ONLY",
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "VIEWPORT":
            try:
                p = ent.dxf
                base["data"].update({
                    "center_x": float(p.center.x) if hasattr(p.center, "x") else float(p.center[0]),
                    "center_y": float(p.center.y) if hasattr(p.center, "y") else float(p.center[1]),
                    "width": float(p.width),
                    "height": float(p.height),
                    "view_center_x": float(p.view_center_point.x) if hasattr(p.view_center_point, "x") else float(p.view_center_point[0]),
                    "view_center_y": float(p.view_center_point.y) if hasattr(p.view_center_point, "y") else float(p.view_center_point[1]),
                    "view_height": float(p.view_height),
                    "aspect_ratio": float(p.aspect_ratio) if hasattr(p, "aspect_ratio") else None,
                    "lens_length": float(p.lens_length) if hasattr(p, "lens_length") else None,
                    "front_clip": float(p.front_clip) if hasattr(p, "front_clip") else None,
                    "back_clip": float(p.back_clip) if hasattr(p, "back_clip") else None,
                    "view_mode": int(p.view_mode) if hasattr(p, "view_mode") else None,
                    "circle_zoom": float(p.circle_zoom) if hasattr(p, "circle_zoom") else None,
                    "fast_zoom": float(p.fast_zoom) if hasattr(p, "fast_zoom") else None,
                    "ucs_icon": int(p.ucs_icon) if hasattr(p, "ucs_icon") else None,
                    "snap_base_x": float(p.snap_base_point.x) if hasattr(p.snap_base_point, "x") else float(p.snap_base_point[0]),
                    "snap_base_y": float(p.snap_base_point.y) if hasattr(p.snap_base_point, "y") else float(p.snap_base_point[1]),
                    "grid_spacing_x": float(p.grid_spacing.x) if hasattr(p.grid_spacing, "x") else float(p.grid_spacing[0]),
                    "grid_spacing_y": float(p.grid_spacing.y) if hasattr(p.grid_spacing, "y") else float(p.grid_spacing[1]),
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype in ("SOLID", "TRACE"):
            try:
                points = []
                for i in range(4):
                    pt = getattr(ent.dxf, f"vtx{i}", None)
                    if pt is not None:
                        points.append({
                            "x": float(pt.x) if hasattr(pt, "x") else float(pt[0]),
                            "y": float(pt.y) if hasattr(pt, "y") else float(pt[1]),
                            "z": float(pt.z) if hasattr(pt, "z") else float(pt[2]) if len(pt) > 2 else 0.0,
                        })
                base["data"]["points"] = points
                base["data"]["vertex_count"] = len(points)
                if len(points) != 4:
                    raise ValueError("Missing native SOLID/TRACE vertex slot")
                base["data"].update({"extrusion":list(map(float,ent.dxf.extrusion)),
                                     "coordinate_frame":"DXF_OCS","engineering_authority":"REVIEW_ONLY"})
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "POINT":
            try:
                p = ent.dxf.location
                base["data"].update({
                    "x": float(p.x) if hasattr(p, "x") else float(p[0]),
                    "y": float(p.y) if hasattr(p, "y") else float(p[1]),
                    "z": float(p.z) if hasattr(p, "z") else float(p[2]) if len(p) > 2 else 0.0,
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "ELLIPSE":
            try:
                p=ent.dxf
                base["data"].update({"center":list(map(float,p.center)),
                    "major_axis":list(map(float,p.major_axis)), "extrusion":list(map(float,p.extrusion)),
                    "ratio":float(p.ratio),"start_param":float(p.start_param),"end_param":float(p.end_param),
                    "coordinate_frame":"DXF_WCS","engineering_authority":"REVIEW_ONLY"})
            except Exception as exc:
                base["data"]["error"]=f"geometry_read_error: {exc}"

        elif etype == "SPLINE":
            try:
                p=ent.dxf
                if sum(map(len,(ent.control_points,ent.fit_points,ent.knots,ent.weights)))>10000:
                    raise ValueError("Native spline record budget exceeded")
                base["data"].update({"degree":int(p.degree),"flags":int(p.flags),
                    "control_points":[list(map(float,v)) for v in ent.control_points],
                    "fit_points":[list(map(float,v)) for v in ent.fit_points],
                    "knots":list(map(float,ent.knots)),"weights":list(map(float,ent.weights)),
                    "start_tangent":list(map(float,p.start_tangent)) if p.hasattr("start_tangent") else None,
                    "end_tangent":list(map(float,p.end_tangent)) if p.hasattr("end_tangent") else None,
                    "coordinate_frame":"DXF_WCS","engineering_authority":"REVIEW_ONLY"})
            except Exception as exc:
                base["data"]["error"]=f"geometry_read_error: {exc}"

        elif etype in ("RAY","XLINE"):
            try:
                p=ent.dxf
                base["data"].update({"start":list(map(float,p.start)),
                    "unit_vector":list(map(float,p.unit_vector)),
                    "coordinate_frame":"DXF_WCS","engineering_authority":"REVIEW_ONLY"})
            except Exception as exc:
                base["data"]["error"]=f"geometry_read_error: {exc}"

        elif etype in ("WIPEOUT","MULTILEADER","LEADER","TOLERANCE","HELIX"):
            self._retain_unsupported(ent,base["data"],doc)
            if etype == "MULTILEADER":
                self._retain_multileader_note(ent,base["data"])

        elif etype in ("ATTRIB", "ATTDEF"):
            try:
                p = ent.dxf
                base["data"].update({
                    "tag": str(p.tag) if hasattr(p, "tag") else "",
                    "prompt": str(p.prompt) if hasattr(p, "prompt") else "",
                    "value": str(p.text) if p.hasattr("text") else "",
                    "raw_text": str(p.text) if p.hasattr("text") else "",
                    "flags": int(p.flags),
                    "x": float(p.insert.x) if hasattr(p.insert, "x") else float(p.insert[0]),
                    "y": float(p.insert.y) if hasattr(p.insert, "y") else float(p.insert[1]),
                    "z": float(p.insert.z) if hasattr(p.insert, "z") else float(p.insert[2]) if len(p.insert) > 2 else 0.0,
                    "height": float(p.height) if hasattr(p, "height") else 0.0,
                    "rotation_deg": float(getattr(p, "rotation", 0.0)),
                    "style": str(getattr(p, "style", "")),
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "SEQEND":
            try:
                base["data"]["notes"] = "SEQEND marker entity; metadata only."
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        elif etype == "VERTEX":
            try:
                p = ent.dxf
                base["data"].update({
                    "x": float(p.location.x) if hasattr(p.location, "x") else float(p.location[0]),
                    "y": float(p.location.y) if hasattr(p.location, "y") else float(p.location[1]),
                    "z": float(p.location.z) if hasattr(p.location, "z") else float(p.location[2]) if len(p.location) > 2 else 0.0,
                    "start_width": float(getattr(p, "start_width", 0.0)),
                    "end_width": float(getattr(p, "end_width", 0.0)),
                    "bulge": float(getattr(p, "bulge", 0.0)),
                    "flags": int(getattr(p, "flags", 0)),
                })
            except Exception as exc:
                base["data"]["error"] = f"geometry_read_error: {exc}"

        else:
            self._retain_unsupported(ent,base["data"],doc)

        return base

    @staticmethod
    def _tag_storage_layer(ent, decoded_layer):
        """Group 8 belongs to AcDbEntity, not table/cell/embedded data.

        Read the actual preserved parsed subclass, not the export or an
        assumed layer zero. A source layer is not geometry authority.
        """
        from ezdxf.entities.dxfentity import DXFTagStorage
        if not isinstance(ent, DXFTagStorage):
            return None
        subclasses = getattr(getattr(ent, "xtags", None), "subclasses", ())
        matches = [(i, tags) for i,tags in enumerate(subclasses)
                   if tags and tags[0].code == 100 and tags[0].value == "AcDbEntity"]
        observations = [{"subclass_index":i,"tag_index":j,"group_code":8,"value":tag.value}
                        for i,tags in matches for j,tag in enumerate(tags) if tag.code==8]
        receipt = {"basis":"EZDXF_PRESERVED_COMMON_ENTITY_TAGS_NOT_EXPORT",
                   "subclass":"AcDbEntity","namespace_layer":decoded_layer,
                   "observations":observations,"status":"SOURCE_LAYER_HELD",
                   "engineering_authority":"NONE"}
        if len(matches)==1 and len(observations)==1:
            value=observations[0]["value"]
            if isinstance(value,str) and value.strip():
                receipt.update({"source_layer":value,"status":"SOURCE_COMMON_ENTITY_LAYER"})
        return receipt

    @staticmethod
    def _retain_multileader_note(ent,data):
        """Expose decoded authored MTEXT payload, independently of leader geometry.

        Group 304 is overloaded inside LEADER_LINE; only a unique text value
        in the outer CONTEXT_DATA before any LEADER is eligible. Raw tags
        remain untouched, and the text is explicitly review-only.
        """
        data["multileader_note_status"]="SOURCE_NOTE_HELD"
        try:
            tags=data.get("decoded_tags",[])
            starts=[i for i,(code,value) in enumerate(tags) if code==300 and value=="CONTEXT_DATA{"]
            ends=[i for i,(code,value) in enumerate(tags) if code==301 and value=="}"]
            if len(starts)!=1 or len(ends)!=1 or starts[0]>=ends[0]:
                return
            start,end=starts[0],ends[0]
            first_leader=next((i for i in range(start+1,end) if tags[i]==[302,"LEADER{"]),end)
            values=[(i,value) for i,(code,value) in enumerate(tags[start+1:first_leader],start+1) if code==304]
            text_flags=[value for code,value in tags[start+1:first_leader] if code==290]
            mtext=getattr(ent.context,"mtext",None)
            if not mtext:
                data["multileader_note_status"]="NO_DECODED_MTEXT"
                return
            if len(values)!=1 or text_flags!=[1]:
                return
            ordinal,raw=values[0]
            if not isinstance(raw,str) or not raw or len(raw)>100000 or raw!=mtext.default_content:
                return
            from ezdxf.tools.text import plain_mtext
            data["multileader_note"]={"raw_text":raw,"plain_text":plain_mtext(raw),
                "decoded_tag_ordinal":ordinal,"decoded_tag_code":304,
                "source_basis":"DECODED_MTEXT_CONTEXT_AND_GROUP_304_AGREE",
                "engineering_authority":"REVIEW_ONLY"}
            data["multileader_note_status"]="LITERAL_TEXT_REVIEW_ONLY"
        except (AttributeError,TypeError,ValueError,IndexError):
            return

    @staticmethod
    def _retain_unsupported(ent,data,doc):
        # Decoded tag export is a review aid, not a byte-identical substitute
        # for the archived original. Never silently promote it to geometry.
        data["coverage_status"]="NATIVE_GEOMETRY_UNINTERPRETED"
        data["error"]="Unsupported native geometry: "+str(ent.dxftype())
        try:
            from ezdxf.lldxf.tagwriter import TagCollector
            collector=TagCollector(dxfversion=doc.dxfversion,optional=False)
            ent.export_dxf(collector)
            if len(collector.tags)>10000:
                data["raw_tag_hold"]="Decoded tag budget exceeded; consult archived original"
                return
            data["decoded_tags"]=[[int(t.code),t.value if isinstance(t.value,(str,int,float)) else str(t.value)] for t in collector.tags]
            data["decoded_tag_basis"]="EZDXF_EXPORT_NOT_ORIGINAL_BYTES"
        except Exception as exc:
            data["raw_tag_hold"]="Decoded tags unavailable; consult archived original: "+str(exc)

    @staticmethod
    def _link_dimension_display_text(records):
        """Connect native referenced dimension graphics, never invent a value."""
        from collections import Counter
        blocks={}
        for r in records:
            if r.get("type")=="dxf_block":
                b=r["data"]
                blocks.setdefault(b.get("block_name"),[]).append(b)
        dims=[r["data"] for r in records if r.get("data",{}).get("entity_type")=="DIMENSION"]
        refs=Counter(d.get("geometry_block") for d in dims)
        for d in dims:
            name=d.get("geometry_block")
            d["source_display_observations"]=[]
            d["source_display_status"]="SOURCE_DISPLAY_UNQUALIFIED"
            linked=blocks.get(name,[])
            if (not name or len(linked)!=1 or refs[name]!=1
                    or not (d.get("dimension_flags") or {}).get("anonymous_geometry_block")):
                continue
            block=linked[0]
            if block.get("is_xref") or not (int(block.get("flags",0))&1):
                continue
            entries=block.get("definition_entities",[])
            complete=not block.get("error") and len(entries)==block.get("entity_count")
            labels=[]
            for ent in entries:
                if ent.get("entity_type") not in ("TEXT","MTEXT"):continue
                literal=ent.get("raw_text",ent.get("text"))
                if not isinstance(literal,str) or not literal.strip() or not ent.get("handle"):
                    complete=False;continue
                labels.append({"dimension_handle":d["handle"],"block_name":name,"block_handle":block.get("block_handle"),
                               "text_handle":ent["handle"],"literal":literal,
                               "text_type":ent["entity_type"],"layer":ent.get("layer"),
                               "block_local_insertion":[ent.get("x"),ent.get("y"),ent.get("z")],
                               "coordinate_frame":"DXF_BLOCK_LOCAL",
                               "engineering_authority":"REVIEW_ONLY"})
            d["source_display_observations"]=labels
            if complete and len(labels)==1:
                d["source_display_status"]="SINGLE_SOURCE_BLOCK_TEXT_REVIEW_ONLY"
            elif labels:
                d["source_display_status"]="MULTIPLE_OR_PARTIAL_BLOCK_TEXT_REVIEW_ONLY"

    def _extract_blocks(self, doc, abs_path: str) -> List[Dict[str, Any]]:
        records = []
        total = 0
        for blk_layout in doc.blocks:
            if blk_layout.is_any_layout:
                continue
            name = str(blk_layout.name)
            block = blk_layout.block.dxf
            data={"source_file":abs_path,"block_name":name,"block_handle":str(block.handle),
                  "base_point":list(map(float,block.base_point)),"flags":int(block.flags),
                  "xref_path":str(block.xref_path) if block.hasattr("xref_path") else "",
                  "entity_count":len(blk_layout),"insert_references":sum(e.dxftype()=="INSERT" for e in blk_layout),
                  "is_xref":bool(int(block.flags)&12),"definition_entities":[],"engineering_authority":"REVIEW_ONLY"}
            if data["is_xref"]:data["xref_resolution_status"]="AUTHORED_REFERENCE_NOT_FOLLOWED"
            for ent in blk_layout:
                if total >= self.ENTITY_CAP or len(data["definition_entities"])>=5000:
                    data["error"]="Block entity capture budget exceeded";break
                try:
                    record=self._extract_entity(ent,abs_path,doc,"BLOCK:"+name)
                    if record is None:raise ValueError("Block record unavailable")
                    nested=record["data"];nested.pop("source_file",None)
                    data["definition_entities"].append(nested)
                    total+=1
                    if record["data"].get("error"): data["error"]="One or more block entity fields unread"
                except Exception as exc:
                    data["error"]=f"Block entity read failed: {exc}"
            records.append({"type":"dxf_block","data":data})
        return records

    def _parse_entities_section(
        self, content: str, abs_path: str, extracted_handles: set
    ) -> List[Dict[str, Any]]:
        """Retain original ASCII tags for entities omitted from layout decoding."""
        records=[]
        lines=content.splitlines()
        in_entities=False
        current=None
        def flush():
            if not current or not current.get("handle") or current["handle"] in extracted_handles:
                return
            # Linked SEQEND is a structural marker, not a geometry claim.
            marker=current["type"]=="SEQEND"
            data={"handle":current["handle"],"entity_type":current["type"],
                  "layer":current.get("layer","0"),"layout":"orphan","source_file":abs_path,
                  "source_ascii_tags":current["tags"],"coverage_status":"STRUCTURAL_MARKER" if marker else "ORPHAN_NATIVE_FIELDS_UNINTERPRETED"}
            if not marker:data["error"]="Orphan not represented in decoded layout"
            records.append({"type":"dxf_"+current["type"].lower(),"data":data})
        for i in range(0,len(lines)-1,2):
            code=lines[i].strip();raw=lines[i+1];value=raw.strip()
            if not in_entities:
                if code=="0" and value=="SECTION" and i+3<len(lines) and lines[i+2].strip()=="2" and lines[i+3].strip()=="ENTITIES":
                    in_entities=True
                continue
            if code=="0":
                flush()
                if value in ("ENDSEC","EOF"):break
                current={"type":value,"handle":"","tags":[]}
            elif current is not None:
                current["tags"].append([code,raw])
                if code=="5":current["handle"]=value
                if code=="8":current["layer"]=value
        return records

    def _extract_xrefs(
        self, doc, abs_path: str
    ) -> List[Dict[str, Any]]:
        records = []
        try:
            from src.document_processing.xref_detector import XREFDetector
            project_root = os.path.dirname(abs_path)
            detector = XREFDetector(project_root)
            xrefs = detector.scan(abs_path,doc=doc)
            for xr in xrefs:
                records.append({
                    "type": "dxf_xref",
                    "data": {
                        "parent_file": abs_path,
                        "ref_rel_path": xr.ref_rel_path,
                        "ref_abs_path": xr.ref_abs_path,
                        "extension": xr.extension,
                        "reference_status":xr.status,
                        "layout":"reference",
                    },
                })
        except Exception as exc:
            logger.debug("[DXFExtractor] XREF scan failed: %s", exc)
        return records

