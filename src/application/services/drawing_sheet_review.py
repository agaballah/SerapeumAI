"""Exact native caption candidates; no automatic view boundary or scale authority."""
import hashlib
import json
import math
import statistics
import re

from src.application.services.drawing_note_review import _current,_oriented_labels
from src.application.services.pdfium_raw_text_review import read_page
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.engine.extractors.pdf_drawing_markers import SCALE_EXPRESSION,SCALE_RATIO
from src.infra.services.document_reader_process import execute_document_review

FACT_TYPE="project.observation.drawing_sheet_register"
METHOD="NATIVE_DRAWING_CAPTION_REGISTER_V1"

# Narrow caption grammar, not a drawing classifier. In particular "SEE
# DETAIL A", specification prose and arbitrary numeric ratios are not titles.
_FLOOR=r"(?:GROUND|BASEMENT|LOWER|UPPER|FIRST|SECOND|THIRD|FOURTH|\d+(?:ST|ND|RD|TH)|TYPICAL) FLOOR"
_DIR=r"(?:FRONT|REAR|BACK|SIDE|LEFT|RIGHT|NORTH|SOUTH|EAST|WEST|[NSEW])"
_PATTERNS=(
    ("floor_plan",rf"(?:PLAN|FLOOR PLAN|{_FLOOR} PLAN|PLAN VIEW|ARCHITECTURAL PLAN|CODE FLOOR PLAN)"),
    ("floor_label",_FLOOR),
    ("roof_plan",r"ROOF PLAN"),
    ("site_plan",r"SITE PLAN"),
    ("electrical_plan",r"(?:ELECTRICAL|LIGHTING|POWER) PLAN"),
    ("mechanical_plan",r"(?:MECHANICAL|HVAC) PLAN"),
    ("plumbing_plan",r"PLUMBING PLAN"),
    ("structural_plan",r"(?:STRUCTURAL|FOUNDATION|FRAMING|SLAB) PLAN"),
    ("section",r"(?:SECTION(?: (?:[A-Z]|[A-Z]?\d{1,4})(?:\s*[-–]\s*(?:[A-Z]|[A-Z]?\d{1,4}))?)?|(?:COVER|FRAME|CROSS|LONGITUDINAL|TRANSVERSE|TYPICAL|WALL) SECTION)"),
    ("elevation",rf"(?:ELEVATION(?: (?:[A-Z]|[A-Z]?\d{{1,4}}[A-Z]?))?|{_DIR} ELEVATION)"),
    ("detail",r"(?:DETAIL(?: (?:[A-Z]|[A-Z]?\d{1,4}[A-Z]?))?|(?:(?!SEE |REFER |STANDARD |TYPICAL DETAIL |GENERAL |NOTE )[A-Z][A-Z0-9-]{0,19} ){1,5}DETAIL)"),
    ("view",r"(?:TOP|BOTTOM|FRONT|REAR|SIDE|ISOMETRIC|PERSPECTIVE) VIEW"),
    ("riser_diagram",r"RISER DIAGRAM"),
    ("sheet_identity",r"SHEET (?:NO\.?|NUMBER)\s*:\s*[A-Z0-9.\-]{1,20}"),
)
_SCALE=re.compile(r"(?:SCALE\s*:?\s*)?(?:N\.?\s*T\.?\s*S\.?|NOT TO SCALE|NO SCALE|DO NOT SCALE(?: DRAWINGS?)?)|SCALE\s*:?\s*(?:AS (?:SHOWN|INDICATED)|\d+\s*:\s*\d+|[0-9 /.'\"′″–-]{1,20}\s*=\s*[0-9 /.'\"′″–-]{1,20})")

def classify_literal(literal):
    text=" ".join(literal.upper().split())
    if _SCALE.fullmatch(text):
        return "scale_label"
    for kind,pattern in _PATTERNS:
        if re.fullmatch(pattern,text):
            return kind
    return None

# Native scalar text can split at quotes, equals signs and artificial line
# breaks. Reassemble ONLY an explicit scale statement with geometrically
# compatible native character positions; keep the exact raw span too.
# Extend the incumbent literal scale grammar only for PDFium's generated
# line separators; geometric validation below prevents cross-line assembly.
_SCALE_VALUE=SCALE_EXPRESSION.pattern.replace(r"[ \t]",r"[ \t\r\n]")
_SCALE_SPAN=re.compile(r"\bSCALE\s*:?\s*(?:N\.?\s*T\.?\s*S\.?|NOT TO SCALE|NO SCALE|AS (?:SHOWN|INDICATED)|"+SCALE_RATIO.pattern+"|"+_SCALE_VALUE+")",re.I)


def _scale_labels(chars,rotation):
    # PDFium produces one character per record. A missing or multi-codepoint
    # record cannot silently shift the recorded source span.
    if any(len(c.get("text") or "")>1 for c in chars):return []
    raw="".join(c.get("text") or "\u0000" for c in chars)
    found=[]
    for match in _SCALE_SPAN.finditer(raw):
        a,b=match.span();span=chars[a:b]
        visible=[c for c in span if not (c.get("text") or "").isspace()]
        if not visible or any(c.get("pdfium_generated_flag")!=0 or c.get("unicode_map_error_flag")!=0
            or not c.get("bbox_user_points") for c in visible):continue
        boxes=[c["bbox_user_points"] for c in visible]
        def oriented(box):
            x0,y0,x1,y1=box
            return {0:(x0,y0,x1,y1),90:(y0,-x1,y1,-x0),180:(-x1,-y1,-x0,-y0),270:(-y1,x0,-y0,x1)}[rotation]
        ob=[oriented(box) for box in boxes]
        height=statistics.median([q[3]-q[1] for q in ob])
        if height<=0 or not math.isfinite(height):continue
        if max(q[3] for q in ob)-min(q[1] for q in ob)>height*2.2:continue
        if any(not -height<=n[0]-p[2]<=height*4 for p,n in zip(ob,ob[1:])):continue
        literal=match.group()
        display=re.sub(r"(?<=['′])\s*([-–])\s*",r"\1",literal)
        display=re.sub(r"\s+"," ",display).strip()
        found.append({"literal":display,"native_literal":literal,"source_char_range":[a,b],
                      "bbox_user_points":[min(q[0] for q in boxes),min(q[1] for q in boxes),max(q[2] for q in boxes),max(q[3] for q in boxes)],
                      "kind":"scale_label"})
    return found

def review_sheet(db,vid,page):
    row,_,archive=_current(db,vid,{".pdf"})
    stored=read_page(db,vid,page)
    if stored.get("status")!="NATIVE_TEXT_CAPTURED":
        raise ValueError("Native source text receipt unavailable. Use Read visible text on the original sheet.")
    m=stored["manifest"]
    fresh,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_source_manifests","page":page})
    def stable(v):return {k:x for k,x in v.items() if k not in ("run_id","first_ordinal")}
    if stable(m)!=stable(fresh["text_manifest"]):raise ValueError("Stored native text differs from original.")
    labels=_oriented_labels(stored["characters"],m["page_bbox"],m["rotation"],max_groups=10000,max_text=200000)
    candidates=[dict(label,kind=kind) for label in labels if (kind:=classify_literal(label["literal"]))]
    scales=_scale_labels(stored["characters"],m["rotation"])
    def overlaps(a,b):return max(a[0],b[0])<min(a[1],b[1])
    candidates=[r for r in candidates if not (r["kind"]=="scale_label" and any(overlaps(r["source_char_range"],q["source_char_range"]) for q in scales))]
    candidates.extend(scales)
    candidates.sort(key=lambda r:r["source_char_range"])
    if len(candidates)>500:raise ValueError("Caption candidate budget exceeded; use selected-region review.")
    return {"status":"REVIEW_ONLY","file_version_id":vid,"page":page,"source_path":row["source_path"],
        "source_sha256":row["sha256"],"native_text_manifest":m["chunk_set_sha256"],"page_bbox":m["page_bbox"],
        "rotation":m["rotation"],"coordinate_frame":m["coordinate_frame"],"unresolved_native_characters":m.get("unresolved_native_characters",0),
        "candidate_labels":candidates,"native_text_groups":len(labels),"visual_completeness":"NOT_ESTABLISHED",
        "view_boundaries":"NOT_ESTABLISHED","scale_associations":"NOT_ESTABLISHED","quantity_approved":False,
        "limitations":"Candidates only; floor labels may be datum markers or view captions. Separate repeated title-block and view labels. Missing or outlined text needs original visual review. Scale labels do not authorize measurement."}

def _fact(db,r):
    fid="fact_sheet_register_"+hashlib.sha256(canonical([db.project_id,r]).encode()).hexdigest()
    loc={"page":r["page"],"receipt":r}
    return Fact(fid,db.project_id,FACT_TYPE,"drawing_sheet",str(r["page"]),{"file_version_id":r["file_version_id"]},
        {"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,r,None,FactStatus.CANDIDATE,1.0,METHOD,
        [FactInput(r["file_version_id"],loc,"deterministic")],db._ts(),db._ts())

def save_review(db,r):
    fresh=review_sheet(db,r["file_version_id"],r["page"])
    if canonical(fresh)!=canonical(r) or not r["candidate_labels"]:raise ValueError("No current native caption evidence to save.")
    f=_fact(db,fresh);FactRepository(db).save_facts([f]);return f.fact_id

def review_fact(db,fact,result):
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=METHOD:raise ValueError("Review candidate unavailable.")
        rows=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if len(rows)!=1 or rows[0][2]!="deterministic":raise ValueError("Source binding changed.")
        loc=json.loads(rows[0][1])
        r=review_sheet(db,rows[0][0],loc["page"])
        if canonical(loc)!=canonical({"page":r["page"],"receipt":r}) or canonical(r)!=canonical(json.loads(fact["value_json"])) or _fact(db,r).fact_id!=fact["fact_id"]:
            raise ValueError("Sheet review changed.")
        result.update(status="REVIEW_ONLY",reason="NATIVE_CAPTION_CANDIDATES_VERIFIED",unique_matching_hashes=1,
            matches=[{"relation":"NATIVE_CAPTION_CANDIDATE","file_version_id":r["file_version_id"],"source_path":r["source_path"],"page_no":r["page"],
                "location_label":f"Page {r['page']} | source chars {a['source_char_range']} | {a['bbox_user_points']}","literal":a["literal"]} for a in r["candidate_labels"]])
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ArithmeticError):result["reason"]="DRAWING_SHEET_SOURCE_OR_CANDIDATE_CHANGED"
    return result
