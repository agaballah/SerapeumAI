"""Bounded authored PDF markup fields; PDF user-space coordinates only.

Never execute an action, play media, decode an appearance stream, follow a
reply/page reference, or infer measurement or annotation meaning.
"""
from __future__ import annotations
from pypdf.generic import ArrayObject,DictionaryObject,StreamObject
from src.engine.extractors.pdf_widget_evidence import _ref,_value

FIELDS = (
    "/Subtype","/Rect","/Contents","/T","/Subj","/NM","/M","/CreationDate",
    "/F","/C","/IC","/CA","/ca","/QuadPoints","/Vertices","/L","/LE","/LL",
    "/LLE","/LLO","/Cap","/CP","/CO","/InkList","/RD","/CL","/IT","/Name",
    "/State","/StateModel","/RC","/DA","/Q","/Open","/Border","/BS","/BE","/Measure",
    "/RT","/Rotate","/Dest","/H",
)
REFERENCES=("/IRT","/Popup","/Parent","/P")
_MAX_NODES=8192
_MAX_DEPTH=8
# Only direct authored style/measurement dictionaries; never a general
# object-graph traversal. Unknown keys remain explicitly held.
_DICT_KEYS={
    "/BS":{"/Type","/W","/S","/D"},
    "/BE":{"/S","/I"},
    "/Measure":{"/Type","/Subtype","/R","/X","/Y","/D","/A","/T","/S","/O","/CYX"},
    "number_format":{"/Type","/U","/C","/F","/D","/FD","/RT","/RD","/PS","/SS","/O"},
}
def capture_annotation(obj,page,index):
    result={"page":page,"annotation_index":index,"object":_ref(obj),
            "evidence_status":"NATIVE_MARKUP_SOURCE_REVIEW_ONLY",
            "coordinate_space":"PDF_USER_SPACE_NOT_CALIBRATED",
            "fields":{},"source_references":{},"field_holds":{},
            "appearance_present":"/AP" in obj,
            "action_present":"/A" in obj or "/AA" in obj,
            "appearance_interpretation":"NOT_EVALUATED"}
    n=0
    scalar_bytes=0
    def val(v,depth,key):
        nonlocal n,scalar_bytes
        n+=1
        if n>_MAX_NODES or depth>_MAX_DEPTH:
            raise ValueError("annotation value budget exceeded")
        if key=="/Dest" and hasattr(v,"idnum"):
            return {"kind":"reference","value":_ref(v)}
        v=v.get_object() if hasattr(v,"get_object") else v
        if isinstance(v,StreamObject):
            raise ValueError("stream data retained only in original")
        if isinstance(v,ArrayObject):
            if len(v)>_MAX_NODES:
                raise ValueError("annotation array budget exceeded")
            return {"kind":"array","value":[val(a,depth+1,"number_format" if key in ("/X","/Y","/D","/A","/T","/S") else key) for a in v]}
        if isinstance(v,DictionaryObject):
            allowed=_DICT_KEYS.get(key)
            if allowed is None or any(k not in allowed for k in v.keys()):
                raise ValueError("unsupported annotation dictionary fields")
            return {"kind":"dictionary","value":{str(k):val(v.raw_get(k),depth+1,str(k)) for k in v}}
        item=_value(v)
        if item["kind"] in ("text","name","bytes_hex"):
            scalar_bytes+=len(item["value"].encode("utf-8"))
            if scalar_bytes>96*1024:
                raise ValueError("annotation text aggregate budget exceeded")
        return item
    for k in FIELDS:
        if k in obj:
            try:
                item=obj.raw_get(k)
                result["fields"][k]={"present":True,"source_reference":_ref(item),**val(item,0,k)}
            except Exception as exc:
                result["field_holds"][k]=str(exc)[:160]
    for k in REFERENCES:
        if k in obj:
            ref=_ref(obj.raw_get(k))
            if ref is None:
                result["field_holds"][k]="direct relationship object not traversed"
            else:
                result["source_references"][k]=ref
    if str(obj.get("/Subtype"))=="/Link" and "/A" in obj:
        try:
            action=obj["/A"]
            # Record only explicitly authored URI value/type or local Goto
            # destination. Never resolve a named destination or follow a link.
            if not isinstance(action,DictionaryObject) or isinstance(action,StreamObject):
                raise ValueError("Unsupported link action object")
            kind=str(action.get("/S",""))
            receipt={"type":kind,"source_reference":_ref(obj.raw_get("/A"))}
            if kind=="/URI" and "/URI" in action:
                receipt["uri"]=val(action.raw_get("/URI"),0,"/URI")
            elif kind=="/GoTo" and "/D" in action:
                receipt["destination"]=val(action.raw_get("/D"),0,"/Dest")
            else:
                result["field_holds"]["/A"]="Link action not interpreted"
            result["source_link_action"]=receipt
        except Exception as exc:result["field_holds"]["/A"]=str(exc)[:160]
    if result["field_holds"]:
        result["evidence_status"]="PARTIAL_MARKUP_SOURCE_HOLD"
    return result
