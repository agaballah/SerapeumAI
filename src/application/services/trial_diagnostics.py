"""One-click offline diagnostics export from the actual mounted project.

Build from enumerated safe fields, never by copying/redacting arbitrary logs.
No attachments, names, paths, prompts, answers, tokens, databases or dumps.
"""
from __future__ import annotations
from collections import Counter
from pathlib import Path
import json
import hashlib
import math
import platform
import sys
import time
import zipfile

from src.infra.telemetry.trial_events import CATEGORIES,OUTCOMES,UNITS,project_db_path

STATES={"queued","extracting","extracted","partial","review_required","needs_visual","unsupported","failed","building_facts","fact_review_required"}
EXTENSIONS={".pdf",".dwg",".dxf",".dgn",".ifc",".rvt",".rfa",".xer",".mpp",".xml",".csv",".tsv",".doc",".docx",".xls",".xlsx",".xlsm",".ppt",".pptx",".jpg",".jpeg",".png",".bmp",".tif",".tiff",".webp",".txt",".md",".log",".json",".yaml",".yml",".glb",".gltf"}
JOB_TYPES={"INGEST_FILE","EXTRACT","BUILD_FACTS","ANALYZE_DOC","FILE_LINKER","VISION_INDEX"}
JOB_STATES={"PENDING","RUNNING","DEFERRED","COMPLETED","FAILED","CANCELLED"}
WORK_STATES={"IN_PROGRESS","HOLD","PROPOSED"}
READERS={"pdf","word","pptx","text","json","xml","yaml","csv","image","excel","dxf","p6","ifc","native_dwg","native_rvt","mpp","dgn","gltf","unsupported-format"}
# The run table stores extractor.id, not the ingestion route. Keep only
# explicitly recognized IDs; normalize to the established report vocabulary.
READER_IDS={f"{name}-extractor-v1":name for name in ("word","pptx","text","json","xml","yaml","csv","image","excel","dxf","ifc","dgn","field")}
READER_IDS.update({"universal-pdf-extractor-v1":"pdf","p6-extractor-standard":"p6",
                   "native-dwg-review":"native_dwg","native-rvt-review":"native_rvt",
                   "mpp-mpxj-review":"mpp","mspdi-source-review":"xml","excel-register-extractor-v1":"excel",
                   "gltf-native-source-v1":"gltf"})
READERS.add("field")
RUN_STATES={"RUNNING","SUCCESS","PARTIAL","FAILED","CANCELLED"}
BOUNDARIES={"WINDOWS_APPCONTAINER","DEVELOPMENT_PROCESS_ONLY","DEVELOPMENT_PRIVATE_PROFILE_ONLY","SHARED_DOCUMENT_WORKER","MINIMAL_ENVIRONMENT_ONLY"}
NATIVE_STATES={"ARCHIVE_ONLY","NATIVE_REVIEW_ONLY","ARCHIVE_OR_SUMMARY_ONLY","DERIVATIVE_REVIEW_ONLY","NATIVE_GLTF_REVIEW_ONLY","GLTF_SOURCE_HELD"}
LEGACY_STATES={"HOLD_UNAVAILABLE","HOLD_FAILED"}
ASSISTANT_STATES={"READY","LMSTUDIO_NOT_INSTALLED","CLI_NOT_AVAILABLE","SERVER_NOT_RUNNING","CHAT_MODEL_MISSING","EMBEDDING_RUNTIME_NOT_READY","MODEL_NOT_LOADED","UNSUPPORTED_RUNTIME","RUNTIME_UNREACHABLE","PROVISIONING","UNKNOWN"}
ERROR_TYPES={"ValueError","RuntimeError","OSError","FileNotFoundError","PermissionError","PdfReadError","LimitReachedError","TimeoutExpired","MemoryError","CancelledError","CancellationError"}



def _safe(value,allowed):
    return value if isinstance(value,str) and value in allowed else "other"


def _table(db,name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())


def _object(raw):
    try:
        value=json.loads(raw or "{}")
        return value if isinstance(value,dict) else {}
    except (ValueError,TypeError):
        return {}


def _current_extraction(db,project_id,path):
    row=db.execute("""SELECT e.extractor_id,e.started_at,e.ended_at,e.diagnostics_json,e.run_id,e.status
        FROM documents d JOIN file_versions v ON v.sha256=d.file_hash AND v.source_path=d.abs_path
        JOIN file_registry f ON f.file_id=v.file_id AND f.project_id=d.project_id
        JOIN extraction_runs e ON e.file_version_id=v.file_version_id
        WHERE d.project_id=? AND d.abs_path=? ORDER BY v.rowid DESC,e.rowid DESC LIMIT 1""",(project_id,path)).fetchone()
    if not row:
        return {}
    reader,start,end,raw,run_id,status=row
    info=_object(raw)
    count=info.get("raw_record_count",info.get("record_count"))
    if type(count) is not int:
        count=None
    if _table(db,"job_queue"):
        result=db.execute("""SELECT result_json FROM job_queue WHERE project_id=? AND type_name='EXTRACT'
            AND json_valid(result_json) AND json_extract(result_json,'$.run_id')=? ORDER BY rowid DESC LIMIT 1""",
            (project_id,run_id)).fetchone()
        if result:
            result_count=_object(result[0]).get("record_count")
            if type(result_count) is int:count=result_count
    error_class=info.get("type")
    error_text=str(info.get("error","")).casefold()
    if "maximum number of tokens" in error_text:error_reason="pdf_token_limit"
    elif "stream" in error_text and "limit" in error_text:error_reason="stream_limit"
    elif "filename or extension is too long" in error_text:error_reason="path_length"
    elif "permission" in error_text:error_reason="permission"
    elif "timed out" in error_text or "timeout" in error_text:error_reason="reader_timeout"
    elif "budget" in error_text or "memory" in error_text or "limit" in error_text:error_reason="reader_resource_limit"
    elif "appcontainer" in error_text or "isolation" in error_text:error_reason="reader_isolation"
    elif "manifest" in error_text or "digest" in error_text or "identity mismatch" in error_text:error_reason="reader_integrity"
    elif error_text:error_reason="other_error"
    else:error_reason=None
    categories=[]
    if info.get("legacy_conversion_pending") is True:categories.append("legacy_conversion")
    if info.get("native_reader_pending") is True or info.get("mpp_reader_pending") is True:categories.append("native_reader_unavailable")
    if info.get("ocr_holds"):categories.append("ocr_incomplete")
    if info.get("ocr_unverified_pages"):categories.append("ocr_review")
    if info.get("coverage_holds"):categories.append("coverage_review")
    # Never copy free-text hold reasons, paths, versions, or arbitrary metadata.
    native=info.get("native_reader_status")
    legacy=info.get("legacy_conversion_status")
    boundaries={key:_safe(info[key],BOUNDARIES) for key in ("document_reader_process_boundary","derived_reader_boundary","derivative_reader_boundary","converter_boundary","native_doc_source_boundary","process_isolation","ifc_process_isolation") if key in info}
    return {"reader":_safe(READER_IDS.get(reader,reader) if isinstance(reader,str) else reader,READERS),"extraction_status":_safe(status,RUN_STATES),
            "hold_categories":categories,"native_status":_safe(native,NATIVE_STATES) if native is not None else None,
            "legacy_status":_safe(legacy,LEGACY_STATES) if legacy is not None else None,
            "reader_boundaries":boundaries,"record_count":count if count is None or count>=0 else None,
            "elapsed_seconds":max(0,end-start) if type(end) is int and type(start) is int else None,
            "error_class":_safe(error_class,ERROR_TYPES) if isinstance(error_class,str) else None,
            "error_reason":error_reason}

# Static vocabularies only. External metadata is never echoed into diagnostics.
ASSESSMENT_STATES={"PENDING_APPROVED_RECOVERY","MODEL_UNAVAILABLE_HOLD","QUERY_SCOPED_OTHER_GAPS_HELD","NO_ELIGIBLE_RECOVERY_WITH_EXPLICIT_SCOPE","SOURCE_CUSTODY_MISMATCH_HOLD","SOURCE_RECOVERY_DISPOSITION_RECORDED_REVIEW_ONLY"}
DISPOSITION_STATES={"XER_SOURCE_INVENTORY_COMPLETE","PENDING_NATIVE_CONTINUATION","MODEL_UNAVAILABLE_HOLD","MODEL_SELECTION_HELD","RAW_RECOVERY_REVIEW_ONLY","RAW_RECOVERY_HELD","AUTOMATIC_NATIVE_STORAGE_LIMIT_HOLD","AUTOMATIC_NATIVE_SOURCE_PAGE_LIMIT_HOLD","AUTOMATIC_BUDGET_HOLD","EXACT_NATIVE_LITERAL_REINSPECTED","NATIVE_REINSPECTION_SCOPE_HELD","NO_LITERAL_MATCH_NOT_ABSENCE","NATIVE_REINSPECTION_HELD","INDEPENDENT_OCR_CANDIDATES_REVIEW_ONLY","INDEPENDENT_OCR_ABSTAINED_REVIEW_ONLY","INDEPENDENT_OCR_REVIEW_HELD","IFC_DISTRIBUTION_RAW_PACKET","IFC_DISTRIBUTION_SOURCE_REGISTER_COMPLETE","IFC_MATERIAL_RAW_PACKET","IFC_MATERIAL_SOURCE_REGISTER_COMPLETE"}
CAPABILITY_STATES={"DECLARED_ZERO_SCOPE_ONLY","OBSERVED_COUNT_MATCH_SCOPE_ONLY","OBSERVED_COUNT_MISMATCH_HOLD","CAPTURED_SCOPE_ONLY","REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT","SOURCE_MANIFEST_OR_CHUNK_HOLD","SOURCE_SCOPE_HOLD","EXPLICIT_SOURCE_GAP"}
CAPABILITIES={"active_slides","annotations_measure_and_tables","authored_graph","authored_shx_annotation_literals","authored_tagged_cell_literal_binding","direct_component_type_identity","external_references","field_cache","formula_notes_charts","handwriting_and_images","header_story","layout_and_fields","layout_entity_inventory","literal_raw_text_projection","literal_source_inventory","logical_records","main_story","native_reader_boundary","native_reference_and_text","native_source_records","original_atoms","package_components","physical_pages","pixel_receipts","printed_text","raw_xer_rows","rendered_presentation","schedule_source_fields","schedule_source_rows","source_frames","unrecorded_schedule_fields","unregistered_format","visual_text","worksheet_rows","cad_drawings","cad_layers","cad_entities","cad_blocks","cad_text_annotations","cad_dimensions","ifc_projects","ifc_spatial_structure","ifc_elements","cached_observations","native_fixed","native_manual","native_assignments","native_resource_calendar","native_relations","tasks","relations","assignments","calendars","resources","durations","floats"}
SKILLS={"XER_AUTHORED_SOURCE_INVENTORY_V1","PDF_VISUAL_SOURCE_TEXT","PDF_EMBEDDED_FONT_CANDIDATES","PDF_NATIVE_PAGE_BUDGET_RECOVERY","PDF_TAGGED_NATIVE_CELL_TEXT","DGN_DIMENSION_SOURCE_MARKERS","NATIVE_LITERAL_REINSPECTION","INDEPENDENT_RASTER_REVIEW","IFC_DISTRIBUTION_AUTHORED_REGISTER_V1","IFC_MATERIAL_ASSIGNMENT_SOURCE_REGISTER_V1"}
JOURNEYS={"U01","U02","U03","U04","U05","U06","U07","SCOPE"}
SCENARIOS={"CHAIN","RECTANGLE","DOOR_WORKGROUP","DOOR_TYPE_COUNT_WORKGROUP","PAYMENT_BASIS","ISSUER_BOQ_CHAIN","PROGRAMME_LOGIC","PROGRAMME_CONTROLS","INSPECTION_DRAFT","METHOD_DRAFT","SCHEDULE_TAGS","SELECTED_IFC_DISTRIBUTION_REGISTER","SELECTED_IFC_MATERIAL_ASSIGNMENT_REGISTER","TENDER_SCHEDULE_RECONCILIATION"}
CLASSIFICATIONS={"REVIEW_ONLY","PROVISIONAL_CALCULATION","UNRESOLVED","AUTHORITY_CHANGED","CANCELLED_BY_OPERATOR","SOURCE_EVIDENCE_REVIEW","DRAFT_NOT_ISSUED","SOURCE_PARTIAL_REVIEW_ONLY","DRAFT_REVIEW_ONLY"}
METHOD_SELECTION={"EXACT_SOURCES_BOUND_REVIEW_ONLY","SOURCES_UNBOUND_OR_STALE"}


def _nonnegative_int(x):return x if type(x) is int and x>=0 else None


def _safe_current_recovery(db,project_id,source):
    """Only current observed binding, never historic records made current by basename.

    This is diagnostic metadata, not source rereading or qualification. The
    observed readiness binding contains an internal digest; none is exported.
    """
    empty={"status":"NOT_RECORDED_FOR_CURRENT_OBSERVATION","accuracy_claim":False}
    binding=getattr(source,"source_binding",None)
    if not isinstance(binding,tuple) or len(binding)!=3 or not all(isinstance(v,str) and v for v in binding) or not _table(db,"source_recovery_receipts"):return empty
    vid,digest,run=binding
    row=db.execute("""SELECT 1 FROM documents d JOIN file_versions v ON v.source_path=d.abs_path AND v.sha256=d.file_hash
      JOIN file_registry f ON f.file_id=v.file_id AND f.project_id=d.project_id
      WHERE d.project_id=? AND d.abs_path=? AND v.file_version_id=? AND v.sha256=?
      AND ?=(SELECT run_id FROM extraction_runs WHERE file_version_id=v.file_version_id ORDER BY rowid DESC LIMIT 1)""",(project_id,source.path,vid,digest,run)).fetchone()
    if not row:return {**empty,"status":"OBSERVATION_NO_LONGER_CURRENT"}
    where=(project_id,vid,run,digest)
    from src.application.services.source_recovery import receipt_envelope,MAX_RECEIPT_BYTES
    latest=db.execute("""SELECT receipt_id,project_id,file_version_id,extraction_run_id,source_sha256,
      page_no,kind,input_sha256,status,CASE WHEN typeof(payload_json)='text' AND
      length(CAST(payload_json AS BLOB))<=? THEN payload_json END AS payload_json,payload_sha256
      FROM source_recovery_receipts WHERE project_id=? AND file_version_id=? AND extraction_run_id=? AND source_sha256=? AND kind='ASSESSMENT' ORDER BY rowid DESC LIMIT 1""",(MAX_RECEIPT_BYTES,*where)).fetchone()
    if not latest:return empty
    try:payload=receipt_envelope(dict(latest));state=latest["status"]
    except ValueError:return {**empty,"status":"ASSESSMENT_INTEGRITY_OR_SIZE_HOLD"}
    body=payload.get("body") or {};contract=body.get("capability_contract") if isinstance(body,dict) else None
    capabilities=[]
    if isinstance(contract,dict):
        for cap in (contract.get("capabilities") if isinstance(contract.get("capabilities"),list) else []):
            if not isinstance(cap,dict):continue
            capabilities.append({"capability":_safe(cap.get("capability"),CAPABILITIES),"state":_safe(cap.get("state"),CAPABILITY_STATES),"expected":_nonnegative_int(cap.get("expected")),"observed":_nonnegative_int(cap.get("observed"))})
    entries=body.get("entries") if isinstance(body,dict) else None
    required={(e.get("page"),e.get("input_sha256")) for e in (entries if isinstance(entries,list) else []) if isinstance(e,dict) and type(e.get("page")) is int and isinstance(e.get("input_sha256"),str) and e.get("eligible_skills")}
    # Latest disposition per exact current input. Previous PENDING and retries
    # remain recorded as historical attempts, not additional unresolved gaps.
    rows=db.execute("""SELECT r.page_no,r.input_sha256,r.status,
       CASE WHEN length(CAST(r.payload_json AS BLOB))<=524288 AND json_valid(r.payload_json) THEN json_extract(r.payload_json,'$.body.selected_skill') END
       FROM source_recovery_receipts r WHERE rowid IN (SELECT MAX(rowid) FROM source_recovery_receipts
       WHERE project_id=? AND file_version_id=? AND extraction_run_id=? AND source_sha256=? AND kind='DISPOSITION' GROUP BY page_no,input_sha256)""",where).fetchall()
    total=db.execute("""SELECT COUNT(*) FROM source_recovery_receipts WHERE project_id=? AND file_version_id=? AND extraction_run_id=? AND source_sha256=? AND kind='DISPOSITION'""",where).fetchone()[0]
    statuses=Counter();skill_counts=Counter();done=set();pending=0;query_only=0
    for page,key,status,selected in rows:
        safe=_safe(status,DISPOSITION_STATES);statuses[safe]+=1
        if selected is not None:skill_counts[_safe(selected,SKILLS)]+=1
        elif safe.startswith("IFC_DISTRIBUTION_"):skill_counts["IFC_DISTRIBUTION_AUTHORED_REGISTER_V1"]+=1
        elif safe=="XER_SOURCE_INVENTORY_COMPLETE":skill_counts["XER_AUTHORED_SOURCE_INVENTORY_V1"]+=1
        elif safe.startswith("IFC_MATERIAL_"):skill_counts["IFC_MATERIAL_ASSIGNMENT_SOURCE_REGISTER_V1"]+=1
        if (page,key) not in required:query_only+=1
        elif safe=="PENDING_NATIVE_CONTINUATION":pending+=1
        elif safe!="other":done.add((page,key))
    current_status=_safe(getattr(source,"source_capability_status",None),ASSESSMENT_STATES)
    if current_status=="other":current_status=_safe(state,ASSESSMENT_STATES)
    return {"status":current_status,"initial_assessment_status":_safe(state,ASSESSMENT_STATES),"capability_scope":capabilities,
            "source_capability_held":_nonnegative_int(getattr(source,"source_capability_held",None)),"source_capability_unknown":_nonnegative_int(getattr(source,"source_capability_unknown",None)),
            "eligible_approved_skill_count":_nonnegative_int(getattr(source,"source_recovery_skill_count",None)),"eligible_input_count":len(required),"terminal_eligible_input_count":len(done),"pending_continuation_count":pending,
            "eligible_inputs_without_terminal_disposition":len(required-done),"current_disposition_counts":dict(statuses),"other_query_scoped_dispositions":query_only,
            "historical_attempt_count_for_current_run":max(0,total-len(rows)),"selected_skill_receipt_counts":dict(skill_counts),"accuracy_claim":False,
            "integrity_scope":"Current observed binding and assessment digest checked; disposition metadata counts only, not engineering evidence qualification."}


def _safe_work_outcomes(db,project_id):
    if not _table(db,"engineering_work_runs"):return []
    # Saved work includes older revisions; no claim of current/releasable output.
    result=[]
    for state,journey,classification,scenario,method,n,holds in db.execute("""SELECT state,
      CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.request_envelope.journey') END,
      CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.request_envelope.classification') END,
      CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.request_envelope.task_interpretation.scenario_id') END,
      CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.request_envelope.method_execution_basis.selection_state') END,
      COUNT(*),SUM(CASE WHEN json_valid(payload_json) THEN COALESCE(json_array_length(payload_json,'$.request_envelope.holds'),0) ELSE 0 END)
      FROM engineering_work_runs WHERE project_id=? GROUP BY 1,2,3,4,5""",(project_id,)):
        result.append({"state":_safe(state,WORK_STATES),"journey":_safe(journey,JOURNEYS),"classification":_safe(classification,CLASSIFICATIONS),"scenario":_safe(scenario,SCENARIOS) if scenario is not None else "NOT_RECORDED","method_basis":_safe(method,METHOD_SELECTION) if method is not None else "NOT_RECORDED","count":n,"recorded_hold_count":holds or 0})
    # Group again after sanitizing so arbitrary values never split exposed categories.
    merged={}
    for r in result:
        key=tuple(r[k] for k in ("state","journey","classification","scenario","method_basis"));v=merged.setdefault(key,{**r,"count":0,"recorded_hold_count":0});v['count']+=r['count'];v['recorded_hold_count']+=r['recorded_hold_count']
    return list(merged.values())


def _safe_chat_timing(db,project_id):
    rows=db.execute("""SELECT outcome,COUNT(*),SUM(value),MAX(value) FROM trial_diagnostic_events
     WHERE project_id=? AND category='chat' AND unit='seconds' AND typeof(value) IN ('real','integer') AND value>=0 GROUP BY outcome""",(project_id,)).fetchall()
    result={}
    for outcome,n,total,maximum in rows:
        if not n or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (total,maximum)):continue
        key=_safe(outcome,OUTCOMES);v=result.setdefault(key,{"sample_count":0,"total_seconds":0.0,"max_seconds":0.0});v["sample_count"]+=n;v["total_seconds"]+=total;v["max_seconds"]=max(v["max_seconds"],maximum)
    for v in result.values():v["mean_seconds"]=v["total_seconds"]/v["sample_count"]
    return result

def build_report(db,project_id,readiness,*,assistant_status=None,initially_ready=False):
    project_db_path(db,project_id)
    from src.application.services.project_readiness import FACT_STAGE_STATES
    sources=[]
    if readiness:
        for i,row in enumerate(readiness.sources,1):
            fraction=getattr(row,"provenance_field_fraction",None)
            if type(fraction) not in (int,float) or not 0<=fraction<=1:fraction=None
            observed=getattr(row,"structure_observed",None)
            expected=getattr(row,"structure_expected",None)
            if type(observed) is not int or type(expected) is not int or not 0<=observed<=expected:
                observed=expected=None
            sources.append({"file":i,"format":_safe(Path(row.path).suffix.lower(),EXTENSIONS),
                            "state":_safe(row.state,STATES),
                            "observed_pages":row.observed_pages if type(row.observed_pages) is int else None,
                            "total_pages":row.total_pages if type(row.total_pages) is int else None,
                            "provenance_field_fraction":fraction,
                            "structure_unit":getattr(row,"structure_unit",None) if getattr(row,"structure_unit",None) in {"PDF_PAGES","DXF_LAYOUT_ENTITIES_VISITED"} else None,
                            "structure_observed":observed,
                            "structure_expected":expected,
                            **(_current_extraction(db,project_id,row.path) if row.state not in {"queued","extracting","unsupported"} else {}),"source_recovery":_safe_current_recovery(db,project_id,row),
                            "fact_stage":{"builder":_safe(getattr(row,"fact_builder",None),{"document","source_assertion","bim","schedule","register"}) if getattr(row,"fact_builder",None) else None,
                              "status":_safe(getattr(row,"fact_stage_status",None),FACT_STAGE_STATES) if getattr(row,"fact_stage_status",None) else "NOT_RECORDED",
                              "reported_scoped_output_count":_nonnegative_int(getattr(row,"fact_reported_output_count",None)),"accuracy_claim":False}})
    jobs={}
    if _table(db,"job_queue"):
        for kind,status,n in db.execute("SELECT type_name,status,COUNT(*) FROM job_queue WHERE project_id=? GROUP BY type_name,status",(project_id,)):
            key=_safe(kind,JOB_TYPES)+":"+_safe(status,JOB_STATES)
            jobs[key]=jobs.get(key,0)+n
    work={}
    if _table(db,"engineering_work_runs"):
        for state,n in db.execute("SELECT state,COUNT(*) FROM engineering_work_runs WHERE project_id=? GROUP BY state",(project_id,)):
            key=_safe(state,WORK_STATES)
            work[key]=work.get(key,0)+n
    rows=db.execute("""SELECT session_id,request_id,category,outcome,value,unit,created_at
        FROM trial_diagnostic_events WHERE project_id=? ORDER BY created_at DESC LIMIT 5000""",(project_id,)).fetchall()
    total=db.execute("SELECT COUNT(*) FROM trial_diagnostic_events WHERE project_id=?",(project_id,)).fetchone()[0]
    sessions={};requests={};events=[]
    for session,req,category,outcome,value,unit,ts in reversed(rows):
        sessions.setdefault(session,len(sessions)+1)
        if req is not None:requests.setdefault(req,len(requests)+1)
        events.append({"session":sessions[session],"request":requests.get(req),"category":_safe(category,CATEGORIES),
                       "outcome":_safe(outcome,OUTCOMES),"value":value if type(value) in (float,int) and math.isfinite(value) else None,
                       "unit":_safe(unit,UNITS) if unit else None,"time":int(ts)})
    resource_peaks={category:maximum for category,maximum in db.execute(
        "SELECT category,MAX(value) FROM trial_diagnostic_events WHERE project_id=? AND outcome='sample' GROUP BY category",
        (project_id,)) if category in CATEGORIES and (category.startswith("app_tree_") or category=="system_memory_percent") and maximum is not None}
    # The report includes only a point-in-time integrity check. No DB bytes.
    integrity=db.execute("PRAGMA quick_check").fetchone()
    from src.application.services.project_readiness import workspace_chat_mode
    return {"format_version":3,"local_assistant_status":_safe(assistant_status,ASSISTANT_STATES) if assistant_status is not None else "NOT_CHECKED",
            "project_chat_mode":workspace_chat_mode(readiness,initially_ready),"generated_at":int(time.time()),"environment":{"os":platform.system(),"release":platform.release(),"python":platform.python_version(),"packaged":bool(getattr(sys,"frozen",False))},
            "intake":{"enumerated":bool(readiness and readiness.enumerated),"ready":bool(readiness and readiness.chat_ready),
                      "counts":dict(Counter(r["state"] for r in sources)),"files":sources,
                      "fact_stage_counts":dict(Counter(r["fact_stage"]["status"] for r in sources)),"coverage_accuracy":"unknown unless independently benchmarked"},
            "jobs":jobs,"engineering_work":work,"saved_work_outcomes_historical":_safe_work_outcomes(db,project_id),"measured_chat_latency_seconds":_safe_chat_timing(db,project_id),"database_quick_check":"ok" if integrity and integrity[0]=="ok" else "failed",
            "diagnostic_events":events,"sampled_resource_maxima":resource_peaks,"event_count":total,"omitted_older_events":max(0,total-len(rows)),
            "limitations":["No raw logs, source contents, paths, query or answer contents.",
                            "No automated extraction-accuracy claim. No independent crash or freeze monitor in this increment.",
                            "Resource values are sampled, not continuous peak guarantees."]}


def export_report(db,project_id,readiness,destination,*,assistant_status=None,initially_ready=False):
    report=build_report(db,project_id,readiness,assistant_status=assistant_status,initially_ready=initially_ready)
    path=Path(destination)
    # Never overwrite a pre-existing file, including an engineer's project file.
    with path.open("xb") as stream:
        with zipfile.ZipFile(stream,"w",compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("diagnostics.json",json.dumps(report,indent=2,ensure_ascii=False,allow_nan=False))
            summary=("SerapeumAI offline trial diagnostics\n"
                     f"Files: {len(report['intake']['files'])}\n"
                     f"Intake states: {report['intake']['counts']}\n"
                     f"Project chat: {report['project_chat_mode']} | Local assistant: {report['local_assistant_status']}\n"
                     f"Jobs: {report['jobs']}\n"
                     f"Engineering work: {report['engineering_work']}\n"
                     f"Database quick check: {report['database_quick_check']}\n"
                     f"Recorded diagnostic events: {report['event_count']}\n"
                     f"Source recovery status: {dict(Counter(f['source_recovery']['status'] for f in report['intake']['files']))}\n"
                     f"Measured chat latency by terminal outcome: {report['measured_chat_latency_seconds']}\n"
                     "Detailed anonymous current source capability and saved-work scope counts in diagnostics.json. Historical work is not a current deliverable.\n"
                     "Extraction accuracy is not inferred from job completion.\n"
                     "No project content or raw logs included. Review before sharing.\n")
            archive.writestr("summary.txt",summary)
    return report
