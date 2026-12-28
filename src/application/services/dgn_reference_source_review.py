"""Exact archive-version native V7 attachment evidence; never resolve external paths."""
import json
from src.document_processing.dgn_v7_reference_source import capture_reference

def read_references(db, version, run, archive, info):
    """Only the inspector's already SHA-verified archive may be supplied."""
    hold=lambda reason:{"status":"HOLD","reason":reason,"records":[]}
    if archive is None or run.get("status") not in ("SUCCESS","PARTIAL"):
        return hold("SOURCE_ARCHIVE_OR_RUN_UNAVAILABLE")
    count=info.get("v7_reference_source_count")
    counts=info.get("v7_reference_source_status_counts")
    if not isinstance(count,int) or not isinstance(counts,dict):
        return hold("DGN_REFERENCE_SOURCE_NOT_CAPTURED")
    try:
        rows=db.execute("SELECT raw_json,derivative_sha256 FROM native_reader_records WHERE run_id=? AND file_version_id=? AND json_type(raw_json,'$.v7_reference_attachment_observation') IS NOT NULL ORDER BY ordinal LIMIT 10001",(run["run_id"],version["file_version_id"])).fetchall()
        if len(rows)>10000:return hold("REFERENCE_REVIEW_RECORD_LIMIT")
        if len(rows)!=sum(counts.values()):return hold("REFERENCE_RECORD_COUNT_MISMATCH")
        records=[]; seen=set(); byte_count=0
        size=archive.stat().st_size
        with archive.open("rb") as f:
            for row in rows:
                item=json.loads(row[0])["v7_reference_attachment_observation"]
                offset,n=item["record_offset"],item["record_length"]
                identity=(item["record_index"],offset)
                byte_count+=n
                if (row[1]!=version["sha256"] or identity in seen or not isinstance(offset,int)
                    or not isinstance(n,int) or offset<0 or n<4 or n>131074 or offset+n>size or byte_count>128*1024*1024):
                    return hold("REFERENCE_RECORD_IDENTITY_OR_BOUNDS")
                seen.add(identity);f.seek(offset);data=f.read(n)
                actual=capture_reference(data,item["record_index"],offset,item["element_type"],item["level"],item["deleted"])
                if actual!=item:return hold("REFERENCE_RECORD_ARCHIVE_MISMATCH")
                records.append(item)
        actual_counts={}
        for record in records:
            k=record["status"];actual_counts[k]=actual_counts.get(k,0)+1
        if actual_counts!=counts or len(records)!=count:
            return hold("REFERENCE_STATUS_COUNT_MISMATCH")
        return {"status":"SOURCE_V7_REFERENCES_REVIEW_ONLY" if actual_counts.get("SOURCE_V7_REFERENCE_REVIEW_ONLY",0)==count else "PARTIAL_SOURCE_HOLD",
                "records":records,"can_govern_measurement":False,"dependency_status":"NOT_RESOLVED_OR_OPENED"}
    except (ValueError,TypeError,KeyError,OSError):
        return hold("REFERENCE_RECORD_UNAVAILABLE")
