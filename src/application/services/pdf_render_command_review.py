"""Exact current native rendering-command review; no display or OCR truth."""
import json
from src.engine.extractors.pdfium_text_evidence import mode_evidence,MODE_SCHEMA,PAINT_MODES
from src.application.services.pdfium_raw_text_review import read_page
from src.application.services.source_recovery import _source,_rows,_append,digest

STATUS="PDF_RENDER_COMMAND_REVIEW_ONLY"
def read_current(db,vid,page,*,allow_reinspection=True):
    ident,archive,_=_source(db,vid)
    if ident["file_ext"]!=".pdf" or type(page) is not int or page<1:raise ValueError("Select exact current PDF physical page.")
    raw=read_page(db,vid,page)
    if raw.get("status")!="NATIVE_TEXT_CAPTURED":raise ValueError("Exact native source character custody unavailable.")
    m=raw["manifest"];current=mode_evidence(m,raw["characters"]);receipt_id=None
    if current["status"]=="RENDER_COMMAND_SCOPE_UNAVAILABLE":
        # Legacy record untouched. One selected exact protected replay only.
        input_sha=digest([ident,page,m["chunk_set_sha256"],MODE_SCHEMA])
        saved=[r for r in _rows(db,ident) if r["status"]==STATUS and r["input_sha256"]==input_sha and r["page_no"]==page]
        if len(saved)>1:raise ValueError("Ambiguous immutable rendering-command receipt.")
        if saved:
            item=saved[0];body=item["payload"]["body"]
            if body.get("chunk_set_sha256")!=m["chunk_set_sha256"]:raise ValueError("Rendering-command source chunk changed.")
            current=mode_evidence({**m,"render_command_spans":body["render_command_spans"]},raw["characters"]);receipt_id=item["receipt_id"]
        elif allow_reinspection:
            used=db.execute("SELECT COUNT(*) FROM source_recovery_receipts WHERE file_version_id=? AND extraction_run_id=? AND status=?",(vid,ident["extraction_run_id"],STATUS)).fetchone()[0]
            if used>=32:raise ValueError("Selected rendering-command source review budget held.")
            from src.infra.services.document_reader_process import execute_document_review
            payload,*_=execute_document_review(archive,ident["source_sha256"],{"kind":"pdf_render_command_manifest","page":page},timeout=65)
            fresh=payload["manifest"]
            if fresh.get("status")!="NATIVE_TEXT_CAPTURED" or any(fresh.get(k)!=m.get(k) for k in ("chunk_set_sha256","characters","generated_characters","page_bbox","rotation","backend","coordinate_frame")):raise ValueError("Legacy native source character projection differs; no render command association.")
            current=mode_evidence(fresh,raw["characters"])
            if current["status"]!="RENDER_COMMAND_SCOPE_CAPTURED":raise ValueError("Exact rendering commands held by bounded source reader.")
            body={"chunk_set_sha256":m["chunk_set_sha256"],"render_command_spans":fresh["render_command_spans"]}
            receipt_id=_append(db,{"source":ident,"assessment_sha256":digest([ident,m])},"DISPOSITION",STATUS,page,body,input_sha)
        else:raise ValueError("Legacy rendering-command reinspection required.")
    if current["status"]!="RENDER_COMMAND_SCOPE_CAPTURED":raise ValueError("Rendering-command source scope held.")
    nonpaint=[]
    for a,b,mode,obj in current["spans"]:
        if mode in (3,7,-1):
            nonpaint.append({"char_start":a,"char_end_exclusive":b,"mode":mode,"text_object_encounter_index":obj,
              "literal":"".join(x.get("text") or "" for x in raw["characters"][a:b]),
              "status":"INVISIBLE_COMMAND" if mode==3 else "CLIP_ONLY_COMMAND" if mode==7 else "UNKNOWN_COMMAND"})
    live,_,_=_source(db,vid)
    if live!=ident:raise ValueError("Source changed during rendering-command review.")
    return {"source":ident,"page":page,"status":STATUS,"render_command_spans":current,"nonpainted_or_unknown":nonpaint,
            "raw_character_manifest_sha256":m["chunk_set_sha256"],"source_recovery_receipt_id":receipt_id,
            "visible_text_complete":False,"can_govern_truth":False,"paint_command_is_visibility_proof":False}


def legacy_fact_receipt(db,ident,row):
    """Exact current legacy native paint evidence; no OCR or visible-text claim.
    The original immutable char manifest remains the source, not the replay.
    Return None for an explicitly held/non-applicable rendering-command lane.
    """
    if row["status"]!=STATUS or row["kind"]!="DISPOSITION":return None
    page=row["page_no"]
    p=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(ident["file_version_id"],page)).fetchone()
    pm=json.loads(p[0] or "{}") if p else {}
    m=pm.get("pdfium_raw_text_manifest") or {}
    if pm.get("composition")!="vector" or pm.get("evidence_quality")!="NATIVE" or m.get("status")!="NATIVE_TEXT_CAPTURED" or "render_command_spans" in m:return None
    body=row["payload"]["body"]
    if body.get("chunk_set_sha256")!=m.get("chunk_set_sha256") or row["input_sha256"]!=digest([ident,page,m["chunk_set_sha256"],MODE_SCHEMA]):raise ValueError("Current legacy rendering-command evidence identity differs.")
    mode=mode_evidence({**m,"render_command_spans":body["render_command_spans"]})
    if mode.get("status")!="RENDER_COMMAND_SCOPE_CAPTURED" or mode.get("review_required"):return None
    return {"source_lane":"CURRENT_LEGACY_NATIVE_RENDER_COMMAND_REINSPECTION","raw_receipt_id":None,"disposition_receipt_id":row["receipt_id"],"extraction_run_id":ident["extraction_run_id"],"source_sha256":ident["source_sha256"],"source_char_manifest_sha256":m["chunk_set_sha256"],"render_command_manifest_sha256":mode["sha256"]}


def queue_render_fact_rebuild(controller,review):
    """Selected source review finished before separately scheduled facts."""
    db=controller.db;ident=review["source"];vid=ident["file_version_id"]
    rid=review.get("source_recovery_receipt_id")
    if not rid or controller.active_project_id!=db.project_id:return False
    from src.application.services.source_recovery import assess,record_intake_assessment,queue_current_fact_builder
    rows=_rows(db,ident);row=next((x for x in rows if x["receipt_id"]==rid),None)
    if not row or not legacy_fact_receipt(db,ident,row):return False
    plan,_=assess(db,vid);prior=[r for r in rows if r["kind"]=="ASSESSMENT"]
    if not prior or prior[-1]["payload"]["assessment_sha256"]!=plan["assessment_sha256"] or prior[-1]["payload"]["body"].get("capability_contract")!=plan["capability_contract"]:
        # Never cancel legitimately pending source recovery to force facts.
        if prior and prior[-1]["status"]=="PENDING_APPROVED_RECOVERY":
            from src.application.services.source_recovery import fact_stage
            try:fact_stage(db,vid)
            except ValueError:return False
        record_intake_assessment(db,vid,False,query_scoped=True)
    return queue_current_fact_builder(db,getattr(controller,"job_manager",None),vid)
