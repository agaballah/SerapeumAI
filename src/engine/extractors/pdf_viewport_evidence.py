"""Read optional PDF viewport declarations. They are not verified scales."""
import math
from src.engine.extractors.pdf_written_anchor import NTS, NO_SCALE

from pypdf.generic import ArrayObject, DictionaryObject, TextStringObject

MAX_VIEWPORTS = 32
SCHEMA = "pdf-rectilinear-viewport/v1"


def _bounded_text(obj, key):
    value = obj.get(key)
    if isinstance(value, TextStringObject):
        return str(value).strip()[:160]
    return ""


def _box(view):
    raw = view.get("/BBox", ())
    if not isinstance(raw, ArrayObject) or len(raw) != 4:
        raise ValueError("Malformed viewport BBox")
    if any(isinstance(v, (bool, str, bytes)) for v in raw):
        raise ValueError("Non-numeric viewport coordinate")
    values = [float(v) for v in raw]
    if not all(math.isfinite(v) for v in values) or values[0] == values[2] or values[1] == values[3]:
        raise ValueError("Invalid viewport extents")
    # Keep original ordering: the spec uses it to convey axis orientation.
    return values


def read_viewport_declarations(page,source_sha=None):
    """Keep scale text scoped to the view; don't map boxes to MuPDF coordinates."""
    result = {
        "schema": SCHEMA,
        "coordinate_frame": "pdf_default_user_space",
        "use": "SOURCE_REVIEW_ONLY",
        "viewports": [],
    }
    try:
        array = page.get("/VP")
        if array is None:
            return None
        array = array.get_object()
        if not isinstance(array, ArrayObject):
            return {**result, "status": "HOLD", "issues": ["INVALID_VIEWPORT_ARRAY"]}
        result["authored_viewport_source"]=capture_authored_viewports(array,source_sha)
        issues = ["VIEWPORT_BUDGET"] if len(array) > MAX_VIEWPORTS else []
        for idx, value in enumerate(array[:MAX_VIEWPORTS], 1):
            view = {"viewport_index": idx, "status": "HOLD"}
            try:
                obj = value.get_object()
                if not isinstance(obj, DictionaryObject):
                    raise ValueError("Invalid viewport object")
                view["bbox"] = _box(obj)
                view["name"] = _bounded_text(obj, "/Name")
                measure = obj.get("/Measure")
                if measure is not None:
                    measure = measure.get_object()
                if isinstance(measure, DictionaryObject):
                    view["measure_subtype"] = str(measure.get("/Subtype", "/RL"))[:32]
                    view["declared_ratio"] = _bounded_text(measure, "/R")
                if NTS.search(view["name"]) or NTS.search(view.get("declared_ratio", "")) or NO_SCALE.search(view["name"]) or NO_SCALE.search(view.get("declared_ratio", "")):
                    view["reason"] = "EXPLICIT_NOT_TO_SCALE"
                elif not isinstance(measure, DictionaryObject):
                    view["reason"] = "MEASURE_DICTIONARY_MISSING"
                elif view["measure_subtype"] != "/RL":
                    view["reason"] = "NON_RECTILINEAR_MEASURE"
                elif not view["declared_ratio"]:
                    view["reason"] = "DECLARED_RATIO_MISSING"
                else:
                    view["status"] = "DECLARED_UNVERIFIED"
                    view["reason"] = "CHECK_WRITTEN_DIMENSION"
            except (AttributeError, TypeError, ValueError, OverflowError, KeyError):
                view["reason"] = "INVALID_VIEWPORT"
            result["viewports"].append(view)
        return {**result, "status": "PARTIAL" if issues else "REVIEW_REQUIRED", "issues": issues}
    except Exception:
        # Optional metadata must never prevent ordinary PDF text extraction.
        return {**result, "status": "HOLD", "issues": ["VIEWPORT_READ_FAILED"]}

# Native source lane is intentionally independent of the earlier engineering
# calibration preview. Its finite envelope can retain all authored viewports
# without broadening the existing measurement authority or resolving overlap.
SOURCE_SCHEMA="pdf-authored-viewport-source/v1"
MAX_SOURCE_VIEWPORTS=256
MAX_SOURCE_BYTES=2*1024*1024
VIEW_FIELDS={"/Type","/BBox","/Name","/Measure"}
MEASURE_FIELDS={"/Type","/Subtype","/R","/X","/Y","/D","/A","/T","/S","/O","/CYX"}
NUMBER_FORMAT_FIELDS={"/Type","/U","/C","/F","/D","/FD","/RT","/RD","/PS","/SS","/O"}
FORMAT_ARRAYS={"/X","/Y","/D","/A","/T","/S"}

def source_digest(rows):
    import hashlib,json
    return hashlib.sha256(json.dumps(rows,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def capture_authored_viewports(array, source_sha=None):
    """Capture literal field values and original object refs, no inferred scale."""
    import json
    from decimal import Decimal,InvalidOperation
    from pypdf.generic import NameObject,NumberObject,FloatObject,BooleanObject,ByteStringObject,NullObject,StreamObject
    from src.engine.extractors.pdf_widget_evidence import _ref
    out={"schema":SOURCE_SCHEMA,"source_sha256":source_sha,"declared_count":len(array),"records":[],
         "status":"CAPTURED","holds":[],"can_govern_measurement":False}
    if len(array)>MAX_SOURCE_VIEWPORTS:
        out["holds"].append("AUTHORED_VIEWPORT_COUNT_LIMIT")
    total=0
    def ref(o):
        k=_ref(o)
        return [k["object"],k["generation"]] if k else None
    for index,obj in enumerate(array[:MAX_SOURCE_VIEWPORTS],1):
        n=0;chars=0
        def literal(v,depth=0,allowed=None):
            nonlocal n,chars
            n+=1
            if n>8192 or depth>6:raise ValueError("AUTHOR_FIELD_STRUCTURE_LIMIT")
            v=v.get_object() if hasattr(v,"get_object") else v
            if isinstance(v,NameObject):
                value=str(v);chars+=len(value)
                if chars>96*1024:raise ValueError("AUTHOR_FIELD_STRING_LIMIT")
                return {"kind":"name","value":value}
            if isinstance(v,(TextStringObject,ByteStringObject)):
                raw=bytes(v) if isinstance(v,ByteStringObject) else v.original_bytes
                chars+=len(raw)
                if chars>96*1024:raise ValueError("AUTHOR_FIELD_STRING_LIMIT")
                return {"kind":"encoded_string","hex":raw.hex()}
            if isinstance(v,BooleanObject):return {"kind":"boolean","value":bool(v.value)}
            if isinstance(v,NullObject):return {"kind":"null","value":None}
            if isinstance(v,(NumberObject,FloatObject)):
                d=Decimal(str(v))
                if not d.is_finite() or abs(d.adjusted())>100 or len(d.as_tuple().digits)>100:
                    raise ValueError("AUTHOR_FIELD_NUMERIC_LIMIT")
                return {"kind":"number","value":format(d.normalize(),"f") if d else "0"}
            if isinstance(v,ArrayObject):
                if len(v)>128:raise ValueError("AUTHOR_FIELD_ARRAY_LIMIT")
                return {"kind":"array","value":[literal(x,depth+1,allowed) for x in v]}
            if isinstance(v,DictionaryObject) and not isinstance(v,StreamObject):
                if allowed is None or any(k not in allowed for k in v):raise ValueError("AUTHOR_FIELD_UNKNOWN_DICTIONARY")
                return {"kind":"dictionary","value":{str(k):literal(v.raw_get(k),depth+1) for k in v}}
            raise ValueError("AUTHOR_FIELD_UNSUPPORTED_VALUE")
        row={"viewport_index":index,"viewport_object":ref(obj),"measure_object":None,"fields":{},"measure_fields":{}}
        field_holds={}
        try:
            v=obj.get_object()
            if not isinstance(v,DictionaryObject) or isinstance(v,StreamObject):raise ValueError("INVALID_VIEWPORT_OBJECT")
            for k in v:
                if k not in VIEW_FIELDS:field_holds[str(k)]="UNSUPPORTED_VIEWPORT_FIELD"
                elif k!="/Measure":
                    try:row["fields"][str(k)]=literal(v.raw_get(k))
                    except (ValueError,TypeError,AttributeError,InvalidOperation,OverflowError) as e:field_holds[str(k)]=str(e)[:160]
            # Retain exact authored bbox even when geometrically invalid.
            try:_box(v)
            except (ValueError,TypeError,AttributeError,OverflowError):field_holds["/BBox"]="INVALID_VIEWPORT_BOX"
            if "/Measure" not in v:field_holds["/Measure"]="MEASURE_DICTIONARY_MISSING"
            else:
                mr=v.raw_get("/Measure");row["measure_object"]=ref(mr);m=mr.get_object()
                if not isinstance(m,DictionaryObject) or isinstance(m,StreamObject):
                    field_holds["/Measure"]="INVALID_MEASURE_DICTIONARY"
                elif str(m.get("/Subtype","/RL"))!="/RL":
                    # Nonrectilinear/extension dictionaries are not parsed as
                    # a rectilinear calibration. Source object identity held.
                    field_holds["/Measure"]="NON_RECTILINEAR_MEASURE_SOURCE"
                    for k in ("/Type","/Subtype"):
                        if k in m:row["measure_fields"][k]=literal(m.raw_get(k))
                else:
                    for k in m:
                        if k not in MEASURE_FIELDS:
                            field_holds["/Measure"+str(k)]="UNSUPPORTED_MEASURE_FIELD";continue
                        try:
                            value=m.raw_get(k)
                            if k in FORMAT_ARRAYS:
                                a=value.get_object()
                                if not isinstance(a,ArrayObject) or any(not isinstance(x.get_object(),DictionaryObject) or isinstance(x.get_object(),StreamObject) for x in a):
                                    raise ValueError("NUMBER_FORMAT_ARRAY_INVALID")
                                row["measure_fields"][str(k)]=literal(a,allowed=NUMBER_FORMAT_FIELDS)
                            else:row["measure_fields"][str(k)]=literal(value)
                        except (ValueError,TypeError,AttributeError,InvalidOperation,OverflowError) as e:field_holds["/Measure"+str(k)]=str(e)[:160]
        except (ValueError,TypeError,AttributeError,InvalidOperation,OverflowError,KeyError) as e:field_holds["viewport"]=str(e)[:160]
        if field_holds:row["holds"]=field_holds;out["holds"].append({"viewport_index":index,"reason":"AUTHORED_FIELDS_HELD"})
        encoded=len(json.dumps(row,ensure_ascii=False,separators=(",",":")).encode())
        if total+encoded>MAX_SOURCE_BYTES:
            out["holds"].append("AUTHORED_VIEWPORT_BYTE_LIMIT");break
        total+=encoded;out["records"].append(row)
    out["captured_count"]=len(out["records"])
    if out["holds"] or out["captured_count"]!=out["declared_count"]:out["status"]="PARTIAL_SOURCE_HOLD"
    out["content_sha256"]=source_digest(out["records"])
    return out

def needs_viewport_backfill(db,file_version_id):
    """Only prior read viewport receipts lacking the literal source lane."""
    prior=db.execute("SELECT status,extractor_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(file_version_id,)).fetchone()
    if not prior or prior[0] not in ("SUCCESS","PARTIAL") or prior[1]!="universal-pdf-extractor-v1":return False
    for row in db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=?",(file_version_id,)):
        try:
            import json
            meta=json.loads(row[0]);v=meta.get("pdf_viewport_evidence")
            if isinstance(v,dict) and v.get("viewports") and "authored_viewport_source" not in v:return True
        except (ValueError,TypeError,AttributeError):continue
    return False
