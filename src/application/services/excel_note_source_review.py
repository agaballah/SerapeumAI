"""Read note observation records only from the exact SHA verified archived workbook."""
import json
from src.engine.extractors.excel_note_source import capture_notes,RECORD_TYPE,MAX_NOTES
def read_notes(db,version,run,archive,info):
    hold=lambda why:{"status":"HOLD","reason":why,"records":[]}
    if archive is None or run.get("status") not in ("SUCCESS","PARTIAL"):
        return hold("SOURCE_ARCHIVE_OR_RUN_UNAVAILABLE")
    receipt=info.get("excel_note_source")
    if not isinstance(receipt,dict) or receipt.get("source_sha256")!=version["sha256"]:
        return hold("SOURCE_NOTE_RECEIPT_UNAVAILABLE")
    try:
        rows=db.execute("SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=? ORDER BY ordinal LIMIT ?",(version["file_version_id"],run["run_id"],RECORD_TYPE,MAX_NOTES+1)).fetchall()
        if len(rows)!=receipt["note_count"] or len(rows)>MAX_NOTES:return hold("SOURCE_NOTE_COUNT_MISMATCH")
        persisted=[]
        for r in rows:
            raw=json.loads(r[1])
            if r[2]!=version["sha256"] or r[0]!="excel-note:"+raw["id"]:return hold("SOURCE_NOTE_IDENTITY_MISMATCH")
            persisted.append(raw)
        checked,actual=capture_notes(archive,version["sha256"])
        if checked!=receipt or actual!=persisted:return hold("SOURCE_NOTE_ARCHIVE_MISMATCH")
        return {"status":checked["status"],"records":persisted,"can_govern_truth":False,"held_parts":checked["held_parts"]}
    except (ValueError,TypeError,KeyError,OSError):return hold("SOURCE_NOTE_RECORD_UNAVAILABLE")
