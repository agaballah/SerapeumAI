"""Authored PDF table source tags and literal marked-content references.

The PDF may use tables for layout. Retain publisher-declared roles, hierarchy
and attributes without inferred cells, normalization or engineering meaning.
Only traverse /K descendants, never /P, /ParentTree or referenced annotations.
"""
from __future__ import annotations
from pypdf.generic import ArrayObject,DictionaryObject,NameObject,NumberObject,FloatObject,IndirectObject,NullObject,StreamObject
from src.engine.extractors.pdf_source_text_operands import _arg,_ref,_obj,_raw,SourceHold
from src.engine.extractors.pdfium_vector_evidence import canonical,digest

SCHEMA="pdf-authored-table-tags/v1"
ROLES={"/Table","/TR","/TH","/TD","/THead","/TBody","/TFoot"}
MAX_NODES=50000
MAX_DEPTH=64
MAX_ROWS=10000
MAX_BYTES=2*1024*1024
MAX_CHILDREN=20000

def _children(value):
    value=_obj(value)
    if value is None or isinstance(value,NullObject):return []
    if isinstance(value,ArrayObject):
        if len(value)>MAX_CHILDREN:raise SourceHold("TABLE_STRUCTURE_CHILD_BUDGET")
        return list(value)
    return [value]

def _attribute(v):
    value=_arg(v)
    # Float and integer PDF number tokens have the same literal numeric
    # value. Their exact encoded tokens remain in the original archive.
    if value["kind"]=="number":value["value"]=float(value["value"])
    elif value["kind"]=="array":
        value["value"]=[_attribute(x) for x in _obj(v)]
    return value

def capture_document(reader,source_sha,run_id):
    result={"schema":SCHEMA,"source_sha256":source_sha,"run_id":run_id,
            "status":"HOLD","use":"SOURCE_REVIEW_ONLY","records":[]}
    try:
        root=reader.trailer["/Root"]
        tree=_obj(_raw(root,"/StructTreeRoot"))
        if tree is None or isinstance(tree,NullObject):
            result.update(status="NOT_TAGGED",record_count=0,record_set_sha256=digest([]))
            return result
        if not isinstance(tree,DictionaryObject) or isinstance(tree,StreamObject):
            raise SourceHold("TABLE_STRUCTURE_ROOT_INVALID")
        pages={tuple(_ref(p) or []):i+1 for i,p in enumerate(reader.pages)}
        role_map=_obj(_raw(tree,"/RoleMap"))
        if role_map is not None and not isinstance(role_map,DictionaryObject):
            raise SourceHold("TABLE_ROLE_MAP_INVALID")
        rows=[];seen=0;size=0;holds=[]
        def add_bytes(q):
            nonlocal size
            size+=len(canonical(q).encode("utf-8"))+32
            if size>MAX_BYTES:raise SourceHold("TABLE_SOURCE_STORAGE_BUDGET")
        def resolve(role):
            trail=set()
            while role_map is not None and role in role_map:
                if role in trail or len(trail)>=MAX_DEPTH:raise SourceHold("TABLE_ROLE_MAP_CYCLE")
                trail.add(role)
                role=str(_obj(_raw(role_map,role)))
            return role
        def page_no(ref):
            key=tuple(_ref(ref) or [])
            if key not in pages:raise SourceHold("TABLE_CONTENT_PAGE_UNRESOLVED")
            return pages[key]
        def add_ref(owner,ref):
            add_bytes(ref);owner["content_refs"].append(ref)
        def walk(source,path,page,owner,ancestors):
            nonlocal seen
            seen+=1
            if seen>MAX_NODES or len(path)>MAX_DEPTH:raise SourceHold("TABLE_STRUCTURE_NODE_BUDGET")
            obj=_obj(source)
            if isinstance(obj,NumberObject):
                if owner is not None:
                    if int(obj)<0:raise SourceHold("TABLE_INVALID_MCID")
                    add_ref(owner,{"path":path,"kind":"MCID","page":page_no(page),"mcid":int(obj),"stream":None})
                return
            if not isinstance(obj,DictionaryObject) or isinstance(obj,StreamObject):
                if owner is not None:holds.append("TABLE_CONTENT_REFERENCE_UNSUPPORTED")
                return
            key=tuple(_ref(source) or ("direct",id(obj)))
            if key in ancestors:raise SourceHold("TABLE_STRUCTURE_CYCLE")
            if "/Pg" in obj:page=_raw(obj,"/Pg")
            role=str(obj.get("/S",""));mapped=resolve(role)
            if mapped=="/Table" or owner is not None and mapped in ROLES:
                attrs=[]
                for i,a in enumerate(_children(_raw(obj,"/A"))):
                    q=_obj(a)
                    if isinstance(q,DictionaryObject) and not isinstance(q,StreamObject) and str(q.get("/O",""))=="/Table":
                        attrs.append({"index":i,"object":_ref(a),"fields":{str(k):_attribute(q.raw_get(k)) for k in q}})
                # Attribute classes need source class-map resolution before
                # claims of complete table attributes.
                if "/C" in obj:holds.append("TABLE_CLASS_ATTRIBUTES_REQUIRE_REVIEW")
                # Namespaced role definitions are not traversed or guessed.
                if "/NS" in obj:holds.append("TABLE_NAMESPACED_ROLE_REVIEW_REQUIRED")
                row={"path":path,"object":_ref(source),"role":role,"mapped_role":mapped,
                     "parent_table_path":owner["path"] if owner is not None else None,
                     "attributes":attrs,"content_refs":[]}
                if len(rows)>=MAX_ROWS:raise SourceHold("TABLE_SOURCE_ROW_BUDGET")
                add_bytes(row);rows.append(row);owner=row
            kind=str(obj.get("/Type",""))
            if owner is not None and kind=="/MCR":
                mcid=_obj(_raw(obj,"/MCID"))
                if not isinstance(mcid,NumberObject) or int(mcid)<0:raise SourceHold("TABLE_INVALID_MCID")
                stream=_raw(obj,"/Stm")
                if stream is not None and _ref(stream) is None:raise SourceHold("TABLE_STREAM_REFERENCE_UNRESOLVED")
                add_ref(owner,{"path":path,"kind":"MCID","page":page_no(page),"mcid":int(mcid),"stream":_ref(stream)})
            elif owner is not None and kind=="/OBJR":
                ref=_ref(_raw(obj,"/Obj"))
                if ref is None:raise SourceHold("TABLE_OBJECT_REFERENCE_UNRESOLVED")
                add_ref(owner,{"path":path,"kind":"OBJR","page":page_no(page),"object":ref})
            else:
                for i,k in enumerate(_children(_raw(obj,"/K"))):
                    walk(k,path+[i],page,owner,ancestors|{key})
        for i,k in enumerate(_children(_raw(tree,"/K"))):
            walk(k,[i],None,None,set())
        if len(canonical(rows).encode("utf-8"))>MAX_BYTES:raise SourceHold("TABLE_SOURCE_STORAGE_BUDGET")
        result.update(status="PARTIAL_SOURCE_HOLD" if holds else "CAPTURED",
                      holds=sorted(set(holds)),records=rows,record_count=len(rows),
                      record_set_sha256=digest(rows))
    except (SourceHold,ValueError,TypeError,KeyError,RuntimeError,AttributeError,OverflowError,OSError,RecursionError) as exc:
        result.update(reason=str(exc)[:160])
    return result

def requested_marks(receipt):
    """Exact authored content references by page; dedup repeated declarations."""
    out={}
    for r in receipt.get("records",[]):
        for link in r["content_refs"]:
            if link["kind"]!="MCID":continue
            stream=tuple(link["stream"]) if link["stream"] is not None else None
            out.setdefault(link["page"],set()).add((stream,link["mcid"]))
    return out
