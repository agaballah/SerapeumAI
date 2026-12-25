"""Parent-owned disposable source reader, bounded non-pickle IPC."""
from __future__ import annotations
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid

from src.engine.extractors.base import ExtractionResult
from src.infra.persistence.original_archive import sha256_file
from src.infra.services.reader_process_environment import reader_environment
from src.workers.document_reader_worker import (
    ROUTES,MAX_REQUEST,MAX_META,MAX_LINE,MAX_RECORDS,MAX_RECORD_BYTES,MAX_SPOOL_RECORD_BYTES,CONTEXT_KEYS,SCHEMA,
    strict_json,encode,require_plain_file,require_plain_directory,allowed_record,
)

TIMEOUT_SECONDS=180


def should_use_worker(route,path):
    return route in ROUTES and Path(path).suffix.lower() in ROUTES[route]


def _launch_source(work,timeout):
    worker=Path(__file__).resolve().parents[2]/"workers"/"document_reader_worker.py"
    # External Python installs explicitly added to the trusted interpreter
    # path are needed in developer/test environments. Exclude project cwd.
    # Packaged production uses the app-owned executable and no extra roots.
    extra=[]
    for item in sys.path:
        if not item:continue
        p=Path(item).resolve()
        if p.is_dir() and ("site-packages" in p.parts or
                          (p.name=="deps" and p.parent.parent==Path(tempfile.gettempdir()).resolve())):
            extra.append(str(p))
    cmd=[sys.executable,"-I","-B",str(worker),str(work),*extra]
    env=reader_environment(sys.executable,work)
    env.update({"OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1","MKL_NUM_THREADS":"1","MPLCONFIGDIR":str(work)})
    # Developer-approved, explicit OCR qualification lanes only; never
    # copy arbitrary environment variables into the worker.
    route=strict_json((work/"request.json").read_bytes()).get("route")
    for key in ("TESSDATA_PREFIX","SERAPEUM_RAPID_OCR_SOURCE_ASSETS","SERAPEUM_RAPID_OCR_SOURCE_DEPS",
                "SERAPEUM_RAPID_OCR_SOURCE_ARABIC_ASSET","SERAPEUM_RAPID_OCR_SOURCE_FONTS",
                "SERAPEUM_RAPID_OCR_SOURCE_DIMENSION_ROWS","SERAPEUM_RAPID_OCR_SOURCE_STACKED_FRACTIONS",
                "SERAPEUM_NUMERIC_GLYPH_SOURCE_FONTS"):
        if route=="image" and os.environ.get(key) and len(os.environ[key])<=8192:env[key]=os.environ[key]
    opts={"cwd":str(work),"env":env,"stdin":subprocess.DEVNULL,"stdout":subprocess.DEVNULL,
          "stderr":subprocess.DEVNULL,"close_fds":True}
    if os.name=="nt":opts["creationflags"]=getattr(subprocess,"CREATE_NO_WINDOW",0)
    else:opts["start_new_session"]=True
    p=subprocess.Popen(cmd,**opts)
    try:
        if p.wait(timeout=timeout)!=0:raise ValueError("Document reader process failed; original retained")
    except subprocess.TimeoutExpired:
        if os.name!="nt":
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:pass
        else:p.kill()
        p.wait()
        raise ValueError("Document reader timed out; original retained")
    finally:
        if p.poll() is None:p.kill();p.wait()
        if os.name!="nt":
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:pass


def _load_receipt(work,req,record_spool=None):
    manifest_path=work/"manifest.json";records_path=work/"records.ndjson"
    require_plain_file(manifest_path,MAX_META)
    m=strict_json(manifest_path.read_bytes())
    ctx=req["context"]
    limit=MAX_SPOOL_RECORD_BYTES if req["route"]=="dgn" else MAX_RECORD_BYTES
    if (not isinstance(m,dict) or set(m)!={"schema","nonce","route","source_sha256","success","metadata","diagnostics","record_count","record_bytes","record_sha256"}
            or m["schema"]!=SCHEMA or m["nonce"]!=req["nonce"] or m["route"]!=req["route"] or m["source_sha256"]!=ctx["source_sha256"]
            or type(m["success"]) is not bool or not isinstance(m["metadata"],dict)
            or not isinstance(m["diagnostics"],list) or not all(isinstance(x,str) for x in m["diagnostics"])
            or type(m["record_count"]) is not int or not 0<=m["record_count"]<=MAX_RECORDS
            or type(m["record_bytes"]) is not int or not 0<=m["record_bytes"]<=limit
            or not re.fullmatch(r"[0-9a-f]{64}",str(m["record_sha256"]))):
        raise ValueError("Document reader receipt invalid")
    if require_plain_file(records_path,limit)!=m["record_bytes"]:raise ValueError("Document reader record size mismatch")
    records=record_spool if record_spool is not None else [];sha=hashlib.sha256()
    with records_path.open("rb") as stream:
        while line:=stream.readline(MAX_LINE+1):
            if len(line)>MAX_LINE or not line.endswith(b"\n") or len(records)>=MAX_RECORDS:
                raise ValueError("Document reader record limit exceeded")
            obj=strict_json(line)
            if not allowed_record(req["route"],obj,ctx):raise ValueError("Document reader returned unapproved record")
            if req["route"]=="image" and (obj["data"]["metadata"].get("ocr_languages")!=req["ocr_languages"] or obj["data"]["page_no"]!=len(records)+1):
                raise ValueError("Image reader language or frame sequence receipt mismatch")
            records.append(obj);sha.update(line)
    if len(records)!=m["record_count"] or sha.hexdigest()!=m["record_sha256"] or (not m["success"] and records):
        raise ValueError("Document reader record identity mismatch")
    if req["route"]=="image" and m["success"] and (m["metadata"].get("ocr_languages")!=req["ocr_languages"] or m["metadata"].get("page_count")!=m["record_count"]):
        raise ValueError("Image reader metadata language or frame-count receipt mismatch")
    return ExtractionResult(records=records,metadata=m["metadata"],diagnostics=m["diagnostics"],success=m["success"])


def execute_reader(route,source,context,*,include_appenders=True,timeout=TIMEOUT_SECONDS,record_spool=None):
    """Copy source into private workdir, run fixed audited worker, validate receipt.
    No unrestricted fallback; only caller persists validated records.
    """
    if not should_use_worker(route,source):raise ValueError("Reader route is not in the worker allowlist")
    sha=context["source_sha256"]
    input_sha=sha256_file(source)
    if input_sha!=sha:raise ValueError("Original reader source identity differs")
    if Path(source).stat().st_size>512*1024*1024:raise ValueError("Document reader input file too large")
    with tempfile.TemporaryDirectory(prefix="document-read-") as root:
        work=Path(root)/"work";work.mkdir()
        (work/"input").mkdir()
        name=Path(source).name
        work_identity=require_plain_directory(work)
        input_identity=require_plain_directory(work/"input")
        target=work/"input"/name
        shutil.copyfile(source,target)
        if sha256_file(target)!=sha:raise ValueError("Disposable reader copy identity differs")
        ocr_languages=None
        if route=="image":
            from src.engine.extractors.local_ocr import requested_languages,validate_languages
            ocr_languages=validate_languages(requested_languages())
        req={"schema":SCHEMA,"nonce":uuid.uuid4().hex,"route":route,"source_name":name,
             "context":{k:context[k] for k in CONTEXT_KEYS},"include_appenders":include_appenders,"ocr_languages":ocr_languages}
        raw=encode(req)
        if len(raw)>MAX_REQUEST:raise ValueError("Document reader request too big")
        (work/"request.json").write_bytes(raw)
        if getattr(sys,"frozen",False):
            from src.infra.services.windows_dwg_isolation import run_document
            run_document(Path(sys.executable),Path(sys._MEIPASS),work,timeout_seconds=timeout,ocr=route=="image")
            boundary="WINDOWS_APPCONTAINER"
        else:
            _launch_source(work,timeout)
            boundary="DEVELOPMENT_PROCESS_ONLY"
        if require_plain_directory(work)!=work_identity or require_plain_directory(work/"input")!=input_identity:
            raise ValueError("Document reader workspace identity changed")
        require_plain_file(target,512*1024*1024)
        if sha256_file(target)!=sha or sha256_file(source)!=sha:raise ValueError("Document reader source changed")
        result=_load_receipt(work,req,record_spool=record_spool)
        result.metadata["document_reader_process_boundary"]=boundary
        return result
