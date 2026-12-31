"""Parent-owned disposable source reader, bounded non-pickle IPC."""
from __future__ import annotations
import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid
import threading
from collections import OrderedDict

from src.engine.extractors.base import ExtractionResult
from src.infra.persistence.original_archive import sha256_file
from src.infra.services.reader_process_environment import reader_environment
from src.workers.document_reader_worker import (
    ROUTES,MAX_REQUEST,MAX_META,MAX_LINE,MAX_RECORDS,MAX_RECORD_BYTES,MAX_SPOOL_RECORD_BYTES,CONTEXT_KEYS,SCHEMA,
    strict_json,encode,require_plain_file,require_plain_directory,allowed_record,
)

TIMEOUT_SECONDS=180
PDF_TIMEOUT_SECONDS=900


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
        if ((route in ("image","pdf") or (route in ("pdf_operation","raster_operation") and key=="TESSDATA_PREFIX")
                or (route=="pdf_operation" and key in ("SERAPEUM_RAPID_OCR_SOURCE_ASSETS","SERAPEUM_RAPID_OCR_SOURCE_DEPS")))
                and os.environ.get(key) and len(os.environ[key])<=8192):env[key]=os.environ[key]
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
    limit=MAX_SPOOL_RECORD_BYTES if req["route"] in ("dgn","pdf") else MAX_RECORD_BYTES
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
    if req["route"]=="excel" and m["success"] and "workbook_native_definitions" in m["metadata"]:
        from src.engine.extractors.workbook_native_definitions import validate,RECORD_TYPE
        r=m["metadata"]["workbook_native_definitions"];rows=[a["data"]["raw"] for a in records if a["type"]=="native_reader_record" and a["data"].get("record_type")==RECORD_TYPE]
        if r.get("status")=="SOURCE_DEFINITIONS_HELD":
            if rows:raise ValueError("Held native workbook definition scope returned unexpected source records")
        else:validate(r,rows,ctx["source_sha256"])
    if req["route"]=="gltf" and m["success"]:
        from src.engine.extractors.gltf_source import SCHEMA as GLTF_SCHEMA,_canonical
        metadata=m["metadata"];r=metadata.get("gltf_source") or {};rows=[x["data"] for x in records]
        if (r.get("schema")!=GLTF_SCHEMA or r.get("source_sha256")!=ctx["source_sha256"] or r.get("source_record_count")!=len(rows)
                or r.get("external_resources_opened") is not False or r.get("can_govern_truth") is not False or metadata.get("partial") is not True
                or any(x["ordinal"]!=i for i,x in enumerate(rows)) or len({x["native_or_derivative_id"] for x in rows})!=len(rows)
                or hashlib.sha256(b"".join(hashlib.sha256(_canonical(x["raw"])).digest() for x in rows)).hexdigest()!=r.get("record_set_sha256")):
            raise ValueError("glTF original source record coverage or identity mismatch")
    if req["route"]=="ppt_legacy" and m["success"]:
        receipt=m["metadata"].get("legacy_ppt_source") or {}
        atoms=[r["data"] for r in records if r["type"]=="native_reader_record"]
        pages=[r["data"] for r in records if r["type"]=="pdf_page"]
        if (receipt.get("source_sha256")!=ctx["source_sha256"] or receipt.get("atom_count")!=len(atoms)
                or receipt.get("active_slide_count")!=len(pages) or not isinstance(receipt.get("slides"),list)
                or len(receipt["slides"])!=len(pages)
                or any(a["ordinal"]!=i or a["raw"].get("stream_sha256")!=receipt.get("stream_sha256") for i,a in enumerate(atoms))):
            raise ValueError("PPT original text receipt coverage mismatch")
        if len({a["raw"]["offset"] for a in atoms})!=len(atoms):raise ValueError("PPT duplicate physical text atom")
        stream_bytes=receipt.get("stream_bytes")
        current=receipt.get("current_persist_offsets")
        if type(stream_bytes) is not int or not 0<stream_bytes<=32*1024*1024 or not isinstance(current,dict):
            raise ValueError("PPT current persist inventory invalid")
        persisted=set(current.values());roles={}
        for family,role in (("slides","CURRENT_SLIDE"),("masters","CURRENT_MASTER"),("notes","CURRENT_NOTES")):
            for j,entry in enumerate(receipt.get(family,[]),1):
                if (not isinstance(entry,dict) or entry.get("ordinal")!=j or
                        current.get(str(entry.get("persist_id")))!=entry.get("root_offset") or entry.get("root_offset") in roles):
                    raise ValueError("PPT active persist reference differs")
                roles[entry["root_offset"]]=(role,entry)
        docroot=receipt.get("document_offset")
        if current.get("1")!=docroot:raise ValueError("PPT current document root differs")
        for a in atoms:
            raw=a["raw"];root=raw.get("root_offset");off=raw["offset"];size=raw["byte_count"]
            head=raw.get("text_header_offset");role=raw.get("role");ordinal=raw.get("slide_ordinal");pid=raw.get("persist_id")
            if (type(root) is not int or not 0<=root<off or raw.get("payload_offset")!=off+8 or
                type(size) is not int or not 0<=size<=stream_bytes-off-8 or
                (head is not None and (type(head) is not int or not root<=head<off))):
                raise ValueError("PPT text atom source range invalid")
            if root==docroot:
                if role=="CURRENT_DOCUMENT_SLIDE_LIST":
                    if type(ordinal) is not int or not 1<=ordinal<=len(receipt["slides"]) or receipt["slides"][ordinal-1]["persist_id"]!=pid:
                        raise ValueError("PPT document outline slide identity differs")
                elif role!="CURRENT_DOCUMENT_OTHER" or ordinal is not None or pid is not None:raise ValueError("PPT document source role differs")
            elif root in roles:
                expected_role,entry=roles[root]
                if role!=expected_role or pid!=entry["persist_id"] or ordinal!=(entry["ordinal"] if role=="CURRENT_SLIDE" else None):
                    raise ValueError("PPT slide/master/notes identity differs")
            elif role!=("OTHER_CURRENT_PERSIST" if root in persisted else "HISTORICAL_OR_UNREFERENCED") or ordinal is not None or pid is not None:
                raise ValueError("PPT historical/current text separation differs")
        for i,page in enumerate(pages,1):
            selected=[a["raw"] for a in atoms if a["raw"].get("slide_ordinal")==i and a["raw"].get("literal") is not None and a["raw"].get("text_header_offset") is not None]
            expected="\n".join(a["literal"].replace("\r","\n") for a in selected)
            if page["page_no"]!=i or page["metadata"].get("native_slide")!=receipt["slides"][i-1] or page["metadata"].get("atom_offsets")!=[a["offset"] for a in selected] or page["text_content"]!=expected:
                raise ValueError("PPT logical slide text differs from raw atom receipts")
    if req["route"]=="mpp_derivative" and m["success"]:
        if (m["metadata"].get("derivative_source_sha256")!=ctx["source_sha256"] or m["metadata"].get("source_kind")!="MPP_DERIVATIVE"
            or any(r["data"]["ordinal"]!=i for i,r in enumerate(records))):
            raise ValueError("MPP derivative source/ordinal mismatch")
    return ExtractionResult(records=records,metadata=m["metadata"],diagnostics=m["diagnostics"],success=m["success"])


def _validate_pdf_and_publish_derivatives(work,req,result,db_root):
    """Only source-bound, validated receipts may leave the private worker CAS.
    No arbitrary child-supplied paths, new original documents or facts.
    """
    from src.infra.persistence.original_archive import relative_path,capture_original
    meta=result.metadata;ctx=req["context"];source_sha=ctx["source_sha256"]
    n=meta.get("pdf_page_count")
    if type(n) is not int or not 0<=n<=4096 or meta.get("page_count")!=n or meta.get("ocr_languages")!=req["ocr_languages"] or meta.get("pdf_page_backend")!=req["pdf_backend"]:
        raise ValueError("PDF worker page/backend/language receipt mismatch")
    receipts=meta.get("pdf_embedded_3d_receipts")
    if not isinstance(receipts,list):raise ValueError("Invalid PDF embedded 3D receipts")
    by_location={};artifacts={};raw_total=decoded_total=0;archived_count=0
    def check_artifact(r,prefix,limit):
        sha=r.get(prefix+"_sha256");rel=r.get(prefix+"_archive_relpath");size=r.get(prefix+"_bytes")
        if rel is None:return None
        if not isinstance(sha,str) or rel!=relative_path(sha) or type(size) is not int or not 0<size<=limit:
            raise ValueError("PDF derivative receipt path/size mismatch")
        path=work/"derivatives";require_plain_directory(path)
        parts=rel.split("/")
        for part in parts[:-1]:
            path=path/part;require_plain_directory(path)
        path=path/parts[-1]
        if require_plain_file(path,limit)!=size or sha256_file(path)!=sha:
            raise ValueError("PDF derivative source identity mismatch")
        if prefix=="stream":
            with path.open("rb") as f:
                if f.read(3)!=r["stream_subtype"][1:].encode("ascii"):raise ValueError("PDF derivative stream signature mismatch")
        artifacts[sha]=(path,rel,size)
        return sha
    for r in receipts:
        if not isinstance(r,dict):raise ValueError("Invalid PDF 3D evidence receipt")
        page,index=r.get("page"),r.get("annotation_index")
        if type(page) is not int or not 1<=page<=n or type(index) is not int or index<0 or (page,index) in by_location:
            raise ValueError("PDF derivative location invalid")
        by_location[(page,index)]=r
        if r.get("source_sha256") not in (None,source_sha):raise ValueError("Foreign PDF derivative source")
        if r.get("stream_archive_relpath") is not None:
            if r.get("source_sha256")!=source_sha or r.get("stream_subtype") not in ("/PRC","/U3D"):
                raise ValueError("PDF derivative source/subtype invalid")
            check_artifact(r,"stream",32*1024**2);raw_total+=r["stream_bytes"];archived_count+=1
        if r.get("decoded_archive_relpath") is not None:
            if r.get("stream_archive_relpath") is None or r.get("stream_subtype")!="/PRC":raise ValueError("Unbound decoded PDF derivative")
            check_artifact(r,"decoded",192*1024**2);decoded_total+=r["decoded_bytes"]
        if r.get("status")=="DECODED_REVIEW_ONLY" and not r.get("decoded_archive_relpath"):raise ValueError("Missing decoded PDF derivative")
    if archived_count>4 or raw_total>128*1024**2 or decoded_total>192*1024**2:raise ValueError("PDF derivative aggregate budget exceeded")
    # Ordered native occurrences, exact page/block/source binding. Counts are
    # checked separately from the original parser's engineering interpretation.
    pages=0;ordinal=0;classification=blocks_seen=0;three_d={};groups={};page_manifests={}
    chunk_meta={"pdf_raw_vector_chunk":"pdfium_raw_vector_manifest","pdf_raw_text_chunk":"pdfium_raw_text_manifest",
                "pdf_authored_text_operand_chunk":"pdf_authored_text_operand_manifest"}
    for rec in result.records:
        typ=rec["type"];data=rec["data"]
        if typ=="pdf_page":
            pages+=1
            if data["page_no"]!=pages or pages>n:raise ValueError("PDF page sequence mismatch")
            pm=strict_json(data["metadata"]) if isinstance(data["metadata"],str) else data["metadata"]
            if pm.get("pdf_page_backend")!=req["pdf_backend"] or (pm.get("composition") in ("scanned","combined") and pm.get("ocr_languages")!=req["ocr_languages"]):
                raise ValueError("PDF page backend/language receipt mismatch")
            for kind,key in chunk_meta.items():
                if key in pm:
                    m=pm[key]
                    if not isinstance(m,dict) or m.get("source_sha256")!=source_sha or m.get("page_no")!=pages or m.get("run_id")!=ctx["run_id"]:
                        raise ValueError("PDF source chunk manifest identity mismatch")
                    if kind=="pdf_raw_text_chunk" and m.get("status")=="NATIVE_TEXT_CAPTURED":
                        from src.engine.extractors.pdfium_text_evidence import mode_evidence
                        mode_evidence(m)
                    page_manifests[(kind,pages)]=m
        elif typ=="native_reader_record":
            if data["ordinal"]!=ordinal:raise ValueError("PDF native record sequence mismatch")
            ordinal+=1;kind=data["record_type"];raw=data["raw"]
            if kind in chunk_meta:
                key=(kind,raw["page_no"]);hashes=groups.setdefault(key,[])
                if raw["page_no"]>n or raw["chunk"]!=len(hashes):raise ValueError("PDF source chunk ordering mismatch")
                hashes.append(data["derivative_sha256"])
            else:
                raw=strict_json(raw);key=(raw.get("page"),raw.get("annotation_index"));r=by_location.get(key)
                if not r or r.get("status")!="DECODED_REVIEW_ONLY" or data["derivative_sha256"]!=r.get("decoded_sha256") or raw.get("stream_sha256")!=r.get("stream_sha256"):
                    raise ValueError("PDF 3D record refers to unvalidated derivative")
                counts=three_d.setdefault(key,{"pdf_3d_model_node":0,"pdf_3d_tessellation":0})
                num=counts[kind];label="node" if kind=="pdf_3d_model_node" else "tessellation"
                if data.get("native_or_derivative_id")!=f"pdf3d:{key[0]}:{key[1]}:{label}:{num}":raise ValueError("PDF 3D record identity mismatch")
                counts[kind]+=1
        elif typ=="doc_classification":classification+=1
        elif typ=="doc_blocks":
            blocks_seen+=1
            if len(data["blocks"])!=meta.get("block_count") or any(b["page_index"]>=n for b in data["blocks"]):raise ValueError("PDF block page/count mismatch")
    if pages!=n or classification!=1 or blocks_seen!=1:raise ValueError("PDF worker evidence coverage mismatch")
    from src.engine.extractors.pdfium_vector_evidence import digest
    for key,m in page_manifests.items():
        hashes=groups.pop(key,[])
        if m.get("chunks",0)!=len(hashes) or (hashes and m.get("chunk_set_sha256")!=digest(hashes)):
            raise ValueError("PDF chunk receipt mismatch")
    if groups:raise ValueError("PDF chunk records without page manifest")
    for key,r in by_location.items():
        if r.get("status")=="DECODED_REVIEW_ONLY":
            if three_d.get(key)!={"pdf_3d_model_node":r.get("node_count"),"pdf_3d_tessellation":r.get("tessellation_count")}:
                raise ValueError("PDF decoded record coverage mismatch")
    if artifacts and db_root is None:raise ValueError("PDF parent archive unavailable")
    for sha,(path,relative,size) in artifacts.items():
        actual,rel,actual_size,_=capture_original(path,db_root,expected_sha=sha)
        if (actual,rel,actual_size)!=(sha,relative,size):raise ValueError("PDF parent archive receipt mismatch")


def execute_reader(route,source,context,*,include_appenders=True,timeout=None,record_spool=None,operation=None,source_suffix=None,cancel=None):
    # Every protected original-source worker (including on-demand review
    # from chat) must not compete with resident managed model weights.
    from src.infra.services.managed_runtime import deterministic_phase
    with deterministic_phase(cancel=cancel):
        if cancel is not None and cancel.is_set():
            from src.infra.adapters.cancellation import CancellationError
            raise CancellationError("Source review cancelled before reader launch.")
        return _execute_reader(route,source,context,include_appenders=include_appenders,timeout=timeout,
                               record_spool=record_spool,operation=operation,source_suffix=source_suffix)

def _pdf_progress(work,req,identity):
    """Validate bounded disposable worker telemetry, separate from record receipts."""
    try:
        if require_plain_directory(work)!=identity:return None
        path=work/"pdf-progress.json"
        require_plain_file(path,1024)
        with path.open("rb") as stream:raw=stream.read(1025)
        if len(raw)>1024:return None
        v=strict_json(raw)
        if not isinstance(v,dict) or set(v)!={"schema","nonce","source_sha256","page","visited","total","phase"}:return None
        if v["schema"]!="pdf-visit-progress/v1" or v["nonce"]!=req["nonce"] or v["source_sha256"]!=req["context"]["source_sha256"]:return None
        page,visited,total=v["page"],v["visited"],v["total"]
        if any(type(n) is not int for n in (page,visited,total)) or not 1<=page<=total<=4096:return None
        if (v["phase"],visited) not in (("PAGE_STARTED",page-1),("PAGE_VISITED",page)):return None
        return {"page":page,"visited":visited,"total":total,"phase":v["phase"],"committed":False}
    except (OSError,ValueError,TypeError,KeyError):
        return None


def _observe_pdf_progress(work,req,identity,callback,stop,recovery=None):
    last=None
    while True:
        if recovery is not None:recovery.harvest()
        event=_pdf_progress(work,req,identity)
        if event and (last is None or event["total"]==last["total"] and (event["visited"],event["page"])>(last["visited"],last["page"])):
            last=event
            try:callback("PDF_PAGE_VISIT",f"Page {event['page']} of {event['total']}; {event['visited']} visited, not yet committed",pdf_visit=event)
            except Exception:pass
        if stop.wait(.5):
            if recovery is not None:recovery.harvest()
            event=_pdf_progress(work,req,identity)
            if event and (last is None or event["total"]==last["total"] and (event["visited"],event["page"])>(last["visited"],last["page"])):
                try:callback("PDF_PAGE_VISIT",f"Page {event['page']} of {event['total']}; {event['visited']} visited, not yet committed",pdf_visit=event)
                except Exception:pass
            return


def _execute_reader(route,source,context,*,include_appenders=True,timeout=None,record_spool=None,operation=None,source_suffix=None):
    """Copy source into private workdir, run fixed audited worker, validate receipt.
    No unrestricted fallback; only caller persists validated records.
    """
    from src.workers.document_review_operations import validate_operation
    validate_operation(route,operation)
    is_operation=route in ("pdf_operation","raster_operation","workbook_operation","cad_operation","doc_operation","ifc_material_operation","office_picture_operation")
    if is_operation:
        if source_suffix not in ROUTES[route]:raise ValueError("Unsupported operation source format")
    elif not should_use_worker(route,source) or source_suffix is not None:raise ValueError("Reader route is not in the worker allowlist")
    if timeout is None:timeout=PDF_TIMEOUT_SECONDS if route=="pdf" else TIMEOUT_SECONDS
    sha=context["source_sha256"]
    input_sha=sha256_file(source)
    if input_sha!=sha:raise ValueError("Original reader source identity differs")
    if Path(source).stat().st_size>512*1024*1024:raise ValueError("Document reader input file too large")
    with tempfile.TemporaryDirectory(prefix="document-read-") as root:
        work=Path(root)/"work";work.mkdir()
        (work/"input").mkdir()
        name="source"+source_suffix if is_operation else Path(source).name
        work_identity=require_plain_directory(work)
        input_identity=require_plain_directory(work/"input")
        target=work/"input"/name
        shutil.copyfile(source,target)
        if sha256_file(target)!=sha:raise ValueError("Disposable reader copy identity differs")
        ocr_languages=pdf_backend=None
        if route in ("image","pdf"):
            from src.engine.extractors.local_ocr import requested_languages,validate_languages
            ocr_languages=validate_languages(requested_languages())
        if route=="pdf":
            from src.infra.config.pdf_backend import application_pdf_backend
            pdf_backend=application_pdf_backend()
            if pdf_backend not in ("pdfium","pymupdf"):raise ValueError("Invalid PDF backend")
        req={"schema":SCHEMA,"nonce":uuid.uuid4().hex,"route":route,"source_name":name,
             "context":{k:context[k] for k in CONTEXT_KEYS},"include_appenders":include_appenders,"ocr_languages":ocr_languages,"pdf_backend":pdf_backend,"operation":operation}
        raw=encode(req)
        if len(raw)>MAX_REQUEST:raise ValueError("Document reader request too big")
        (work/"request.json").write_bytes(raw)
        observer=None;stop=threading.Event();recovery=None
        if route=="pdf" and context.get("db_root"):
            from src.engine.extractors.pdf_primary_ocr_recovery import ParentRecovery
            try:recovery=ParentRecovery(context["db_root"],work,req)
            except (OSError,ValueError,TypeError):pass
        callback=context.get("on_stage")
        if route=="pdf" and (callable(callback) or recovery is not None):
            observer=threading.Thread(target=_observe_pdf_progress,args=(work,req,work_identity,callback or (lambda *a,**kw:None),stop,recovery),daemon=True)
            observer.start()
        try:
            if getattr(sys,"frozen",False):
                from src.infra.services.windows_dwg_isolation import run_document
                run_document(Path(sys.executable),Path(sys._MEIPASS),work,timeout_seconds=timeout,ocr=True if route=="image" else "optional" if route=="pdf" else False)
                boundary="WINDOWS_APPCONTAINER"
            else:
                _launch_source(work,timeout)
                boundary="DEVELOPMENT_PROCESS_ONLY"
        finally:
            stop.set()
            if observer is not None:observer.join()
        if require_plain_directory(work)!=work_identity or require_plain_directory(work/"input")!=input_identity:
            raise ValueError("Document reader workspace identity changed")
        require_plain_file(target,512*1024*1024)
        if sha256_file(target)!=sha or sha256_file(source)!=sha:raise ValueError("Document reader source changed")
        result=_load_receipt(work,req,record_spool=record_spool)
        if route=="pdf" and result.success:
            _validate_pdf_and_publish_derivatives(work,req,result,context.get("db_root"))
        if is_operation:
            _validate_review_operation(work,req,result)
        result.metadata["document_reader_process_boundary"]=boundary
        return result


def _validate_review_operation(work,req,result):
    from src.workers.document_review_operations import MAX_PIXEL_BYTES,MAX_RASTER_PIXELS
    if not result.success:
        if result.records or (work/"pixels.rgb").exists():raise ValueError("Failed review returned evidence")
        return
    if len(result.records)!=1:raise ValueError("Review operation result count mismatch")
    data=result.records[0]["data"];op=req["operation"]
    if data["operation"]!=op or result.metadata.get("operation_status")!="OK":raise ValueError("Review operation identity mismatch")
    pixels=data["pixels"];path=work/"pixels.rgb";payload=data["payload"]
    if op["kind"]=="ifc_space_profile_inventory":
        from src.engine.extractors.ifc_space_profile_source import validate
        if payload.get("source_sha256")!=req["context"]["source_sha256"] or pixels is not None or path.exists():raise ValueError("IFC space source binding differs.")
        validate(payload)
    if op["kind"]=="ifc_distribution_inventory":
        from src.engine.extractors.ifc_distribution_source import validate
        if payload.get("source_sha256")!=req["context"]["source_sha256"] or pixels is not None or path.exists():raise ValueError("IFC distribution source binding differs.")
        validate(payload)
    if op["kind"]=="ifc_material_assignment_inventory":
        from src.engine.extractors.ifc_material_assignment_source import validate
        if payload.get("source_sha256")!=req["context"]["source_sha256"] or pixels is not None or path.exists():raise ValueError("IFC material source binding differs.")
        validate(payload)
    if op["kind"]=="raster_primary_ocr":
        from src.engine.extractors.local_ocr import validate_languages
        validate_languages(op["language"])
        raw=payload.get("raster_source_receipt") or {};regions=payload.get("ocr_regions") or {};canvas=payload.get("ocr_canvas_receipt")
        size=raw.get("authored_size_px");words=regions.get("words");text=payload.get("text")
        if (pixels is not None or path.exists() or payload.get("source_sha256")!=req["context"]["source_sha256"] or payload.get("page")!=1 or payload.get("count")!=1 or payload.get("language")!=op["language"]
                or payload.get("can_govern_truth") is not False or payload.get("visible_text_complete") is not False or raw.get("status")!="DECODED_SOURCE_COORDINATE_RECEIPT" or raw.get("frame")!=1 or raw.get("format") not in ("PNG","JPEG")
                or not isinstance(size,list) or len(size)!=2 or any(type(n) is not int or n<=0 for n in size) or size[0]*size[1]>MAX_RASTER_PIXELS or raw.get("decoded_size_px")!=size
                or not re.fullmatch(r"[0-9a-f]{64}",str(raw.get("decoded_pixel_sha256"))) or not re.fullmatch(r"[0-9a-f]{64}",str(payload.get("review_rgb_sha256")))
                or regions.get("status") not in ("OCR_UNVERIFIED","REGIONS_UNAVAILABLE") or regions.get("coordinate_space")!="rendered_image_pixels_top_left"
                or [regions.get("width"),regions.get("height")]!=size or not isinstance(words,list) or len(words)>10000 or not isinstance(text,str) or len(text)>200000):
            raise ValueError("Embedded primary OCR receipt identity/limits invalid")
        if isinstance(canvas,dict) and canvas.get("rgb_pixel_sha256")!=payload["review_rgb_sha256"]:raise ValueError("Embedded OCR canvas differs")
        if canvas is None and raw.get("decoded_mode")=="RGB" and raw["decoded_pixel_sha256"]!=payload["review_rgb_sha256"]:raise ValueError("Embedded OCR source pixel digest differs")
        for word in words:
            box=word.get("bbox_px") if isinstance(word,dict) else None
            if not isinstance(box,list) or len(box)!=4 or any(type(x) is not int for x in box) or not 0<=box[0]<box[2]<=size[0] or not 0<=box[1]<box[3]<=size[1] or not isinstance(word.get("text"),str) or not 0<len(word["text"])<=4096 or type(word.get("confidence_raw")) not in (int,float) or not math.isfinite(word["confidence_raw"]):raise ValueError("Embedded OCR word outside exact source frame")
    if op["kind"]=="raster_independent_ocr":
        from src.engine.extractors.independent_ocr import _validate_observation
        from src.engine.extractors.rapid_ocr_worker import PINS,VERSIONS,MAX_OBSERVATIONS
        c=payload.get("candidate") or {};canvas=payload.get("ocr_canvas_receipt") or {};w,h=c.get("width"),c.get("height")
        if (pixels is not None or path.exists() or payload.get("source_sha256")!=req["context"]["source_sha256"] or payload.get("page")!=op["page"] or payload.get("can_govern_truth") is not False
            or type(w) is not int or type(h) is not int or not 0<w*h<=MAX_RASTER_PIXELS or w<=0 or h<=0 or (payload.get("raster_source_receipt") or {}).get("authored_size_px")!=[w,h] or (payload.get("raster_source_receipt") or {}).get("frame")!=op["page"] or type(payload.get("count")) is not int or not op["page"]<=payload["count"]<=4096
            or c.get("schema")!="independent-raster-ocr/v1" or c.get("strategy")!="INDEPENDENT_RAPIDOCR" or c.get("model_sha256")!=PINS or c.get("engine_versions")!=VERSIONS
            or c.get("execution")!="EXISTING_SOURCE_READER_CHILD_DIRECT" or c.get("authority")!="OCR_REVIEW_ONLY" or c.get("status") not in ("UNVERIFIED","NO_WORDS")
            or c.get("coordinate_space")!="original_image_pixels_top_left" or c.get("rgb_pixel_sha256")!=payload.get("review_rgb_sha256") or not re.fullmatch(r"[0-9a-f]{64}",str(c.get("rgb_pixel_sha256")))):
            raise ValueError("Independent OCR source review identity mismatch")
        rows=[c.get(k) for k in ("words","lines","geometry_holds")]
        if not all(isinstance(g,list) for g in rows) or sum(map(len,rows))>MAX_OBSERVATIONS or (c["status"]=="NO_WORDS")!=(not bool(rows[0] or rows[1])):
            raise ValueError("Independent OCR source review observations invalid")
        for rows,held in zip(rows,(False,False,True)):
            for row in rows:_validate_observation(row,w,h,held)
    if op["kind"] in ("pdf_render","raster_frame","pdf_quote_crop","pdf_visual_region"):
        if not isinstance(pixels,dict) or set(pixels)!={"width","height","bytes","sha256"}:raise ValueError("Review pixel receipt invalid")
        w,h,size=pixels["width"],pixels["height"],pixels["bytes"]
        if (type(w) is not int or type(h) is not int or type(size) is not int or w<=0 or h<=0 or
            w*h>MAX_RASTER_PIXELS or size!=3*w*h or size>MAX_PIXEL_BYTES or not isinstance(pixels["sha256"],str)):
            raise ValueError("Review pixels exceed budget")
        if op["kind"]=="pdf_render":
            zoom=3 if op["review"] else op["zoom"]
            if w>540*zoom+2 or h>460*zoom+2:raise ValueError("PDF preview exceeds requested frame")
            frame=payload.get("frame")
            if op["with_frame"]:
                if (not isinstance(frame,dict) or frame.get("rotation_degrees") not in (0,90,180,270)
                    or not isinstance(frame.get("page_box"),list) or len(frame["page_box"])!=4
                    or frame["page_box"][:2]!=[0,0] or any(type(x) not in (int,float) or not 0<x<=100000 for x in frame["page_box"][2:])):
                    raise ValueError("PDF preview frame invalid")
                if op["backend"]=="pdfium":
                    crop=frame.get("crop_pdf_space")
                    if not isinstance(crop,list) or len(crop)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) for v in crop) or any(abs(a-b)>.01 for a,b in zip((crop[2]-crop[0],crop[3]-crop[1]),frame["page_box"][2:])):
                        raise ValueError("PDFium preview crop frame invalid")
            elif frame is not None:raise ValueError("Unexpected PDF preview frame")
        if op["kind"]=="pdf_visual_region":
            if (w*h>2_000_000 or max(w,h)>1602 or payload.get("source_sha256")!=req["context"]["source_sha256"] or payload.get("page")!=op["page"] or payload.get("region_user_points")!=op["region"] or payload.get("rotation")!=op["rotation"] or payload.get("language")!=op["language"] or payload.get("psm")!=op["psm"] or payload.get("can_govern_truth") is not False or payload.get("can_govern_quantity") is not False or payload.get("oriented_crop_size_px")!=[w,h] or payload.get("ocr_status") not in ("UNVERIFIED","HOLD") or not isinstance(payload.get("text"),str) or len(payload["text"])>4096 or not isinstance(payload.get("words"),list) or len(payload["words"])>200):
                raise ValueError("Visual source region receipt invalid")
            for word in payload["words"]:
                box=word.get("bbox_px")
                if not isinstance(box,list) or len(box)!=4 or any(type(x) is not int for x in box) or not 0<=box[0]<box[2]<=w or not 0<=box[1]<box[3]<=h or not isinstance(word.get("text"),str):raise ValueError("Visual OCR word outside exact crop")
        elif op["kind"]=="pdf_quote_crop":
            if w>1602 or h>1002 or payload:raise ValueError("Native quote crop exceeds requested bounds")
        elif type(payload.get("count")) is not int or not op["page"]<=payload["count"]<=4096:
            raise ValueError("Review page count mismatch")
        if require_plain_file(path,MAX_PIXEL_BYTES)!=size:raise ValueError("Review pixel byte count mismatch")
        raw=path.read_bytes()
        if len(raw)!=size or hashlib.sha256(raw).hexdigest()!=pixels["sha256"]:raise ValueError("Review pixel digest mismatch")
        if op["kind"]=="pdf_visual_region":
            from PIL import Image
            original=Image.frombytes("RGB",(w,h),raw)
            try:
                if op["rotation"]:
                    restored=original.rotate(-op["rotation"],expand=True)
                    original.close();original=restored
                if list(original.size)!=payload.get("original_crop_size_px") or hashlib.sha256(original.tobytes()).hexdigest()!=payload.get("original_crop_rgb_sha256"):
                    raise ValueError("Visual source crop digest mismatch")
            finally:original.close()
        result.metadata["_pixels_rgb"]=raw
    elif pixels is not None or path.exists():raise ValueError("Unexpected review pixel payload")
    if op["kind"]=="pdf_ruled_table":
        from src.engine.extractors.pdf_ruled_table import validate_table_receipt
        validate_table_receipt(payload,op,req["context"]["source_sha256"])
    if op["kind"]=="pdf_sheet_ocr":
        size=payload.get("render_size_px");frame=payload.get("page_bbox");lines=payload.get("lines")
        if (payload.get("schema")!="pdf-sheet-ocr-navigation/v1" or payload.get("source_sha256")!=req["context"]["source_sha256"]
            or payload.get("page")!=op["page"] or payload.get("language")!=op["language"] or payload.get("psm")!=11 or payload.get("render_dpi")!=150
            or payload.get("status") not in ("OCR_REVIEW_ONLY","HOLD") or payload.get("can_govern_truth") is not False or payload.get("can_govern_quantity") is not False
            or payload.get("rotation") not in (0,90,180,270) or not isinstance(size,list) or len(size)!=2
            or any(type(n) is not int or not 0<n<=20000 for n in size) or size[0]*size[1]>24_000_000
            or not isinstance(frame,list) or len(frame)!=4 or any(type(x) not in (float,int) or not math.isfinite(x) for x in frame)
            or not (frame[0]<frame[2] and frame[1]<frame[3]) or not isinstance(payload.get("render_rgb_sha256"),str)
            or not re.fullmatch(r"[0-9a-f]{64}",payload["render_rgb_sha256"]) or not isinstance(lines,list) or len(lines)>2500
            or (payload["status"]=="HOLD" and lines)):
            raise ValueError("Whole-sheet OCR evidence receipt invalid")
        total_chars=0
        for line in lines:
            if not isinstance(line,dict):raise ValueError("Invalid whole-sheet OCR line")
            total_chars+=len(line["literal"]) if isinstance(line.get("literal"),str) else 0
            if total_chars>200000:raise ValueError("Whole-sheet OCR text exceeds budget")
            box=line.get("bbox_px");r=line.get("bbox_user_points")
            if (not isinstance(line.get("literal"),str) or not 0<len(line["literal"])<=4096
                or not isinstance(box,list) or len(box)!=4 or any(type(x) is not int for x in box)
                or not (0<=box[0]<box[2]<=size[0] and 0<=box[1]<box[3]<=size[1])
                or not isinstance(r,list) or len(r)!=4 or any(type(x) not in (int,float) or not math.isfinite(x) for x in r)
                or not (frame[0]<=r[0]<r[2]<=frame[2] and frame[1]<=r[1]<r[3]<=frame[3])):
                raise ValueError("Whole-sheet OCR observation outside verified frame")
    if op["kind"]=="ifc_component_types":
        from src.engine.extractors.ifc_extractor import MAX_COMPONENT_TYPE_ROWS
        rows=payload.get("rows")
        if (payload.get("source_sha256")!=req["context"]["source_sha256"] or payload.get("entity_class")!=op["entity_class"] or payload.get("status")!="NATIVE_COMPONENT_TYPE_REVIEW_ONLY" or payload.get("can_govern_truth") is not False or not isinstance(rows,dict) or len(rows)>MAX_COMPONENT_TYPE_ROWS):raise ValueError("Invalid native component type receipt.")
        digest=lambda v:isinstance(v,str) and bool(re.fullmatch(r"[0-9a-f]{64}",v))
        for guid,row in rows.items():
            if not isinstance(row,dict) or row.get("guid")!=guid or not re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}",guid) or row.get("class")!=op["entity_class"] or type(row.get("step_id")) is not int or row["step_id"]<=0 or not digest(row.get("component_statement_text_sha256")) or not isinstance(row.get("type"),list) or len(row["type"])>64:raise ValueError("Invalid native element identity.")
            for link in row["type"]:
                if not isinstance(link,dict) or any(type(link.get(k)) is not int or link[k]<=0 for k in ("relationship_step","target_step")) or not isinstance(link.get("target_guid"),str) or not re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}",link["target_guid"]) or not isinstance(link.get("target_class"),str) or not all(digest(link.get(k)) for k in ("relationship_statement_text_sha256","target_statement_text_sha256")):raise ValueError("Invalid native type relation.")
    if op["kind"]=="pdf_reference_text":
        if not isinstance(payload,dict) or set(payload)!={"text"} or not isinstance(payload["text"],str) or not 1<=len(payload["text"])<=150000 or not payload["text"].strip():
            raise ValueError("Native reference page receipt invalid")
    if op["kind"]=="pdf_tagged_native_cell_text":
        from src.application.services.pdf_tagged_cell_text_review import validate_worker
        validate_worker(payload,req["context"]["source_sha256"],op["page"],op["mcids"])
    if op["kind"]=="pdf_render_command_manifest":
        from src.engine.extractors.pdfium_text_evidence import mode_evidence,SCHEMA,MAX_PAGE_CHARS,MAX_PAGE_BYTES
        m=payload.get("manifest")
        if (set(payload)!={"manifest","can_govern_truth"} or payload["can_govern_truth"] is not False or pixels is not None or path.exists()
            or not isinstance(m,dict) or m.get("schema")!=SCHEMA or m.get("source_sha256")!=req["context"]["source_sha256"]
            or m.get("page_no")!=op["page"] or m.get("run_id")!="query-reinspection" or m.get("status") not in ("NATIVE_TEXT_CAPTURED","HOLD")):
            raise ValueError("Native rendering-command review scope mismatch")
        if m["status"]=="NATIVE_TEXT_CAPTURED":
            if type(m.get("characters")) is not int or not 0<=m["characters"]<=MAX_PAGE_CHARS or type(m.get("encoded_bytes")) is not int or not 0<=m["encoded_bytes"]<=MAX_PAGE_BYTES:
                raise ValueError("Unbounded native rendering-command manifest")
            mode_evidence(m)
    if op["kind"]=="pdf_native_page_characters":
        from src.application.services.pdfium_raw_text_review import validate_selected_native_page
        validate_selected_native_page(payload,req["context"]["source_sha256"],op["page"])
    if op["kind"]=="pdf_native_text_set":
        n=payload.get("count");pages=payload.get("pages")
        if type(n) is not int or not 1<=n<=4096 or not isinstance(pages,list) or any(not isinstance(r,dict) or set(r)!={"page_no","text"} or type(r["page_no"]) is not int or not 1<=r["page_no"]<=n or not isinstance(r["text"],str) for r in pages):
            raise ValueError("Native text receipt invalid")
        if [r["page_no"] for r in pages]!=(op["pages"] if op["mode"]=="bid" else list(range(1,n+1))):
            raise ValueError("Native text page sequence mismatch")
        if sum(len(r["text"]) for r in pages)>(2_000_000 if op["mode"]=="bid" else 300000):raise ValueError("Native text receipt over budget")
    if op["kind"]=="doc_fields":
        from src.engine.extractors.legacy_doc_fields import MAX_DATE_FIELDS,MAX_HEADER_STORIES,validate_main_story_receipt
        fields,headers=payload.get("fields"),payload.get("header_stories")
        if (payload.get("source_sha256")!=req["context"]["source_sha256"] or payload.get("status")!="NATIVE_DOC_FIELD_CACHE_REVIEW_ONLY"
            or payload.get("table_stream") not in ("0Table","1Table") or any(not isinstance(payload.get(k),str) or not re.fullmatch(r"[0-9a-f]{64}",payload[k]) for k in ("table_sha256","word_document_sha256"))
            or not isinstance(fields,list) or len(fields)>MAX_DATE_FIELDS or not isinstance(headers,list) or len(headers)>MAX_HEADER_STORIES):
            raise ValueError("Legacy DOC source receipt mismatch")
        ids=set()
        for row in fields:
            begin=row.get("begin") if isinstance(row,dict) else None
            if not isinstance(begin,dict) or type(begin.get("story_cp")) is not int or begin["story_cp"]<0 or not isinstance(row.get("story"),str) or not isinstance(row.get("field_type"),str) or row.get("can_govern_date") is not False:
                raise ValueError("Invalid legacy DOC field identity")
            ident=(row["story"],begin["story_cp"])
            if ident in ids:raise ValueError("Ambiguous legacy DOC field identity")
            ids.add(ident)
        for i,row in enumerate(headers):
            if not isinstance(row,dict) or row.get("story_index")!=i or row.get("can_govern_project_fact") is not False or row.get("physical_page_assignment")!="NOT_INFERRED":
                raise ValueError("Invalid legacy DOC header story identity")
        validate_main_story_receipt(payload)
    if op["kind"]=="office_picture_custody":
        from src.engine.extractors.office_picture_source import validate_capture
        if pixels is not None or path.exists() or set(payload)!={"receipt","records","can_govern_truth"} or payload["can_govern_truth"] is not False:raise ValueError("Invalid native Office picture payload")
        validate_capture(payload["receipt"],payload["records"],req["context"]["source_sha256"])
    if op["kind"]=="workbook_native_definition_inventory":
        from src.engine.extractors.workbook_native_definitions import validate
        if pixels is not None or path.exists() or set(payload)!={"receipt","records","can_govern_truth"} or payload["can_govern_truth"] is not False:raise ValueError("Invalid native workbook definition review payload")
        validate(payload["receipt"],payload["records"],req["context"]["source_sha256"])
    if op["kind"]=="workbook_cells":
        cells=payload.get("cells");part=payload.get("part")
        if not isinstance(cells,dict) or set(cells)!=set(op["addresses"]) or not isinstance(part,str) or not part.startswith("xl/worksheets/") or len(part)>256 or ".." in part:
            raise ValueError("Workbook selected cell identity mismatch")
        for address,cell in cells.items():
            if not isinstance(cell,dict) or set(cell)!={"cell","value","native_decimal","formula","authored_value"} or cell["cell"]!=address:
                raise ValueError("Workbook cell receipt invalid")
    if op["kind"]=="workbook_rows":
        rows=payload.get("rows");headers=payload.get("headers")
        if payload.get("sheet")!=op["sheet"] or not isinstance(headers,list) or len(headers)>100 or not isinstance(rows,list) or len(rows)>9999:
            raise ValueError("Workbook row receipt invalid")
        if "columns" in op:
            part=payload.get("part")
            if not isinstance(part,str) or not part.startswith("xl/worksheets/") or ".." in part or len(part)>256:
                raise ValueError("Workbook literal row source part invalid")
        last=1
        for r in rows:
            if not isinstance(r,list) or len(r)!=2 or type(r[0]) is not int or not last<r[0]<=10000 or not isinstance(r[1],list) or len(r[1])!=len(headers):
                raise ValueError("Workbook native row identity mismatch")
            last=r[0]
    if op["kind"]=="workbook_sheets" and (not isinstance(payload.get("sheets"),list) or any(not isinstance(s,str) for s in payload["sheets"])):
        raise ValueError("Workbook sheet receipt invalid")
    if op["kind"]=="cad_note":
        if (not isinstance(payload,dict) or set(payload)!={"handle","entity_type","layer","layout","raw_text","plain_text"}
            or any(not isinstance(v,str) for v in payload.values())
            or payload["handle"].upper()!=op["handle"].upper()
            or payload["entity_type"] not in ("TEXT","MTEXT","MULTILEADER")
            or not 0<len(payload["raw_text"])<=100000 or len(payload["plain_text"])>100000):
            raise ValueError("Invalid selected CAD note receipt")
    if op["kind"] in ("cad_inventory","cad_layer"):
        items=payload.get("entities")
        if not isinstance(items,list) or len(items)>20000 or type(payload.get("insunits")) is not int:
            raise ValueError("CAD native inventory receipt invalid")
        seen=set()
        for item in items:
            if not isinstance(item,dict) or not all(isinstance(item.get(k),str) for k in ("handle","entity_type","layer")) or item["handle"].upper() in seen:
                raise ValueError("CAD native entity identity mismatch")
            seen.add(item["handle"].upper())
            if op["kind"]=="cad_layer" and item["layer"]!=payload.get("layer"):raise ValueError("CAD source layer mismatch")
        if op["kind"]=="cad_layer" and (op["layer"] is not None and payload.get("layer")!=op["layer"] or op["handle"] is not None and op["handle"].upper() not in seen):
            raise ValueError("CAD requested layer/handle missing")
    if op["kind"]=="workbook_preflight" and (type(payload.get("linked_content")) is not int or payload["linked_content"]<0):raise ValueError("Workbook preflight receipt invalid")
    if op["kind"] in ("pdf_written","pdf_region","pdf_measurement_frame","pdf_vector_manifest","pdf_source_manifests","pdf_embedded_font_candidates") and (op["kind"]!="pdf_region" or payload.get("status")=="REGION_STROKES_CAPTURED"):
        if payload.get("source_sha")!=req["context"]["source_sha256"] or payload.get("page_no")!=op["page"]:
            raise ValueError("Review source/page identity mismatch")


class ReviewOperationError(ValueError):
    def __init__(self,reason,status="HOLD"):
        super().__init__(reason);self.status=status


# Native frame/policy/read receipts are immutable for the exact source bytes.
# A small per-session cache prevents process startup for every repeated click;
# the caller still rechecks DB readiness and the source digest on each hit.
_REVIEW_CACHE=OrderedDict()
_REVIEW_CACHE_LOCK=threading.Lock()
_REVIEW_CACHE_BYTES=16*1024*1024
_REVIEW_CACHE_COUNT=32


def execute_document_review(source,source_sha,operation,*,suffix=".pdf",timeout=60,cancel=None):
    """Only fixed operation arguments travel to the child; no DB or live path."""
    if cancel is not None and cancel.is_set():
        from src.infra.adapters.cancellation import CancellationError
        raise CancellationError("Source review cancelled before reader launch.")
    route="office_picture_operation" if operation["kind"]=="office_picture_custody" and suffix in (".docx",".pptx",".xlsx",".xlsm") else "pdf_operation" if suffix==".pdf" else "workbook_operation" if suffix==".xlsx" else "cad_operation" if suffix==".dxf" else "doc_operation" if suffix==".doc" else "ifc_material_operation" if suffix==".ifc" else "raster_operation"
    from src.workers.document_review_operations import validate_operation
    validate_operation(route,operation)
    key=(str(Path(source).resolve()),source_sha,encode(operation)) if operation["kind"] in ("pdf_scale","pdf_measurement_frame","pdf_vector_manifest","pdf_source_manifests","pdf_written","pdf_words","pdf_reference_text","pdf_native_text_set","workbook_preflight","workbook_sheets","workbook_rows","workbook_cells","cad_inventory","cad_rectangle","cad_layer","cad_note","doc_fields","ifc_component_types") else None
    if key is not None:
        with _REVIEW_CACHE_LOCK:
            cached=_REVIEW_CACHE.get(key)
            if cached is not None:_REVIEW_CACHE.move_to_end(key)
        if cached is not None:
            if sha256_file(source)!=source_sha:raise ValueError("Original reader source identity differs")
            return strict_json(cached),None,None
    ctx={"doc_id":"review","file_version_id":"review","run_id":uuid.uuid4().hex,"source_sha256":source_sha}
    result=execute_reader(route,source,ctx,operation=operation,source_suffix=suffix,timeout=timeout,cancel=cancel)
    if not result.success:
        raise ReviewOperationError(result.diagnostics[0] if result.diagnostics else "Source review unavailable",result.metadata.get("operation_status"))
    record=result.records[0]["data"]
    if key is not None:
        receipt=encode(record["payload"])
        if len(receipt)<=2*1024*1024:
            with _REVIEW_CACHE_LOCK:
                _REVIEW_CACHE[key]=receipt;_REVIEW_CACHE.move_to_end(key)
                while len(_REVIEW_CACHE)>_REVIEW_CACHE_COUNT or sum(map(len,_REVIEW_CACHE.values()))>_REVIEW_CACHE_BYTES:_REVIEW_CACHE.popitem(last=False)
    return record["payload"],record["pixels"],result.metadata.get("_pixels_rgb")
