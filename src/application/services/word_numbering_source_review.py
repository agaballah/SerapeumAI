"""Revalidate source-only Word numbering from the exact archived original."""
import json,zipfile
from src.engine.extractors.word_numbering_source import capture,RECORD_TYPE,MAX_RECORDS,MAX_RECORD
from src.engine.extractors.document_preflight import validate_office_package
from src.infra.persistence.original_archive import sha256_file

def read_numbering(db,v,run,archive,info):
    def hold(reason):return {"status":"HOLD","reason":reason,"records":[]}
    m=info.get("word_numbering_source")
    if archive is None or run.get("status") not in ("SUCCESS","PARTIAL") or not isinstance(m,dict):return hold("WORD_NUMBERING_RECEIPT_UNAVAILABLE")
    try:
        if m.get("source_sha256")!=v.get("sha256") or sha256_file(archive)!=v["sha256"]:return hold("WORD_NUMBERING_SOURCE_IDENTITY_MISMATCH")
        counts=m.get("counts")
        if not isinstance(counts,dict) or any(type(n) is not int or n<0 for n in counts.values()):return hold("WORD_NUMBERING_COUNT_INVALID")
        rows=db.execute("""SELECT native_or_derivative_id,CASE WHEN length(CAST(raw_json AS BLOB))<=? THEN raw_json END,derivative_sha256
            FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=? ORDER BY ordinal LIMIT ?""",(MAX_RECORD,v["file_version_id"],run["run_id"],RECORD_TYPE,MAX_RECORDS+1)).fetchall()
        if len(rows)!=sum(counts.values()) or len(rows)>MAX_RECORDS:return hold("WORD_NUMBERING_COUNT_MISMATCH")
        records=[]
        for key,raw,sha in rows:
            if raw is None:return hold("WORD_NUMBERING_RECORD_BYTE_LIMIT")
            r=json.loads(raw)
            if not isinstance(r,dict) or r.get("id")!=key or sha!=v["sha256"]:return hold("WORD_NUMBERING_RECORD_IDENTITY_MISMATCH")
            records.append(r)
        validate_office_package(archive)
        checked,actual=capture(archive,v["sha256"])
        if checked!=m or actual!=records:return hold("WORD_NUMBERING_ARCHIVE_MISMATCH")
        return {"status":checked["status"],"records":records,"held_parts":checked["held_parts"],"can_govern_truth":False}
    except (ValueError,TypeError,KeyError,OSError,zipfile.BadZipFile):return hold("WORD_NUMBERING_REVIEW_REFUSED")

def selected_numbering_source(db,project_id,project_root,inventory,source_path,source_sha,paragraph_id):
    from src.application.services.file_inspector_presentation import resolve_intake_inspector_source,verified_inspector_archive
    v=resolve_intake_inspector_source(db,project_id,project_root,inventory,source_path,source_sha)
    archive=verified_inspector_archive(db,v)
    row=db.execute("SELECT * FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(v["file_version_id"],)).fetchone()
    if row is None:raise ValueError("Current Word source run unavailable")
    run=dict(row);data=read_numbering(db,v,run,archive,json.loads(run["diagnostics_json"]))
    if data["status"]=="HOLD":raise ValueError(data["reason"])
    matching=[r for r in data["records"] if r["kind"]=="PARAGRAPH_CONTROL" and r["id"]==paragraph_id]
    if len(matching)!=1:raise ValueError("Exact Word paragraph source locator required")
    return {"paragraph":matching[0],"definitions":[r for r in data["records"] if r["kind"]=="DEFINITIONS"],"source_sha256":source_sha,"displayed_numbering":"NOT_RESOLVED","can_govern_truth":False}
