"""Literal Office chart source evidence shared by Word, Excel and PowerPoint.

Only original OOXML packages after the normal Office security preflight.
Chart XML is not a recalculated data source or a visual interpretation.
"""
from __future__ import annotations

import hashlib
import json
import posixpath
import zipfile
from xml.etree import ElementTree as ET

_MAX_PART = 4 * 1024 * 1024
_MAX_TOTAL_RECORDS = 16 * 1024 * 1024
_MAX_NODES = 50_000
_CHART_TYPES = {
    "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
    "application/vnd.ms-office.chartex+xml",
}
_CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _tree(root):
    rows = []
    def visit(element, parent, ordinal):
        if len(rows) >= _MAX_NODES:
            raise ValueError("Chart XML node budget exceeded")
        index = len(rows)
        rows.append({"index":index,"parent":parent,"child_ordinal":ordinal,
                     "tag":element.tag,"attributes":dict(element.attrib),
                     "text":element.text,"tail":element.tail})
        for i, child in enumerate(element):
            visit(child, index, i)
    visit(root, None, 0)
    return rows


def _owner_part(relationship_part):
    folder, leaf = posixpath.split(relationship_part)
    if posixpath.basename(folder) != "_rels" or not leaf.endswith(".rels"):
        return None
    return posixpath.join(posixpath.dirname(folder), leaf[:-5])


def append_chart_source(result, path, context):
    """Append bounded review-only records; no source changes or external reads."""
    if not result.success:
        return
    meta = result.metadata
    holds = meta.setdefault("coverage_holds", [])
    receipt = {"schema":"serapeum.office-chart-source/v1",
               "source_sha256":context["source_sha256"],"status":"NO_CHART_PARTS",
               "parts":0,"nodes":0,"relationships":0,"held_parts":[]}
    records = []
    total = 0
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        content_types = ET.fromstring(archive.read("[Content_Types].xml"))
        parts = sorted({node.get("PartName","").lstrip("/") for node in content_types
                        if node.tag==_CT+"Override" and node.get("ContentType","").lower() in _CHART_TYPES})
        if not parts:
            receipt["declared_parts"]=0
            meta["office_chart_source"]=receipt
            return
        refs = {part: [] for part in parts}
        # Read relationship declarations only, never resolve an external target
        # or fetch a workbook. Preserve native parent part and relationship ID.
        for relpart in (n for n in sorted(names) if n.endswith(".rels")):
            owner = _owner_part(relpart)
            if not owner:
                continue
            if archive.getinfo(relpart).file_size > _MAX_PART:
                receipt["held_parts"].append({"part":relpart,"reason":"Relationship part byte budget exceeded"})
                continue
            raw = archive.read(relpart)
            for i, node in enumerate(ET.fromstring(raw)):
                if node.tag != _REL+"Relationship" or not node.get("Type","").lower().endswith(("/chart","/chartex")):
                    continue
                target = node.get("Target","")
                if node.get("TargetMode","").casefold()=="external":
                    continue
                resolved = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(posixpath.dirname(owner),target))
                if resolved in refs:
                    refs[resolved].append({"relationship_part":relpart,"relationship_part_sha256":_sha(raw),
                                           "owner_part":owner,"child_ordinal":i,"attributes":dict(node.attrib)})
        for part in parts:
            try:
                if part not in names:
                    raise ValueError("Declared chart part is absent")
                if archive.getinfo(part).file_size > _MAX_PART:
                    raise ValueError("Chart part byte budget exceeded")
                raw = archive.read(part)
                nodes = _tree(ET.fromstring(raw))
                evidence = {"schema":receipt["schema"],"source_sha256":context["source_sha256"],
                            "part":part,"part_sha256":_sha(raw),"source_bytes":len(raw),
                            "source_kind":"NATIVE_SAVED_CHART_XML_REVIEW_ONLY",
                            "relationships":refs[part],"nodes":nodes}
                encoded=json.dumps(evidence,ensure_ascii=False,separators=(",",":")).encode("utf-8")
                if total+len(encoded)>_MAX_TOTAL_RECORDS:
                    raise ValueError("Chart evidence aggregate byte budget exceeded")
                total+=len(encoded)
                records.append({"type":"native_reader_record","data":{
                    "run_id":context["run_id"],"ordinal":len(records),
                    "native_or_derivative_id":"office-chart:"+part,
                    "record_type":"office_chart_source","raw":evidence,
                    "derivative_sha256":context["source_sha256"]}})
                receipt["parts"]+=1; receipt["nodes"]+=len(nodes); receipt["relationships"]+=len(refs[part])
            except (ValueError,ET.ParseError,KeyError) as exc:
                receipt["held_parts"].append({"part":part,"reason":str(exc)})
        receipt["declared_parts"]=len(parts)
    if parts:
        receipt["status"]="PARTIAL_CHART_SOURCE_HOLD" if receipt["held_parts"] else "NATIVE_CHART_SOURCE_RETAINED"
        # This does not close existing visual/layout or missing embedded workbook evidence.
        holds.append("Office chart XML retained separately; cached chart values, visual layout and embedded workbook content require review")
    if receipt["held_parts"]:
        meta["partial"]=True
        holds.append("One or more declared chart source parts not decoded; original retained")
    if parts:
        meta["partial"]=True
    meta["office_chart_source"]=receipt
    result.records.extend(records)
