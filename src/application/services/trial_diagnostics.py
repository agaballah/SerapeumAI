"""One-click offline diagnostics export from the actual mounted project.

Build from enumerated safe fields, never by copying/redacting arbitrary logs.
No attachments, names, paths, prompts, answers, tokens, databases or dumps.
"""
from __future__ import annotations
from collections import Counter
from pathlib import Path
import json
import math
import platform
import sys
import time
import zipfile

from src.infra.telemetry.trial_events import CATEGORIES,OUTCOMES,UNITS,project_db_path

STATES={"queued","extracting","extracted","partial","review_required","needs_visual","unsupported","failed","building_facts","fact_review_required"}
EXTENSIONS={".pdf",".dwg",".dxf",".dgn",".ifc",".rvt",".rfa",".xer",".mpp",".xml",".csv",".tsv",".doc",".docx",".xls",".xlsx",".xlsm",".ppt",".pptx",".jpg",".jpeg",".png",".bmp",".tif",".tiff",".webp",".txt",".md",".log",".json",".yaml",".yml"}
JOB_TYPES={"INGEST_FILE","EXTRACT","BUILD_FACTS","ANALYZE_DOC","FILE_LINKER","VISION_INDEX"}
JOB_STATES={"PENDING","RUNNING","DEFERRED","COMPLETED","FAILED","CANCELLED"}
WORK_STATES={"IN_PROGRESS","HOLD","PROPOSED"}
READERS={"pdf","word","pptx","text","json","xml","yaml","csv","image","excel","dxf","p6","ifc","native_dwg","native_rvt","mpp","dgn","unsupported-format"}
# The run table stores extractor.id, not the ingestion route. Keep only
# explicitly recognized IDs; normalize to the established report vocabulary.
READER_IDS={f"{name}-extractor-v1":name for name in ("word","pptx","text","json","xml","yaml","csv","image","excel","dxf","ifc","dgn","field")}
READER_IDS.update({"universal-pdf-extractor-v1":"pdf","p6-extractor-standard":"p6",
                   "native-dwg-review":"native_dwg","native-rvt-review":"native_rvt",
                   "mpp-mpxj-review":"mpp","mspdi-source-review":"xml","excel-register-extractor-v1":"excel"})
READERS.add("field")
RUN_STATES={"RUNNING","SUCCESS","PARTIAL","FAILED","CANCELLED"}
BOUNDARIES={"WINDOWS_APPCONTAINER","DEVELOPMENT_PROCESS_ONLY","DEVELOPMENT_PRIVATE_PROFILE_ONLY","SHARED_DOCUMENT_WORKER","MINIMAL_ENVIRONMENT_ONLY"}
NATIVE_STATES={"ARCHIVE_ONLY","NATIVE_REVIEW_ONLY","ARCHIVE_OR_SUMMARY_ONLY","DERIVATIVE_REVIEW_ONLY"}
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

def build_report(db,project_id,readiness,*,assistant_status=None,initially_ready=False):
    project_db_path(db,project_id)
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
                            **(_current_extraction(db,project_id,row.path) if row.state not in {"queued","extracting","unsupported"} else {})})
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
    return {"format_version":2,"local_assistant_status":_safe(assistant_status,ASSISTANT_STATES) if assistant_status is not None else "NOT_CHECKED",
            "project_chat_mode":workspace_chat_mode(readiness,initially_ready),"generated_at":int(time.time()),"environment":{"os":platform.system(),"release":platform.release(),"python":platform.python_version(),"packaged":bool(getattr(sys,"frozen",False))},
            "intake":{"enumerated":bool(readiness and readiness.enumerated),"ready":bool(readiness and readiness.chat_ready),
                      "counts":dict(Counter(r["state"] for r in sources)),"files":sources,
                      "coverage_accuracy":"unknown unless independently benchmarked"},
            "jobs":jobs,"engineering_work":work,"database_quick_check":"ok" if integrity and integrity[0]=="ok" else "failed",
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
                     "Extraction accuracy is not inferred from job completion.\n"
                     "No project content or raw logs included. Review before sharing.\n")
            archive.writestr("summary.txt",summary)
    return report
