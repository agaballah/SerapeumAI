"""Engineer-selected drawing evidence from exact native PDF source, unscaled.

This is a selected-region document-understanding skill. Source labels and
possible paired strokes never establish visibility, element identity or size.
"""
import hashlib
import itertools
import json
import math
from src.analysis_engine.geometry_rules import parallel_source_metrics
from src.application.services.pdfium_raw_vector_review import read_page as read_vector
from src.application.services.pdfium_raw_text_review import read_page as read_text
from src.application.services.pdfium_path_coordinates import project_verified_page
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
from src.infra.persistence.original_archive import current_mounted_source_matches
from src.infra.services.document_reader_process import execute_document_review

FACT_TYPE="project.observation.pdf_drawing_region"
METHOD="SELECTED_PDF_SOURCE_REGION_V1"
FRAME="pdf_default_user_space_unrotated"


def _inside(box,point):
    return box[0]<=point[0]<=box[2] and box[1]<=point[1]<=box[3]


def _distance(point,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    t=max(0,min(1,((point[0]-a[0])*dx+(point[1]-a[1])*dy)/(dx*dx+dy*dy)))
    return math.dist(point,(a[0]+t*dx,a[1]+t*dy))


def _crosses(box,a,b):
    """Conservative segment bbox intersection (exact source endpoints retained)."""
    return min(a[0],b[0])<=box[2] and max(a[0],b[0])>=box[0] and min(a[1],b[1])<=box[3] and max(a[1],b[1])>=box[1]


def _labels(chars,box,*,max_groups=100,max_text=4096):
    # Contiguous selected non-generated positioned characters; split when
    # source order/line breaks or geometry no longer represents one run.
    groups=[];run=[];pending=[]
    def flush():
        if run:
            a,b=run[0]["char_index"],run[-1]["char_index"]+1
            boxes=[c["bbox_user_points"] for c in run if c.get("bbox_user_points") and not c["text"].isspace()]
            if boxes:
                groups.append({"literal":"".join(c["text"] for c in run),"source_char_range":[a,b],
                               "bbox_user_points":[min(x[0] for x in boxes),min(x[1] for x in boxes),max(x[2] for x in boxes),max(x[3] for x in boxes)]})
        run.clear();pending.clear()
    for c in chars:
        s=c.get("text") or "";b=c.get("bbox_user_points")
        if s in ("\r","\n") or not s:flush();continue
        if s.isspace():
            if run:pending.append(c)
            continue
        if (not b or not all(_inside(box,p) for p in (b[:2],b[2:])) or c["pdfium_generated_flag"]!=0 or c["unicode_map_error_flag"]!=0):
            flush();continue
        if run:
            prev=run[-1]["bbox_user_points"]
            if min(prev[3],b[3])<=max(prev[1],b[1]) or abs(b[0]-prev[2])>max(12,4*(prev[3]-prev[1])):flush()
        run.extend(pending);pending.clear();run.append(c)
        if len(groups)>max_groups:raise ValueError("Select a smaller source region.")
    flush()
    if len(groups)>max_groups or sum(len(g["literal"]) for g in groups)>max_text:raise ValueError("Select a smaller source region.")
    return groups


def source_frame(db,vid,page):
    row=resolve_inspector_version(db,file_version_id=vid)
    if row["registry_project_id"]!=db.project_id or not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"]) or not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(db.project_id,row["source_path"],row["sha256"])).fetchone():raise ValueError("Select a current source in the active project.")
    archive=verified_inspector_archive(db,row)
    vector=read_vector(db,vid,page);text=read_text(db,vid,page)
    if vector["status"]!="RAW_VECTOR_CAPTURED" or text["status"]!="NATIVE_TEXT_CAPTURED":raise ValueError("Complete native vector and text source receipts required.")
    fresh,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_source_manifests","page":page})
    for stored,recaptured in ((vector["manifest"],fresh["vector_manifest"]),(text["manifest"],fresh["text_manifest"])):
        # Compare every stable field, excluding run-specific storage offsets.
        if {k:v for k,v in stored.items() if k not in ("run_id","first_ordinal")}!={k:v for k,v in recaptured.items() if k not in ("run_id","first_ordinal")}:
            raise ValueError("Original native source manifest differs.")
    projected=project_verified_page(vector)
    if projected["status"]!="PROJECTED_SOURCE_PATHS":raise ValueError("Exact native source geometry unavailable.")
    if projected["page_frame"]["rotation"]!=text["manifest"]["rotation"] or any(abs(a-b)>.01 for a,b in zip(projected["page_frame"]["box"],text["manifest"]["page_bbox"])):
        raise ValueError("Native text and vector coordinate frames differ.")
    return row,projected,text


def review_region(db,vid,page,rectangle):
    row,vector,text=source_frame(db,vid,page)
    pbox=vector["page_frame"]["box"]
    if not isinstance(rectangle,(list,tuple)) or len(rectangle)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in rectangle):raise ValueError("Select an exact bounded source region.")
    box=list(rectangle)
    if not (0<box[2]-box[0]<=300 and 0<box[3]-box[1]<=300 and _inside(pbox,box[:2]) and _inside(pbox,box[2:])):raise ValueError("Select a smaller region inside the original page (max 300 page points each side).")
    labels=_labels(text["characters"],box)
    center=((box[0]+box[2])/2,(box[1]+box[3])/2)
    edges=[]
    for path in vector["paths"]:
        if not path["stroke"] or path["fill_mode"] or path["exposed_clip_paths"]>0 or any(c["exposed_clip_paths"]>0 for c in path["ancestor_form_clip_counts"]):continue
        prev=None
        for i,k,x,y,c in path["points"]:
            point=(x,y)
            if k==2:prev=point
            elif k==0 and prev:
                if math.dist(prev,point)>=15 and _crosses(box,prev,point) and _distance(center,prev,point)<=15:
                    edges.append({"occurrence":path["source_occurrence"],"segment":i,"points":[list(prev),list(point)]})
                prev=point
            else:prev=None
    if len(edges)>100:raise ValueError("Select a smaller or less congested source region.")
    pairs=[]
    for a,b in itertools.combinations(edges,2):
        result=parallel_source_metrics(*a["points"],*b["points"],15)
        if result and result["separation_source"]>=2 and result["overlap_source"]>=15:
            pairs.append({"edges":[a,b],"separation_page_points":result["separation_source"],"overlap_page_points":result["overlap_source"]})
    if len(pairs)>100:raise ValueError("Select a smaller or less congested source region.")
    return {"status":"REVIEW_ONLY","source_path":row["source_path"],"source_sha256":row["sha256"],"file_version_id":vid,"page":page,"region_user_points":box,"coordinate_frame":FRAME,"visibility":"NOT_CERTIFIED","calibration":"NOT_USED","labels":labels,"parallel_stroke_candidates":pairs,"geometry_manifest":vector["chunk_set_sha256"],"text_manifest":text["manifest"]["chunk_set_sha256"],"engineering_element_verified":False,"quantity_approved":False}


def _fact(db,receipt):
    from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
    fid="fact_pdf_drawing_region_"+hashlib.sha256(canonical([db.project_id,receipt]).encode()).hexdigest()
    loc={"page":receipt["page"],"region_user_points":receipt["region_user_points"],"receipt":receipt}
    return Fact(fid,db.project_id,FACT_TYPE,"pdf_drawing_region",str(receipt["region_user_points"]),{"file_version_id":receipt["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,receipt,None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(receipt["file_version_id"],loc,"deterministic")],db._ts(),db._ts())


def save_review(db,receipt):
    from src.domain.facts.repository import FactRepository
    actual=review_region(db,receipt["file_version_id"],receipt["page"],receipt["region_user_points"])
    if canonical(receipt)!=canonical(actual):raise ValueError("Selected drawing observation differs from source.")
    if not (actual["labels"] or actual["parallel_stroke_candidates"]):raise ValueError("No qualified source observation in this selection.")
    f=_fact(db,actual)
    FactRepository(db).save_facts([f])
    return f.fact_id


def review_fact(db,fact,result):
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=METHOD:raise ValueError("Observation not current candidate.")
        rows=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if len(rows)!=1 or rows[0][2]!="deterministic":raise ValueError("Exact source input required.")
        loc=json.loads(rows[0][1]);receipt=review_region(db,rows[0][0],loc["page"],loc["region_user_points"])
        rebuilt=_fact(db,receipt)
        if rebuilt.fact_id!=fact["fact_id"] or canonical(receipt)!=canonical(loc["receipt"]) or canonical(receipt)!=canonical(json.loads(fact["value_json"])):raise ValueError("Saved source observation changed.")
        result.update(status="REVIEW_ONLY",reason="UNSCALED_NATIVE_REGION_VERIFIED",unique_matching_hashes=1,matches=[{"relation":"UNSCALED_SOURCE_REGION","file_version_id":receipt["file_version_id"],"source_path":receipt["source_path"],"page_no":receipt["page"],"location_label":f"Page {receipt['page']} | unscaled region {receipt['region_user_points']}","literal":"; ".join(r["literal"] for r in receipt["labels"]) or "Parallel source strokes; no element or quantity."}])
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ArithmeticError):result["reason"]="DRAWING_REGION_SOURCE_OR_CANDIDATE_CHANGED"
    return result
