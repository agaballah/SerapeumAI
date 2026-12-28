"""Current immutable raw OCR candidates for explicit original-source review.

No model, new reader or automatic fact writes. A human selects one exact line,
reopens the original crop and enters a visible literal. The fact store only
receives the existing non-governing visual observation after that review.
"""
import math
from src.application.services.source_recovery import _source,_rows,read_current_receipt,PDF_VISUAL_TEXT
from src.application.services.drawing_sheet_review import candidate_region

def _valid_box(b):
    return isinstance(b,list) and len(b)==4 and all(type(x) in (float,int) and math.isfinite(x) for x in b) and b[0]<b[2] and b[1]<b[3]

def _report(db,vid,rid):
    rr=read_current_receipt(db,vid,rid)
    body=rr["payload"]["body"];r=body.get("result") or {}
    if rr["status"]!="RAW_RECOVERY_REVIEW_ONLY" or body.get("selected_skill")!=PDF_VISUAL_TEXT or r.get("status")!="OCR_REVIEW_ONLY" or r.get("source_sha256")!=rr["source_sha256"] or r.get("page")!=rr["page_no"] or not _valid_box(r.get("page_bbox")) or r.get("can_govern_truth") is not False:
        raise ValueError("No current positioned visual recovery receipt.")
    lines=r.get("lines")
    if not isinstance(lines,list) or len(lines)>5000:raise ValueError("Recovered text inventory exceeds review scope.")
    reviewed={}
    for row in db.execute("""SELECT f.fact_id,f.status,fi.location_json FROM facts f
            JOIN fact_inputs fi ON fi.fact_id=f.fact_id WHERE f.project_id=? AND fi.file_version_id=?
            AND f.fact_type='project.observation.pdf_visual_region'
            AND json_extract(fi.location_json,'$.source_recovery_review.recovery_receipt_id')=?""",(db.project_id,vid,rid)):
        import json
        loc=json.loads(row["location_json"]);i=loc["source_recovery_review"]["raw_line_index"]
        reviewed.setdefault(i,[]).append({"fact_id":row["fact_id"],"status":row["status"]})
    p=r["page_bbox"];candidates=[]
    for i,line in enumerate(lines):
        b=line.get("bbox_user_points");literal=line.get("literal")
        if not _valid_box(b) or not isinstance(literal,str) or not literal.strip() or len(literal)>4096 or not (p[0]<=b[0]<b[2]<=p[2] and p[1]<=b[1]<b[3]<=p[3]):continue
        candidates.append({**line,"raw_line_index":i,"native_relation":"RAW_CANDIDATE_NOT_VERIFIED","review_state":"REVIEW_OBSERVATION_SAVED" if any(q["status"]=="CANDIDATE" for q in reviewed.get(i,[])) else "PREVIOUS_OBSERVATION_REJECTED" if reviewed.get(i) else "AWAITING_ORIGINAL_REVIEW","review_observations":reviewed.get(i,[])})
    return {"file_version_id":vid,"page":rr["page_no"],"source_sha256":rr["source_sha256"],"page_bbox":p,
            "ocr_language":r["language"],"ocr_candidates":candidates,"recovery_receipt_id":rid,"recovery_payload_sha256":rr["payload_sha256"],
            "can_govern_truth":False}

def current_page_review(db,vid,page):
    ident,_,_=_source(db,vid)
    rows=[r for r in _rows(db,ident) if r["kind"]=="DISPOSITION" and r["page_no"]==page and r["status"]=="RAW_RECOVERY_REVIEW_ONLY" and r["payload"]["body"].get("selected_skill")==PDF_VISUAL_TEXT]
    if not rows:raise ValueError("No recovered visual text on this page. Request source recovery first.")
    return _report(db,vid,rows[-1]["receipt_id"])

def select_candidate(db,vid,receipt_id,index):
    """Select by original immutable line index, not OCR text or model coordinates."""
    if type(index) is not int:raise ValueError("Select one recovered line.")
    report=_report(db,vid,receipt_id)
    matches=[(i,x) for i,x in enumerate(report["ocr_candidates"]) if x["raw_line_index"]==index]
    if len(matches)!=1:raise ValueError("Exact recovered line unavailable.")
    i,line=matches[0]
    return {"recovery_receipt_id":receipt_id,"recovery_payload_sha256":report["recovery_payload_sha256"],
            "raw_line_index":index,"raw_candidate":line["literal"],"raw_bbox_user_points":line["bbox_user_points"],
            "file_version_id":vid,"page":report["page"],"source_sha256":report["source_sha256"],
            "region_user_points":candidate_region(report,i),"language":report["ocr_language"],"authority":"RAW_CANDIDATE_NOT_VERIFIED"}

def verify_selected_crop(db,link,receipt):
    current=select_candidate(db,link["file_version_id"],link["recovery_receipt_id"],link["raw_line_index"])
    if current!=link or not _valid_box(receipt.get("region_user_points")) or receipt["file_version_id"]!=link["file_version_id"] or receipt["page"]!=link["page"] or receipt.get("source_sha256")!=link["source_sha256"] or any(abs(a-b)>1e-6 for a,b in zip(receipt["region_user_points"],link["region_user_points"])):
        raise ValueError("Recovered line or exact original review crop changed; select again.")
    return current
