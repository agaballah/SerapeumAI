"""Exact raw type-33 escaped literal marker review, using incumbent DGN reader.
Native display number, style, point-role association and quantity stay held."""
import hashlib,json
from src.engine.extractors.pdfium_vector_evidence import canonical

MAX_DIMENSION_RECORDS=2048
MAX_MARKERS=4096

def _validate_record(identifier,raw,source_sha,derivative_sha):
    if source_sha!=derivative_sha or not isinstance(identifier,str):raise ValueError("DGN source identity differs.")
    obj=raw["raw"];obs=raw["dimension_source_observation"]
    if obj["element_type"]!=33 or identifier!=f"{raw['model_storage_path']}:{obj['index']}" or obs["display_value_status"]!="NOT_DECODED_REVIEW_ONLY":
        raise ValueError("DGN native dimension occurrence identity differs.")
    value=obj["raw_bytes"];data=bytes.fromhex(value["data"])
    if value["encoding"]!="hex":raise ValueError("DGN original byte receipt unavailable.")
    markers=[]
    for m in obs["escaped_marker_observations"]:
        a,b,c=(m[k] for k in ("marker_offset_bytes","literal_offset_bytes","literal_end_exclusive_bytes"))
        literal=bytes.fromhex(m["literal_hex"])
        if (any(type(x) is not int for x in (a,b,c)) or not 0<=a<b<c<len(data) or b!=a+4
            or data[a:b]!=b"\xff\xfe\x01\x00" or data[b:c]!=literal or data[c]!=0
            or not literal or not all(32<=x<127 for x in literal) or literal.decode("ascii")!=m["literal_ascii"]
            or m["status"]!="RAW_ESCAPED_TEXT_OBSERVATION_ONLY"):
            raise ValueError("DGN native dimension marker byte span differs.")
        markers.append({"native_record_id":identifier,**m})
    return {"native_record_id":identifier,"raw_record_sha256":hashlib.sha256(data).hexdigest(),
            "source_type":33,"markers":markers,"native_display_value_status":obs["display_value_status"]}

def _inventory(records,source_sha,dimension_count,marker_count):
    if type(dimension_count) is not int or type(marker_count) is not int or not 0<=dimension_count<=MAX_DIMENSION_RECORDS or not 0<=marker_count<=MAX_MARKERS:
        raise ValueError("DGN dimension review budget/manifest held.")
    out=[];seen=set()
    for identifier,raw,derivative_sha in records:
        if identifier in seen:raise ValueError("Duplicate native DGN dimension identity.")
        seen.add(identifier);out.append(_validate_record(identifier,raw,source_sha,derivative_sha))
    if len(out)!=dimension_count or sum(len(x["markers"]) for x in out)!=marker_count:raise ValueError("DGN dimension source record inventory differs.")
    return sorted(out,key=lambda x:x["native_record_id"])

def persisted_inventory(db,ident,native):
    rows=db.execute("""SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records
        WHERE file_version_id=? AND run_id=? AND json_type(raw_json,'$.dimension_source_observation')='object'
        ORDER BY native_or_derivative_id""",(ident["file_version_id"],ident["extraction_run_id"])).fetchall()
    return _inventory([(r[0],json.loads(r[1]),r[2]) for r in rows],ident["source_sha256"],native.get("dimension_source_count"),native.get("dimension_marker_observation_count"))

def recover(db,ident,archive,native):
    from src.infra.services.document_reader_process import execute_reader
    saved=persisted_inventory(db,ident,native)
    from src.infra.persistence.original_archive import extraction_copy
    version=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(ident["file_version_id"],)).fetchone()
    if not version or not version[0]:raise ValueError("DGN original archive path unavailable.")
    # Archive filenames are content-addressed, not .dgn. Reuse the same
    # verified disposable original-suffix copy as normal protected intake.
    with extraction_copy(db.root_dir,ident["source_sha256"],version[0],ident["source_path"]) as copy:
        result=execute_reader("dgn",copy,{"doc_id":"source-review","file_version_id":ident["file_version_id"],"run_id":"source-review","source_sha256":ident["source_sha256"]},include_appenders=False,timeout=90)
    if not result.success:raise ValueError("Protected original DGN reader unavailable.")
    fresh_native=result.metadata.get("native_ezdgn") or {}
    fresh=_inventory([(r["data"]["native_or_derivative_id"],r["data"]["raw"],r["data"]["derivative_sha256"]) for r in result.records if r["type"]=="native_reader_record" and "dimension_source_observation" in r["data"]["raw"]],ident["source_sha256"],fresh_native.get("dimension_source_count"),fresh_native.get("dimension_marker_observation_count"))
    if canonical(fresh)!=canonical(saved):raise ValueError("Fresh original DGN dimension source records differ.")
    markers=[m for x in fresh for m in x["markers"]]
    return {"status":"DGN_RAW_DIMENSION_MARKERS_REVIEW_ONLY","source_sha256":ident["source_sha256"],"dimension_record_count":len(fresh),
            "marker_count":len(markers),"native_dimension_inventory":fresh,"lines":[{"literal":m["literal_ascii"],"native_record_id":m["native_record_id"],"literal_offset_bytes":m["literal_offset_bytes"],"literal_end_exclusive_bytes":m["literal_end_exclusive_bytes"]} for m in markers],
            "native_display_number_status":"HELD_NOT_DECODED","can_govern_truth":False}
