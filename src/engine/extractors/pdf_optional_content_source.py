"""Bounded authored CAD PDF optional-content declarations, never visibility inference."""
from pypdf.errors import PdfReadError
from pypdf.generic import (ArrayObject,DictionaryObject,NameObject,NullObject,StreamObject,TextStringObject,ByteStringObject)
from src.engine.extractors.pdf_source_text_operands import _arg,_obj,_raw,_ref,SourceHold
from src.engine.extractors.pdfium_vector_evidence import canonical,digest

SCHEMA="pdf-authored-optional-content/v1"
MAX_GROUPS=4096
MAX_NODES=24000
MAX_DEPTH=24
MAX_BYTES=2*1024*1024
CONFIG={"/Order","/ON","/OFF","/RBGroups","/Locked","/BaseState","/Name","/Creator","/Intent","/ListMode"}
def capture_document(reader,source_sha,run_id):
    result={"schema":SCHEMA,"source_sha256":source_sha,"run_id":run_id,"status":"HOLD","use":"SOURCE_REVIEW_ONLY"}
    try:
        root=reader.trailer["/Root"];p=_obj(_raw(root,"/OCProperties"))
        if p is None or isinstance(p,NullObject):
            result.update(status="NOT_DECLARED",groups=[],default={},alternates=[],content_sha256=digest({"groups":[],"default":{},"alternates":[]}))
            return result
        if not isinstance(p,DictionaryObject) or isinstance(p,StreamObject):raise SourceHold("OCG_PROPERTIES_INVALID")
        gg=_obj(_raw(p,"/OCGs"))
        if not isinstance(gg,ArrayObject) or len(gg)>MAX_GROUPS:raise SourceHold("OCG_GROUP_BUDGET_OR_INVALID")
        group_ids=set();groups=[];holds=[];nodes=0
        def val(value,depth=0):
            nonlocal nodes
            nodes+=1
            if nodes>MAX_NODES or depth>MAX_DEPTH:raise SourceHold("OCG_CONFIGURATION_NODE_BUDGET")
            v=_obj(value)
            if isinstance(v,ArrayObject):
                if len(v)>MAX_NODES:raise SourceHold("OCG_CONFIGURATION_ARRAY_BUDGET")
                return {"kind":"array","value":[val(x,depth+1) for x in v]}
            if isinstance(v,DictionaryObject):
                ref=_ref(value)
                if ref is None or tuple(ref) not in group_ids:raise SourceHold("OCG_CONFIG_REFERENCE_UNRESOLVED")
                return {"kind":"reference","value":ref}
            if isinstance(v,(NameObject,TextStringObject,ByteStringObject)):return _arg(v)
            raise SourceHold("OCG_CONFIGURATION_VALUE_UNSUPPORTED")
        for source in gg:
            g=_obj(source);r=_ref(source)
            if not isinstance(g,DictionaryObject) or isinstance(g,StreamObject) or str(g.get("/Type",""))!="/OCG" or r is None or tuple(r) in group_ids:
                raise SourceHold("OCG_GROUP_IDENTITY_INVALID")
            group_ids.add(tuple(r))
            name=_obj(_raw(g,"/Name"))
            if not isinstance(name,(TextStringObject,ByteStringObject)):raise SourceHold("OCG_GROUP_NAME_INVALID")
            groups.append({"object":r,"name":_arg(name),"fields":{"/Intent":val(_raw(g,"/Intent"))} if "/Intent" in g else {}})
            if any(k not in ("/Type","/Name","/Intent") for k in g):holds.append("OCG_GROUP_ADDITIONAL_FIELDS_HELD")
        def conf(c):
            c=_obj(c)
            if not isinstance(c,DictionaryObject) or isinstance(c,StreamObject):raise SourceHold("OCG_CONFIGURATION_INVALID")
            if any(k not in CONFIG for k in c):holds.append("OCG_CONFIGURATION_FIELDS_HELD")
            return {str(k):val(c.raw_get(k)) for k in c if k in CONFIG}
        d=conf(_raw(p,"/D"))
        alternatives=_obj(_raw(p,"/Configs"))
        if alternatives is None:alternates=[]
        elif isinstance(alternatives,ArrayObject) and len(alternatives)<=128:alternates=[conf(x) for x in alternatives]
        else:raise SourceHold("OCG_ALTERNATE_CONFIGURATIONS_HELD")
        if any(k not in ("/OCGs","/D","/Configs") for k in p):holds.append("OCG_PROPERTIES_FIELDS_HELD")
        payload={"groups":groups,"default":d,"alternates":alternates}
        if len(canonical(payload).encode("utf-8"))>MAX_BYTES:raise SourceHold("OCG_SOURCE_STORAGE_BUDGET")
        result.update(status="PARTIAL_SOURCE_HOLD" if holds else "CAPTURED",holds=sorted(set(holds)),content_sha256=digest(payload),**payload)
    except (SourceHold,PdfReadError,ValueError,TypeError,KeyError,RuntimeError,AttributeError,OverflowError,EOFError,OSError,RecursionError) as exc:
        result["reason"]=str(exc)[:160]
    return result

def group_refs(receipt):
    return {tuple(x["object"]) for x in receipt.get("groups",[])}

def resolve_membership(property_source,declared):
    """Simple OCG references only; never evaluate OCMD visibility expressions."""
    obj=_obj(property_source);ref=_ref(property_source)
    if (not isinstance(obj,DictionaryObject) or isinstance(obj,StreamObject) or
        str(obj.get("/Type",""))!="/OCG" or ref is None or tuple(ref) not in declared):
        raise SourceHold("OCG_MEMBERSHIP_UNRESOLVED_OR_OCMD_HELD")
    return ref
