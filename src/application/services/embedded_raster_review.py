"""Engineer-selected embedded original raster review; existing protected OCR.
No new project file, no model truth or facts, no automatic extraction promotion.
"""
import hashlib,json,sys,tempfile
from pathlib import Path
from src.application.services.source_recovery import _source,_rows,_append,digest,VERSION,SKILLS
SKILL="EMBEDDED_RASTER_PRIMARY_OCR_REVIEW"
SKILLS[SKILL]={"description":"Exact selected embedded original raster frame; primary OCR source observations remain unverified. No interpretation, facts or quantity.","operation":"raster_primary_ocr"}
STATUSES=("EMBEDDED_RASTER_OCR_CANDIDATES_REVIEW_ONLY","EMBEDDED_RASTER_OCR_ABSTAINED_REVIEW_ONLY","EMBEDDED_RASTER_OCR_REVIEW_HELD")
def review_key(source_sha,picture_id):
    return "P"+hashlib.sha256((source_sha+"\0"+picture_id).encode()).hexdigest()[:20]

def _input(db,vid,key,language=None):
    from src.application.services.file_inspector_presentation import resolve_inspector_version
    from src.application.services.office_picture_source_review import read_pictures
    from src.engine.extractors.local_ocr import requested_languages,validate_languages
    ident,archive,info=_source(db,vid)
    if ident["file_ext"] not in (".xlsx",".xlsm",".docx",".pptx"):raise ValueError("Select exact native Office original")
    version=resolve_inspector_version(db,file_version_id=vid)
    run=dict(db.execute("SELECT * FROM extraction_runs WHERE run_id=?",(ident["extraction_run_id"],)).fetchone())
    checked=read_pictures(db,version,run,archive,info)
    if checked["status"]=="HOLD":raise ValueError(checked["reason"])
    picks=[r for r in checked["records"] if r["kind"]=="PICTURE" and review_key(ident["source_sha256"],r["id"]).casefold()==key.casefold()]
    if len(picks)!=1 or picks[0]["status"]!="ARCHIVED_LITERAL_REFERENCE":raise ValueError("Exact eligible embedded picture key unavailable")
    pic=picks[0];matches=[x for x in checked["records"] if x["kind"]=="MEDIA" and x["part"]==pic["media_part"]]
    if len(matches)!=1:raise ValueError("Exact archived media source unavailable")
    media=matches[0]
    suffix={"image/png":".png","image/jpeg":".jpg"}.get(media["content_type"].lower())
    if suffix is None:raise ValueError("Unsupported embedded raster representation; EMF/vector/other format retained without rendering")
    if media["size"]>8*1024*1024:raise ValueError("Embedded media exceeds selected-source review byte budget")
    lang=validate_languages(language if language is not None else requested_languages())
    entry={"page":0,"frame":1,"picture_key":review_key(ident["source_sha256"],pic["id"]),
           "picture":pic,"media":media,"suffix":suffix,"language":lang,"eligible_skills":[SKILL],
           "state":"ENGINEER_SELECTED_EMBEDDED_RASTER_SOURCE","reasons":["NATIVE_PICTURE_CUSTODY_NOT_VISIBLE_TEXT"]}
    entry["input_sha256"]=digest([ident,entry])
    plan={"schema":VERSION,"source":ident,"entries":[entry],"assessment_sha256":digest([ident,[entry]]),"can_govern_truth":False}
    return plan,entry,archive

def eligibility(db,vid,key):
    if getattr(sys,"frozen",False):raise ValueError("Installed embedded raster review runtime not yet qualified")
    _,e,_=_input(db,vid,key)
    return {k:e[k] for k in ("picture_key","media","language","frame")}

def review(db,vid,key):
    if getattr(sys,"frozen",False):raise ValueError("Installed embedded raster review runtime not yet qualified")
    from src.infra.services.document_reader_process import execute_document_review
    import zipfile
    plan,entry,a=_input(db,vid,key);ident=plan["source"]
    prior=[r for r in _rows(db,ident) if r["kind"]=="DISPOSITION" and r["input_sha256"]==entry["input_sha256"] and r["status"] in STATUSES]
    if prior:return read_review(db,vid,prior[-1]["receipt_id"])
    # Explicit finite review budget, not automatic scanning.
    used=db.execute("""SELECT COUNT(*),COALESCE(SUM(length(CAST(payload_json AS BLOB))),0) FROM source_recovery_receipts
        WHERE file_version_id=? AND extraction_run_id=? AND status IN (?,?,?)""",(vid,ident["extraction_run_id"],*STATUSES)).fetchone()
    if used[0]>=32 or used[1]>=20*1024*1024:raise ValueError("Embedded review source budget reached")
    m=entry["media"];result=None
    try:
        with zipfile.ZipFile(a) as z:
            if z.getinfo(m["part"]).file_size!=m["size"]:raise ValueError("Embedded media byte count changed")
            b=z.read(m["part"])
        if hashlib.sha256(b).hexdigest()!=m["sha256"]:raise ValueError("Embedded media digest changed")
        if not (b.startswith(b"\x89PNG\r\n\x1a\n") if entry["suffix"]==".png" else b.startswith(b"\xff\xd8\xff")):raise ValueError("Declared embedded image type differs from original bytes")
        with tempfile.TemporaryDirectory(prefix="embedded-raster-review-") as td:
            p=Path(td)/("source"+entry["suffix"]);p.write_bytes(b)
            result,_,_=execute_document_review(p,m["sha256"],{"kind":"raster_primary_ocr","page":1,"language":entry["language"]},suffix=entry["suffix"],timeout=75)
        if result["source_sha256"]!=m["sha256"] or result.get("can_govern_truth") is not False:raise ValueError("Embedded OCR source identity mismatch")
        regions=result["ocr_regions"]
        status=STATUSES[0] if regions["status"]=="OCR_UNVERIFIED" and regions["words"] else STATUSES[1] if not result["text"] and regions["status"]=="OCR_UNVERIFIED" else STATUSES[2]
        body={"entry":entry,"result":result,"selected_skill":SKILL,"no_extraction_coverage_certification":True}
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ImportError) as exc:
        status=STATUSES[2];body={"entry":entry,"result":None,"selected_skill":SKILL,"reason":str(exc)[:300],"no_extraction_coverage_certification":True}
    same,now,_=_input(db,vid,key,entry["language"])
    if same!=plan or now!=entry:raise ValueError("Embedded source changed during OCR review")
    rid=_append(db,plan,"DISPOSITION",status,0,body,entry["input_sha256"],embedded_review_limit=True)
    return read_review(db,vid,rid)

def read_review(db,vid,rid):
    ident,_,_=_source(db,vid)
    rows=[r for r in _rows(db,ident) if r["receipt_id"]==rid and r["kind"]=="DISPOSITION" and r["status"] in STATUSES and r["payload"]["body"].get("selected_skill")==SKILL]
    if len(rows)!=1:raise ValueError("Exact embedded source review not available")
    r=rows[0];body=r["payload"]["body"];e=body["entry"]
    p,entry,_=_input(db,vid,e["picture_key"],e["language"])
    if r["input_sha256"]!=entry["input_sha256"] or e!=entry or p["assessment_sha256"]!=r["payload"]["assessment_sha256"]:raise ValueError("Embedded original evidence changed")
    return r
