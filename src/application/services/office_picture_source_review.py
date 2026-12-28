"""Exact current or explicitly historical source picture review. Never decode media."""
import json,zipfile,hashlib
from src.engine.extractors.office_picture_source import capture,RECORD_TYPE,MAX_RECORDS,MAX_RECORD_BYTES
from src.engine.extractors.document_preflight import validate_office_package
from src.infra.persistence.original_archive import sha256_file

def read_pictures(db,version,run,archive,info):
    def hold(reason):return {"status":"HOLD","reason":reason,"records":[]}
    receipt=info.get("office_picture_source")
    if archive is None or run.get("status") not in ("SUCCESS","PARTIAL"):
        return hold("SOURCE_PICTURE_RECEIPT_UNAVAILABLE")
    if not isinstance(receipt,dict):
        try:
            from src.application.services.source_recovery import _source,assess,_rows,_current_plan_dispositions,_verify_budget_link,OFFICE_PICTURE_CUSTODY
            ident,_,_=_source(db,version["file_version_id"])
            saved=old_receipts(db,ident)
            if saved:
                m,records,rid=saved
                plan,_=assess(db,version["file_version_id"],1);rows=_rows(db,ident)
                done=_current_plan_dispositions(plan,rows).get(1)
                # Interrupted packet write is not approved completed recovery.
                if not done or done["status"]!="RAW_RECOVERY_REVIEW_ONLY" or done["payload"]["body"].get("selected_skill")!=OFFICE_PICTURE_CUSTODY:return hold("SOURCE_PICTURE_RECOVERY_DISPOSITION_PENDING")
                _verify_budget_link(db,ident,done,rows)
                return {"status":m["status"],"records":records,"held_parts":m["held_parts"],"source_recovery_receipt_id":rid,"can_govern_truth":False}
        except (ValueError,KeyError,TypeError,OSError):return hold("SOURCE_PICTURE_RECOVERY_REFUSED")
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

# Separate immutable recovery packets, never replacements for primary records.
PACKET="OFFICE_RAW_PICTURE_PACKET"
MANIFEST="OFFICE_RAW_PICTURE_MANIFEST"
def old_receipts(db,ident):
    from src.application.services.source_recovery import _rows,digest
    from src.engine.extractors.office_picture_source import validate_capture
    rows=_rows(db,ident);manifests=[r for r in rows if r["status"]==MANIFEST]
    if not manifests:return None
    if len(manifests)!=1:raise ValueError("Ambiguous Office picture manifest")
    m=manifests[0];body=m["payload"]["body"];ids=body["packet_ids"]
    if not isinstance(ids,list) or len(ids)>16 or len(ids)!=len(set(ids)):raise ValueError("Invalid picture packet sequence")
    byid={r["receipt_id"]:r for r in rows if r["status"]==PACKET};records=[]
    for i,rid in enumerate(ids):
        r=byid.get(rid)
        if not r or r["payload"]["body"].get("index")!=i:raise ValueError("Missing Office picture packet")
        records.extend(r["payload"]["body"]["records"])
    if digest(records)!=body["record_set_sha256"]:raise ValueError("Office picture packet digest mismatch")
    validate_capture(body["receipt"],records,ident["source_sha256"])
    return body["receipt"],records,m["receipt_id"]

def recover_custody(db,ident,archive):
    from src.application.services.source_recovery import _append,digest,MAX_NATIVE_AUTO_BYTES
    from src.engine.extractors.pdfium_vector_evidence import canonical
    from src.infra.services.document_reader_process import execute_document_review
    existing=old_receipts(db,ident)
    if existing:return existing
    payload,*_=execute_document_review(archive,ident["source_sha256"],{"kind":"office_picture_custody"},suffix=ident["file_ext"],timeout=60)
    receipt,records=payload["receipt"],payload["records"]
    plan={"source":ident,"assessment_sha256":digest([ident,MANIFEST])}
    batches=[];batch=[];size=0
    for r in records:
        n=len(canonical(r).encode())+1
        if batch and size+n>2*1024*1024:batches.append(batch);batch=[];size=0
        batch.append(r);size+=n
    if batch:batches.append(batch)
    if len(batches)>16:raise ValueError("Office picture packet budget")
    h=digest(records);ids=[]
    for i,b in enumerate(batches):
        ids.append(_append(db,plan,"DISPOSITION",PACKET,1,{"index":i,"records":b},digest([ident,PACKET,i,h]),native_budget_limit=MAX_NATIVE_AUTO_BYTES))
    rid=_append(db,plan,"DISPOSITION",MANIFEST,1,{"receipt":receipt,"packet_ids":ids,"record_set_sha256":h},digest([ident,MANIFEST,h]),native_budget_limit=MAX_NATIVE_AUTO_BYTES)
    saved=old_receipts(db,ident)
    if saved!=(receipt,records,rid):raise ValueError("Office picture immutable receipt differs")
    return saved
