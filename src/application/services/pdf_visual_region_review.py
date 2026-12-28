"""Exact source-located visual PDF observation, independent of native extraction."""
import hashlib,json
from PIL import Image
from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
from src.infra.persistence.original_archive import current_mounted_source_matches
from src.infra.services.document_reader_process import execute_document_review
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository
FACT_TYPE="project.observation.pdf_visual_region"
METHOD="SELECTED_PDF_PIXELS_AND_OCR_REVIEW_V1"

def _source(db,vid):
    row=resolve_inspector_version(db,file_version_id=vid)
    if row["file_ext"].lower()!=".pdf" or row["registry_project_id"]!=db.project_id or not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"]) or not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(db.project_id,row["source_path"],row["sha256"])).fetchone():
        raise ValueError("Select current archived PDF source in this project.")
    extraction=db.execute("SELECT status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
    if not extraction or extraction[0] not in ("SUCCESS","PARTIAL"):raise ValueError("Current source intake incomplete.")
    return row,verified_inspector_archive(db,row)

def preview_frame(db,vid,page):
    row,path=_source(db,vid)
    result,pix,raw=execute_document_review(path,row["sha256"],{"kind":"pdf_render","page":page,"backend":"pdfium","zoom":1,"with_frame":True,"review":True})
    return row,result["frame"],Image.frombytes("RGB",(pix["width"],pix["height"]),raw)

def review_region(db,vid,page,box,*,language,rotation=0,psm=7):
    row,path=_source(db,vid)
    op={"kind":"pdf_visual_region","page":page,"region":box,"rotation":rotation,"psm":psm,"language":language}
    data,pix,raw=execute_document_review(path,row["sha256"],op,timeout=35)
    receipt={**data,"source_path":row["source_path"],"file_version_id":vid,"oriented_crop_rgb_sha256":pix["sha256"]}
    return Image.frombytes("RGB",(pix["width"],pix["height"]),raw),receipt

def _recompute(db,r):
    image,actual=review_region(db,r["file_version_id"],r["page"],r["region_user_points"],language=r["language"],rotation=r["rotation"],psm=r["psm"])
    image.close()
    if canonical(actual)!=canonical(r):raise ValueError("Original crop or OCR observation changed; select again.")
    return actual

def _fact(db,r,literal,recovery_link=None):
    if not isinstance(literal,str) or not literal.strip() or len(literal)>4096:raise ValueError("Enter the visible text exactly (not an inferred dimension).")
    val={"engineer_selected_literal":literal,"ocr_reading":r["text"],"ocr_status":r["ocr_status"],"authority":"SOURCE_REVIEW_ONLY"}
    loc={"page":r["page"],"region_user_points":r["region_user_points"],"receipt":r,"engineer_selected_literal":literal}
    if recovery_link is not None:
        from src.application.services.source_recovery_review import verify_selected_crop
        link=verify_selected_crop(db,recovery_link,r)
        loc["source_recovery_review"]={**link,"decision":"ENGINEER_ENTERED_VISIBLE_LITERAL","matches_raw_candidate":literal==link["raw_candidate"]}
        val["source_recovery_review"]={"recovery_receipt_id":link["recovery_receipt_id"],"raw_line_index":link["raw_line_index"],"matches_raw_candidate":literal==link["raw_candidate"]}
    fid="fact_pdf_visual_"+hashlib.sha256(canonical([db.project_id,loc]).encode()).hexdigest()
    return Fact(fid,db.project_id,FACT_TYPE,"pdf_visual_region",str(r["region_user_points"]),{"file_version_id":r["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,val,None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(r["file_version_id"],loc,"deterministic")],db._ts(),db._ts())

def save_review(db,receipt,literal,*,recovery_link=None):
    actual=_recompute(db,receipt);f=_fact(db,actual,literal,recovery_link)
    if recovery_link is not None:
        previous=db.execute("SELECT status FROM facts WHERE fact_id=?",(f.fact_id,)).fetchone()
        if previous and previous[0]!="CANDIDATE":raise ValueError("This exact observation has already been rejected or closed. Its decision is retained; enter a corrected literal only if the original warrants it.")
        old=db.execute("""SELECT f.fact_id FROM facts f JOIN fact_inputs fi ON fi.fact_id=f.fact_id
            WHERE f.project_id=? AND f.status='CANDIDATE' AND f.fact_type=? AND fi.file_version_id=?
            AND json_extract(fi.location_json,'$.source_recovery_review.recovery_receipt_id')=?
            AND json_extract(fi.location_json,'$.source_recovery_review.raw_line_index')=?""",
            (db.project_id,FACT_TYPE,receipt["file_version_id"],recovery_link["recovery_receipt_id"],recovery_link["raw_line_index"])).fetchall()
        if any(row[0]!=f.fact_id for row in old):raise ValueError("A reviewed observation already exists for this recovered line. Reject it in Project Facts before entering a correction.")
    FactRepository(db).save_facts([f])
    return f.fact_id

def review_fact(db,fact,result):
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=METHOD:raise ValueError("Candidate not available")
        rows=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if len(rows)!=1 or rows[0][2]!="deterministic":raise ValueError("Exact source input required")
        loc=json.loads(rows[0][1]);r=_recompute(db,loc["receipt"])
        link=loc.get("source_recovery_review")
        if link is not None:link={k:v for k,v in link.items() if k not in ("decision","matches_raw_candidate")}
        expected=_fact(db,r,loc["engineer_selected_literal"],link)
        if rows[0][0]!=r["file_version_id"] or expected.fact_id!=fact["fact_id"] or canonical(expected.value)!=canonical(json.loads(fact["value_json"])) or canonical(expected.inputs[0].location)!=canonical(loc):
            raise ValueError("Saved visual observation changed.")
        result.update(status="REVIEW_ONLY",reason="EXACT_PDF_VISUAL_OBSERVATION",unique_matching_hashes=1,matches=[{"relation":"SELECTED_PDF_PIXELS","source_path":r["source_path"],"file_version_id":r["file_version_id"],"page_no":r["page"],"location_label":f"Page {r['page']} | original selected region {r['region_user_points']}","literal":loc["engineer_selected_literal"]}])
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ArithmeticError):result["reason"]="PDF_VISUAL_SOURCE_OR_CANDIDATE_CHANGED"
    return result
