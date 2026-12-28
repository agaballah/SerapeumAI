"""Original Word note, comment, revision and textbox evidence.

Preserve explicitly authored markup and native locations without choosing a
revision state, resolving a comment, or promoting deleted text to project facts.
Called only after the existing OOXML preflight on the immutable source copy.
"""
from __future__ import annotations
import hashlib
import json
import zipfile
from xml.etree import ElementTree as ET

from src.engine.extractors.office_chart_source import _tree

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_W_STRICT = "{http://purl.oclc.org/ooxml/wordprocessingml/main}"
_CT = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_STORIES = {"comments","footnotes","endnotes"}
_HOSTS = {"document","header","footer"}
_MARKS = {
    "commentRangeStart","commentRangeEnd","commentReference","footnoteReference","endnoteReference",
    "ins","del","moveFrom","moveTo","moveFromRangeStart","moveFromRangeEnd",
    "moveToRangeStart","moveToRangeEnd","customXmlInsRangeStart","customXmlInsRangeEnd",
    "customXmlDelRangeStart","customXmlDelRangeEnd","customXmlMoveFromRangeStart",
    "customXmlMoveFromRangeEnd","customXmlMoveToRangeStart","customXmlMoveToRangeEnd",
    "txbxContent","cellIns","cellDel","cellMerge","numberingChange",
}
_MAX_PART = 16 * 1024 * 1024
_MAX_TOTAL = 16 * 1024 * 1024

def _name(tag):
    for ns in (_W,_W_STRICT):
        if tag.startswith(ns):
            return tag[len(ns):]
    return ""

def _selected(element,path=()):
    name=_name(element.tag)
    if name in _MARKS or name.endswith("PrChange") or name in ("tblGridChange",):
        yield path,element
        # Nested markers remain in the exact outer XML tree; no duplicates.
        return
    for i,child in enumerate(element):
        yield from _selected(child,path+(i,))

def append_word_review_source(result,path,context):
    if not result.success:
        return
    meta=result.metadata
    holds=meta.setdefault("coverage_holds",[])
    receipt={"schema":"serapeum.word-review-source/v1","source_sha256":context["source_sha256"],
             "status":"NO_REVIEW_SOURCE","parts":0,"records":0,"nodes":0,"held_parts":[]}
    total=0
    records=[]
    first_ordinal=max((r["data"]["ordinal"] for r in result.records if r["type"]=="native_reader_record"),default=-1)+1
    with zipfile.ZipFile(path) as archive:
        types=ET.fromstring(archive.read("[Content_Types].xml"))
        parts=[]
        for item in types:
            if item.tag!=_CT+"Override":
                continue
            part=item.get("PartName","").lstrip("/")
            ct=item.get("ContentType","").lower()
            if not part.startswith("word/"):
                continue
            kind=next((n for n in _STORIES|_HOSTS if ct.endswith("."+n+"+xml")),None)
            if ct.endswith("wordprocessingml.document.main+xml"):
                kind="document"
            if kind:
                parts.append((part,kind))
        for part,kind in sorted(parts):
            try:
                if archive.getinfo(part).file_size>_MAX_PART:
                    raise ValueError("Word source part byte budget exceeded")
                raw=archive.read(part); root=ET.fromstring(raw)
                digest=hashlib.sha256(raw).hexdigest()
                selected=[((),root)] if kind in _STORIES else _selected(root)
                part_records=0
                for location,element in selected:
                    nodes=_tree(element)
                    record={"schema":receipt["schema"],"source_sha256":context["source_sha256"],
                            "part":part,"part_sha256":digest,"source_bytes":len(raw),
                            "element_path":list(location),"kind":_name(element.tag),
                            "source_kind":"NATIVE_WORD_REVIEW_ONLY","nodes":nodes}
                    size=len(json.dumps(record,ensure_ascii=False,separators=(",",":")).encode("utf-8"))
                    if total+size>_MAX_TOTAL:
                        raise ValueError("Word review aggregate byte budget exceeded")
                    total+=size;part_records+=1;receipt["nodes"]+=len(nodes)
                    records.append({"type":"native_reader_record","data":{
                        "run_id":context["run_id"],"ordinal":first_ordinal+len(records),
                        "native_or_derivative_id":"word-review:"+part+":"+('.'.join(map(str,location)) or 'root'),
                        "record_type":"word_review_source","raw":record,"derivative_sha256":context["source_sha256"]}})
                if part_records:
                    receipt["parts"]+=1
            except (ValueError,ET.ParseError,KeyError) as exc:
                receipt["held_parts"].append({"part":part,"reason":str(exc)})
    receipt["records"]=len(records)
    if receipt["held_parts"]:
        receipt["status"]="PARTIAL_REVIEW_SOURCE_HOLD"
    elif records:
        receipt["status"]="NATIVE_WORD_REVIEW_SOURCE_RETAINED"
    if records or receipt["held_parts"]:
        holds.append("Original Word notes/comments/revision or textbox markup retained separately; governing revision, visual layout and comment resolution remain unverified")
        meta["partial"]=True
    meta["word_review_source"]=receipt
    result.records.extend(records)

    from src.engine.extractors.word_numbering_source import append_numbering
    append_numbering(result,path,context)
