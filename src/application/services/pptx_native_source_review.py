"""Read and revalidate exact saved current presentation source, no rendering."""
import json,zipfile
from src.engine.extractors.pptx_native_source import capture,RECORD_TYPE,MAX_RECORDS,MAX_RECORD
from src.engine.extractors.document_preflight import validate_office_package
from src.infra.persistence.original_archive import sha256_file

def read_native_presentation(db,v,run,archive,info):
    def hold(reason):return {"status":"HOLD","reason":reason,"records":[]}
    receipt=info.get("pptx_native_source")
    if archive is None or run.get("status") not in ("SUCCESS","PARTIAL") or not isinstance(receipt,dict):return hold("PPTX_NATIVE_RECEIPT_UNAVAILABLE")
    try:
        if receipt.get("source_sha256")!=v.get("sha256") or sha256_file(archive)!=v["sha256"]:return hold("PPTX_NATIVE_SOURCE_IDENTITY_MISMATCH")
        counts=receipt.get("counts")
        if not isinstance(counts,dict) or any(type(n) is not int or n<0 for n in counts.values()):return hold("PPTX_NATIVE_COUNT_INVALID")
        rows=db.execute("""SELECT native_or_derivative_id,CASE WHEN length(CAST(raw_json AS BLOB))<=? THEN raw_json END,derivative_sha256
            FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=? ORDER BY ordinal LIMIT ?""",(MAX_RECORD,v["file_version_id"],run["run_id"],RECORD_TYPE,MAX_RECORDS+1)).fetchall()
        if len(rows)!=sum(counts.values()) or len(rows)>MAX_RECORDS:return hold("PPTX_NATIVE_COUNT_MISMATCH")
        records=[]
        for rid,raw,digest in rows:
            if raw is None:return hold("PPTX_NATIVE_RECORD_BYTE_LIMIT")
            r=json.loads(raw)
            if not isinstance(r,dict) or r.get("id")!=rid or digest!=v["sha256"]:return hold("PPTX_NATIVE_RECORD_IDENTITY_MISMATCH")
            records.append(r)
        validate_office_package(archive)
        checked,actual=capture(archive,v["sha256"])
        if checked!=receipt or actual!=records:return hold("PPTX_NATIVE_ARCHIVE_MISMATCH")
        return {"status":checked["status"],"records":records,"held_parts":checked["held_parts"],"can_govern_truth":False}
    except (ValueError,TypeError,KeyError,OSError,zipfile.BadZipFile):return hold("PPTX_NATIVE_REVIEW_REFUSED")

def selected_slide_source(db,project_id,project_root,inventory,source_path,source_sha,native_slide_id):
    """Select exact authored slide identity, not visual order inferred by renderer."""
    from src.application.services.file_inspector_presentation import resolve_intake_inspector_source,verified_inspector_archive
    v=resolve_intake_inspector_source(db,project_id,project_root,inventory,source_path,source_sha)
    a=verified_inspector_archive(db,v);row=db.execute("SELECT * FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(v["file_version_id"],)).fetchone()
    if row is None:raise ValueError("Current presentation run unavailable")
    run=dict(row);checked=read_native_presentation(db,v,run,a,json.loads(run["diagnostics_json"]))
    if checked["status"]=="HOLD":raise ValueError(checked["reason"])
    records=checked["records"];orders=[x for x in records if x["kind"]=="SLIDE_ORDER"]
    if len(orders)!=1:raise ValueError("Exact slide order unavailable")
    matches=[x for x in orders[0]["slides"] if x["attributes"].get("id")==native_slide_id and x["status"]=="AUTHORED_SLIDE_REFERENCE"]
    if len(matches)!=1:raise ValueError("Exact authored slide identity required")
    slide=matches[0];part=slide["target_part"]
    # Follow only saved native component relationship declarations within the
    # already verified original. Master/notes/layout links remain authored,
    # no effective/active placeholder inheritance or slide geometry inferred.
    components={x["part"]:x["role"] for x in records if x["kind"]=="COMPONENT"}
    relation={x["owner"]:x["relationships"] for x in records if x["kind"]=="RELATIONSHIPS"}
    related={part};pending=[part];links=[]
    allowed={"SLIDE":{"slideLayout","notesSlide"},"LAYOUT":{"slideMaster"},"NOTES":{"notesMaster"}}
    while pending:
        owner=pending.pop()
        for r in relation.get(owner,[]):
            role=r["attributes"].get("Type","").rsplit("/",1)[-1];dest=r["target_part"]
            if role in allowed.get(components.get(owner),set()) and dest in components and r["status"]=="NATIVE_TARGET_PRESENT":
                links.append(r)
                if dest not in related:related.add(dest);pending.append(dest)
    return {"slide":slide,"component_records":[x for x in records if x["kind"] in ("COMPONENT","COMPONENT_CHUNK") and x["part"] in related],"declared_related_links":links,"source_sha256":source_sha,"rendered_layout":"NOT_RESOLVED","can_govern_truth":False}
