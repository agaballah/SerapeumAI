"""Version-bound source viewport receipt, no mapping to measured geometry."""
from src.engine.extractors.pdf_viewport_evidence import SOURCE_SCHEMA,source_digest,MAX_SOURCE_VIEWPORTS

def read_viewport_source(archive,source_sha,meta):
    hold=lambda why:{"status":"HOLD","reason":why,"records":[],"can_govern_measurement":False}
    if archive is None:return hold("EXACT_ARCHIVE_UNAVAILABLE")
    r=meta.get("authored_viewport_source")
    if not isinstance(r,dict) or r.get("schema")!=SOURCE_SCHEMA or r.get("source_sha256")!=source_sha:
        return hold("SOURCE_VIEWPORT_RECEIPT_UNAVAILABLE")
    records=r.get("records");count=r.get("declared_count");status=r.get("status");holds=r.get("holds")
    try:
        if (not isinstance(records,list) or len(records)>MAX_SOURCE_VIEWPORTS or len(records)!=r.get("captured_count")
            or type(count) is not int or count<len(records) or r.get("can_govern_measurement") is not False
            or not isinstance(holds,list) or status not in ("CAPTURED","PARTIAL_SOURCE_HOLD")
            or (status=="CAPTURED" and (len(records)!=count or holds or any(x.get("holds") for x in records)))
            or [x["viewport_index"] for x in records]!=list(range(1,len(records)+1)) or source_digest(records)!=r.get("content_sha256")):
            return hold("SOURCE_VIEWPORT_RECEIPT_MISMATCH")
        return {"status":status,"records":records,"declared_count":count,"holds":holds,"can_govern_measurement":False}
    except (ValueError,TypeError,KeyError,AttributeError):return hold("SOURCE_VIEWPORT_RECEIPT_MISMATCH")
