"""Exact current or explicitly historical source picture review. Never decode media."""
import json,zipfile,hashlib
from src.engine.extractors.office_picture_source import capture,RECORD_TYPE,MAX_RECORDS,MAX_RECORD_BYTES
from src.engine.extractors.document_preflight import validate_office_package
from src.infra.persistence.original_archive import sha256_file

def read_pictures(db,version,run,archive,info):
    def hold(reason):return {"status":"HOLD","reason":reason,"records":[]}
    receipt=info.get("office_picture_source")
    if archive is None or run.get("status") not in ("SUCCESS","PARTIAL") or not isinstance(receipt,dict):
        return hold("SOURCE_PICTURE_RECEIPT_UNAVAILABLE")
    if receipt.get("source_sha256")!=version.get("sha256"):return hold("SOURCE_PICTURE_IDENTITY_MISMATCH")
    try:
        if sha256_file(archive)!=version["sha256"]:return hold("SOURCE_ARCHIVE_SHA_MISMATCH")
        count=receipt.get("counts")
        if not isinstance(count,dict) or any(type(n) is not int or n<0 for n in count.values()):return hold("SOURCE_PICTURE_COUNT_INVALID")
        rows=db.execute("""SELECT native_or_derivative_id,CASE WHEN length(CAST(raw_json AS BLOB))<=? THEN raw_json END,derivative_sha256
            FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=? ORDER BY ordinal LIMIT ?""",(MAX_RECORD_BYTES,version["file_version_id"],run["run_id"],RECORD_TYPE,MAX_RECORDS+1)).fetchall()
        if len(rows)!=sum(count.values()) or len(rows)>MAX_RECORDS:return hold("SOURCE_PICTURE_COUNT_MISMATCH")
        persisted=[]
        for rid,raw,digest in rows:
            if raw is None:return hold("SOURCE_PICTURE_RECORD_BYTE_LIMIT")
            r=json.loads(raw)
            if not isinstance(r,dict) or r.get("id")!=rid or digest!=version["sha256"]:return hold("SOURCE_PICTURE_RECORD_IDENTITY_MISMATCH")
            persisted.append(r)
        # Re-check exact source paths and relationships on the immutable archive,
        # no media parser or pixel decode, same bounded Office preflight.
        validate_office_package(archive)
        actual,records=capture(archive,version["sha256"])
        if actual!=receipt or records!=persisted:return hold("SOURCE_PICTURE_ARCHIVE_MISMATCH")
        return {"status":actual["status"],"records":persisted,"held_parts":actual["held_parts"],"can_govern_truth":False}
    except (ValueError,KeyError,TypeError,OSError,zipfile.BadZipFile):return hold("SOURCE_PICTURE_REVIEW_REFUSED")

def selected_picture_bytes(db,project_id,project_root,inventory,source_path,source_sha,picture_id):
    """On demand exact current selected archive member, raw bytes not decoded."""
    from src.application.services.file_inspector_presentation import resolve_intake_inspector_source,verified_inspector_archive
    v=resolve_intake_inspector_source(db,project_id,project_root,inventory,source_path,source_sha)
    archive=verified_inspector_archive(db,v)
    row=db.execute("SELECT * FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(v["file_version_id"],)).fetchone()
    if row is None:raise ValueError("No current picture source run")
    r=dict(row);info=json.loads(r["diagnostics_json"]);checked=read_pictures(db,v,r,archive,info)
    if checked["status"]=="HOLD":raise ValueError(checked["reason"])
    records=checked["records"]
    picks=[x for x in records if x["id"]==picture_id and x["kind"]=="PICTURE" and x["status"]=="ARCHIVED_LITERAL_REFERENCE"]
    if len(picks)!=1:raise ValueError("Exact eligible picture occurrence required")
    pick=picks[0];media=[x for x in records if x["kind"]=="MEDIA" and x["part"]==pick["media_part"]]
    if len(media)!=1:raise ValueError("Exact archived media unavailable")
    evidence=media[0]
    with zipfile.ZipFile(archive) as z:
        if z.getinfo(evidence["part"]).file_size!=evidence["size"] or evidence["size"]>8*1024*1024:raise ValueError("Selected picture byte budget exceeded")
        b=z.read(evidence["part"])
    if hashlib.sha256(b).hexdigest()!=evidence["sha256"]:raise ValueError("Selected picture digest mismatch")
    # Raw binary source only. A future review worker must decode/render under its own limits.
    return {"picture":pick,"media":evidence,"bytes":b,"source_sha256":source_sha,"can_govern_truth":False}
