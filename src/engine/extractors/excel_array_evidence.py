"""Recover array-formula membership from literal OOXML worksheet declarations.

Do not translate, evaluate or synthesize a follower expression. Only an
unambiguous authored range with a real top-left controlling cell qualifies.
The workbook has already passed document_preflight before this reader runs.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries

NS="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
MAX_COVERED_CELLS=300_000
MAX_SOURCE_CELLS=500_000


def _coordinate(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}",value):
        raise ValueError("Invalid worksheet cell address")
    r,c=coordinate_to_tuple(value)
    if not (1<=r<=1048576 and 1<=c<=16384):
        raise ValueError("Worksheet cell address out of bounds")
    return r,c


def array_evidence(archive,part):
    """Return only source-present cell records and explicit coverage holds."""
    source={}
    anchors=[]
    holds=[]
    # Worksheet path is obtained from OpenPyXL's already resolved package
    # relationship, not inferred from sheet order or a user-provided URL.
    if not isinstance(part,str) or part not in archive.namelist():
        return {},["Array evidence worksheet source part is unavailable"]
    with archive.open(part) as stream:
        for event,node in ET.iterparse(stream,events=("end",)):
            if node.tag==NS+"c":
                addr=node.get("r")
                f=node.find(NS+"f")
                v=node.find(NS+"v")
                if addr and (f is not None or (v is not None and v.text is not None)):
                    pos=_coordinate(addr)
                    if pos in source:
                        return {},["Duplicate worksheet source cell; array relationships held"]
                    if len(source)>=MAX_SOURCE_CELLS:
                        return {},["Array source inventory budget exceeded"]
                    # None means no f element; empty text is not a formula.
                    record={"source_cell":addr,"source_formula_present":f is not None,
                            "source_formula_attributes":dict(f.attrib) if f is not None else None,
                            "source_formula_text":f.text if f is not None else None}
                    source[pos]=record
                    if f is not None and f.get("t")=="array":
                        try:
                            ref=f.get("ref")
                            if not isinstance(ref,str) or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}(?::[A-Z]{1,3}[1-9][0-9]{0,6})?",ref):
                                raise ValueError("Invalid array declaration range")
                            c1,r1,c2,r2=range_boundaries(ref)
                            if pos!=(r1,c1) or not f.text or not (1<=c1<=c2<=16384 and 1<=r1<=r2<=1048576):
                                raise ValueError("Invalid array declaration anchor")
                            anchors.append((pos,c1,r1,c2,r2,ref))
                        except (ValueError,TypeError):
                            holds.append("Malformed array declaration at "+addr)
                node.clear()
            elif node.tag==NS+"row":
                node.clear()
    covered={}
    if sum((c2-c1+1)*(r2-r1+1) for _,c1,r1,c2,r2,_ in anchors)>MAX_COVERED_CELLS:
        holds.append("Array range coverage budget exceeded")
    if holds:
        # A malformed or unbounded declaration may overlap any other one;
        # do not invent a unique controlling cell in such a worksheet.
        return {pos:{"status":"ARRAY_RELATIONSHIP_HELD",**r,"source_part":part}
                for pos,r in source.items() if r["source_formula_present"] and not r["source_formula_text"]},holds
    for anchor,c1,r1,c2,r2,ref in anchors:
        for row in range(r1,r2+1):
            for col in range(c1,c2+1):
                pos=(row,col)
                if pos in source:
                    covered.setdefault(pos,[]).append((anchor,ref))
    result={}
    for pos,r in source.items():
        memberships=covered.get(pos,[])
        if len(memberships)>1:
            holds.append("Overlapping array declarations at "+r["source_cell"])
            result[pos]={"status":"ARRAY_RELATIONSHIP_HELD",**r,"source_part":part}
        elif memberships:
            anchor,ref=memberships[0]
            base={"source_part":part,**r,"anchor_cell":source[anchor]["source_cell"],"declared_range":ref}
            if pos==anchor:
                result[pos]={"status":"ARRAY_FORMULA_ANCHOR",**base}
            elif r["source_formula_present"] and (r["source_formula_text"] or (r["source_formula_attributes"] or {}).get("t") not in (None,"normal")):
                holds.append("Conflicting formula inside array range at "+r["source_cell"])
                result[pos]={"status":"ARRAY_RELATIONSHIP_HELD",**base}
            else:
                result[pos]={"status":"ARRAY_FORMULA_FOLLOWER",**base}
        elif r["source_formula_present"] and not r["source_formula_text"] and (r["source_formula_attributes"] or {}).get("t") not in ("shared","array","dataTable"):
            holds.append("Empty formula without unique array declaration at "+r["source_cell"])
            result[pos]={"status":"ARRAY_RELATIONSHIP_HELD",**r,"source_part":part}
    return result,holds
