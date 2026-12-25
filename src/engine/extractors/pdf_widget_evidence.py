"""Bounded source-only AcroForm widget observations.

Capture the field name, inherited source values and page rectangle. Do not
execute JavaScript, actions, appearance streams or infer missing form values.
"""
from __future__ import annotations
import math
from pypdf.generic import ArrayObject, BooleanObject, ByteStringObject, FloatObject, NameObject, NullObject, NumberObject, TextStringObject

MAX_PARENT_DEPTH=16
MAX_SCALAR_CHARS=32768
SOURCE_FIELDS=("/FT","/T","/TU","/Ff","/V","/DV","/Q","/MaxLen",
               "/Opt","/F","/I","/TI","/DA","/DS","/RV")

def _choice_value(obj):
    obj=obj.get_object() if hasattr(obj,"get_object") else obj
    if not isinstance(obj,ArrayObject):
        raise ValueError("PDF widget choice options are not an array")
    if len(obj)>256:raise ValueError("PDF widget choice option budget exceeded")
    result=[]
    for entry in obj:
        entry=entry.get_object() if hasattr(entry,"get_object") else entry
        if isinstance(entry,ArrayObject):
            if len(entry)!=2:raise ValueError("PDF choice export/display pair shape")
            result.append({"kind":"array","value":[_value(v) for v in entry]})
        else:
            result.append(_value(entry))
    return {"kind":"array","value":result}

def _ref(obj):
    ref=getattr(obj,"indirect_reference",None)
    if ref is None and hasattr(obj,"idnum"):ref=obj
    return {"object":int(ref.idnum),"generation":int(ref.generation)} if ref is not None else None

def _value(obj):
    if hasattr(obj,"get_object"):obj=obj.get_object()
    if isinstance(obj,NullObject):return {"kind":"null","value":None}
    if isinstance(obj,BooleanObject):return {"kind":"boolean","value":bool(obj.value)}
    if isinstance(obj,(NameObject,TextStringObject,str)):
        s=str(obj)
        if len(s)>MAX_SCALAR_CHARS:raise ValueError("PDF widget text budget exceeded")
        return {"kind":"name" if isinstance(obj,NameObject) else "text","value":s}
    if isinstance(obj,ByteStringObject):
        if len(obj)>MAX_SCALAR_CHARS:raise ValueError("PDF widget byte budget exceeded")
        return {"kind":"bytes_hex","value":bytes(obj).hex()}
    if isinstance(obj,(NumberObject,int)):return {"kind":"number","value":int(obj)}
    if isinstance(obj,(FloatObject,float)):
        value=float(obj)
        if not math.isfinite(value):raise ValueError("Nonfinite PDF widget number")
        return {"kind":"number","value":value}
    if isinstance(obj,ArrayObject):
        if len(obj)>256 or any(isinstance(x.get_object(),(ArrayObject,dict)) for x in obj):raise ValueError("PDF widget array budget or complex value")
        return {"kind":"array","value":[_value(x) for x in obj]}
    raise ValueError("Complex PDF widget value not interpreted")

def capture_widget(widget,page_no,annotation_index):
    result={"page":page_no,"annotation_index":annotation_index,"widget_object":_ref(widget),
            "evidence_status":"FORM_FIELD_REVIEW_ONLY","use":"SOURCE_REVIEW_ONLY"}
    try:
        rect=widget.get("/Rect")
        if not rect or len(rect)!=4:raise ValueError("Widget rectangle unavailable")
        rect=[float(v) for v in rect]
        if not all(map(math.isfinite,rect)):raise ValueError("Invalid widget rectangle")
        result["rectangle_pdf_user_points"]=rect
        current=widget;seen=set();chain=[];names=[];fields={};holds={}
        for depth in range(MAX_PARENT_DEPTH):
            ref=_ref(current)
            key=(ref["object"],ref["generation"]) if ref else ("direct",id(current))
            if key in seen:raise ValueError("Cyclic PDF widget field parent")
            seen.add(key);chain.append(ref)
            if "/T" in current:
                name=str(current["/T"])
                if len(name)>MAX_SCALAR_CHARS:raise ValueError("PDF widget field name budget exceeded")
                names.append(name)
            # First defined value along widget -> parent chain is retained.
            for field in SOURCE_FIELDS:
                if field not in fields and field not in holds and field in current:
                    try:
                        val=_choice_value(current[field]) if field=="/Opt" else _value(current[field])
                        fields[field]={"present":True,"source_object":ref,"source_depth":depth,**val}
                    except (ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
                        # A malformed/complex authored field must not erase
                        # other independently readable widget fields.
                        holds[field]={"present":True,"source_object":ref,"source_depth":depth,"reason":str(exc)[:160]}
            parent=current.get("/Parent")
            if parent is None:break
            current=parent.get_object()
        else:raise ValueError("PDF widget parent depth exceeded")
        for field in SOURCE_FIELDS:
            if field not in holds:fields.setdefault(field,{"present":False})
        result.update({"qualified_field_name":".".join(reversed(names)),"field_chain":chain,"fields":fields,
                       "appearance_present":"/AP" in widget,"appearance_state":_value(widget["/AS"]) if "/AS" in widget else None,"action_present":"/A" in widget or "/AA" in widget,
                       "appearance_interpretation":"NOT_EVALUATED",
                       "value_status":"EXPLICIT_SOURCE_VALUE_HELD" if "/V" in holds else "NO_EXPLICIT_SOURCE_VALUE" if not fields["/V"]["present"] else "SOURCE_VALUE_PRESENT_UNVERIFIED",
                       "field_holds":holds})
        if holds:result["evidence_status"]="PARTIAL_FORM_FIELD_SOURCE_HOLD"
        return result
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
        result.update({"evidence_status":"HOLD","reason":str(exc)[:200]})
        return result
