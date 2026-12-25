"""Minimal bounded document worker. No project DB or original directory.

Launched with a fixed application entrypoint, not instructions from a file.
Source development runs have process limits; packaged Windows additionally
requires the AppContainer launcher. A JSON/NDJSON protocol never uses pickle.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys

ROUTES={
    "image":{".png",".jpg",".jpeg",".bmp",".tif",".tiff",".webp"},
    "word":{".docx",".odt"}, "excel":{".xlsx",".xlsm",".xls"},
    "pptx":{".pptx"}, "dxf":{".dxf"}, "dgn":{".dgn"}, "p6":{".xer"},
    "text":{".txt",".md",".log"}, "csv":{".csv",".tsv"},
    "json":{".json"}, "yaml":{".yaml",".yml"}, "xml":{".xml"},
}
MAX_REQUEST=16*1024
MAX_META=8*1024*1024
MAX_LINE=32*1024*1024
MAX_RECORD_BYTES=128*1024*1024
MAX_SPOOL_RECORD_BYTES=384*1024*1024
MAX_RECORDS=250_000
CONTEXT_KEYS={"doc_id","file_version_id","source_sha256","run_id"}
SCHEMA="serapeum-document-reader-v1"


def digest(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as inp:
        while data:=inp.read(1024*1024):h.update(data)
    return h.hexdigest()


def strict_json(data):
    def pairs(items):
        out={}
        for k,v in items:
            if k in out:raise ValueError("Duplicate JSON object key in worker protocol")
            out[k]=v
        return out
    return json.loads(data,object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid JSON numeric literal")))


def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")


def require_plain_file(path,limit):
    p=Path(path);st=p.lstat()
    if not stat.S_ISREG(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400 or st.st_nlink!=1 or st.st_size>limit:
        raise ValueError("Worker file is not a bounded regular file")
    return st.st_size


def require_plain_directory(path):
    p=Path(path);st=p.lstat()
    if not stat.S_ISDIR(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400:
        raise ValueError("Document reader directory is linked or replaced")
    return (st.st_dev,st.st_ino)


def request_from_disk(work):
    path=work/"request.json";require_plain_file(path,MAX_REQUEST)
    req=strict_json(path.read_bytes())
    if set(req)!={"schema","nonce","route","source_name","context","include_appenders","ocr_languages"} or req["schema"]!=SCHEMA or not re.fullmatch(r"[0-9a-f]{32}",req["nonce"]):
        raise ValueError("Invalid document reader request")
    name=req["source_name"];route=req["route"];ctx=req["context"]
    if (route not in ROUTES or not isinstance(name,str) or name in ("",".","..") or
            any(c in name for c in ("/","\\",":","\x00")) or Path(name).suffix.lower() not in ROUTES[route]):
        raise ValueError("Unapproved worker source type")
    if not isinstance(ctx,dict) or set(ctx)!=CONTEXT_KEYS or any(not isinstance(v,str) or not v or len(v)>256 for v in ctx.values()):
        raise ValueError("Invalid bounded reader context")
    if not re.fullmatch(r"[0-9a-f]{64}",ctx["source_sha256"]) or type(req["include_appenders"]) is not bool:
        raise ValueError("Missing exact reader source identity")
    if route=="image":
        if not isinstance(req["ocr_languages"],str) or len(req["ocr_languages"])>128 or not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*",req["ocr_languages"]):
            raise ValueError("Invalid worker OCR language selection")
    elif req["ocr_languages"] is not None:raise ValueError("Unexpected OCR language selection")
    require_plain_directory(work/"input")
    inp=work/"input"/name
    require_plain_file(inp,512*1024*1024)
    if digest(inp)!=ctx["source_sha256"]:raise ValueError("Disposable source identity mismatch")
    return req,inp


def allowed_record(route,record,context):
    if not isinstance(record,dict) or not {"type","data"}<=set(record)<= {"type","data","provenance"}:return False
    typ=record["type"];data=record["data"]
    if not isinstance(typ,str) or not isinstance(data,dict):return False
    if "provenance" in record and not isinstance(record["provenance"],dict):return False
    if "run_id" in data and data["run_id"]!=context["run_id"]:return False
    if route=="dgn":
        return typ=="native_reader_record" and data.get("run_id")==context["run_id"] and data.get("derivative_sha256")==context["source_sha256"] and isinstance(data.get("record_type"),str) and bool(re.fullmatch(r"dgn_[a-z0-9_]{1,100}",data["record_type"]))
    if route=="dxf":
        return bool(re.fullmatch(r"dxf_[a-z0-9_]{1,100}",typ))
    if route=="p6":return typ in {"p6_raw_row","p6_project","p6_wbs","p6_activity","p6_relation"}
    if route=="excel" and typ=="register_row":
        return isinstance(data.get("sheet_name"),str) and type(data.get("row_index")) is int and isinstance(data.get("content"),dict)
    if route=="image":
        meta=data.get("metadata",{})
        return (typ=="pdf_page" and type(data.get("page_no")) is int and data["page_no"]>0
                and isinstance(data.get("text_content"),str) and isinstance(meta,dict)
                and meta.get("source_type")=="image" and meta.get("location_kind")=="image_frame"
                and meta.get("evidence_quality") in {"OCR_REQUIRED","OCR_UNVERIFIED"}
                and type(meta.get("width")) is int and meta["width"]>0
                and type(meta.get("height")) is int and meta["height"]>0)
    if typ=="pdf_page":return route in {"word","pptx","text","csv","json","yaml","xml"} and type(data.get("page_no")) is int and data["page_no"]>0 and isinstance(data.get("text_content"),str)
    if route=="xml" and typ=="mspdi_record":return data.get("run_id")==context["run_id"]
    if typ=="native_reader_record":
        kinds={"word":{"office_chart_source","word_review_source"},"excel":{"office_chart_source"},"pptx":{"office_chart_source"}}
        if route in kinds:
            return (data.get("run_id")==context["run_id"] and data.get("derivative_sha256")==context["source_sha256"]
                    and data.get("record_type") in kinds[route])
        if route in {"text","json","yaml","xml","csv"}:
            raw=data.get("raw")
            return (data.get("run_id")==context["run_id"] and data.get("record_type")=="structured_literal_source_chunk"
                    and isinstance(raw,dict) and raw.get("source_sha256")==context["source_sha256"]
                    and data.get("derivative_sha256")==hashlib.sha256(json.dumps(raw,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest())
        return False
    return False


def read_source(route,path,context,include_appenders):
    # Static imports are intentional: the packaged worker shares only
    # existing code and cannot dynamically select document-named modules.
    if route=="image":
        from src.engine.extractors.image_extractor import ImageExtractor
        instance=ImageExtractor()
    elif route=="word":
        from src.engine.extractors.word_extractor import WordExtractor
        instance=WordExtractor()
    elif route=="excel":
        from src.engine.extractors.excel_extractor import ExcelExtractor
        instance=ExcelExtractor()
    elif route=="pptx":
        from src.engine.extractors.pptx_extractor import PPTXExtractor
        instance=PPTXExtractor()
    elif route=="dxf":
        from src.engine.extractors.dxf_extractor import DXFExtractor
        instance=DXFExtractor()
    elif route=="dgn":
        from src.engine.extractors.dgn_extractor import DGNExtractor
        instance=DGNExtractor()
    elif route=="p6":
        from src.engine.extractors.p6_extractor import P6Extractor
        instance=P6Extractor()
    elif route=="text":
        from src.engine.extractors.text_extractor import TextExtractor
        instance=TextExtractor()
    elif route=="csv":
        from src.engine.extractors.csv_extractor import CsvExtractor
        instance=CsvExtractor()
    elif route=="json":
        from src.engine.extractors.json_extractor import JsonExtractor
        instance=JsonExtractor()
    elif route=="yaml":
        from src.engine.extractors.yaml_extractor import YamlExtractor
        instance=YamlExtractor()
    elif route=="xml":
        from src.engine.extractors.mpxj_wrapper import MSPDIExtractor,looks_like_mspdi
        from src.engine.extractors.xml_extractor import XmlExtractor
        instance=MSPDIExtractor() if looks_like_mspdi(str(path)) else XmlExtractor()
    else:raise ValueError("Unsupported reader route")
    result=instance.extract(str(path),context=context)
    ext=path.suffix.lower()
    if include_appenders and ext in (".docx",".xlsx",".xlsm",".pptx") and result.success:
        from src.engine.extractors.office_chart_source import append_chart_source
        append_chart_source(result,path,context)
        if ext==".docx":
            from src.engine.extractors.word_review_source import append_word_review_source
            append_word_review_source(result,path,context)
    return result


def _source_process_limits():
    # Real POSIX process resource limits for development runs; not an OS
    # file/network sandbox. Windows frozen worker is limited by the job.
    if os.name!="nt":
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(2*1024**3,2*1024**3))
        resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_SPOOL_RECORD_BYTES,MAX_SPOOL_RECORD_BYTES))
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        resource.setrlimit(resource.RLIMIT_CPU,(180,185))
    # Defense-in-depth for Python networking. OS-level zero-network is
    # provided only by the AppContainer in the packaged Windows path.
    import socket
    def denied(*a,**kw):raise OSError("Document reader networking disabled")
    socket.socket.connect=denied
    socket.socket.connect_ex=denied
    socket.create_connection=denied


def worker_main(work):
    work=Path(work).resolve()
    if work!=Path.cwd().resolve() or work.name!="work":return 2
    _source_process_limits()
    req,inp=request_from_disk(work)
    context=req["context"]
    if req["route"]=="image":
        from src.engine.extractors import local_ocr
        local_ocr._worker_languages.set(local_ocr.validate_languages(req["ocr_languages"]))
    # Never load application user config or attach a project database.
    spool=None
    if req["route"]=="dgn":
        from src.engine.extractors.pdf_record_spool import PdfRecordSpool
        spool=PdfRecordSpool(work)
        reader_context={**context,"dgn_record_spool":spool}
    else:reader_context=context
    try:
        result=read_source(req["route"],inp,reader_context,req["include_appenders"])
        count=total=0;sha=hashlib.sha256()
        limit=MAX_SPOOL_RECORD_BYTES if spool is not None else MAX_RECORD_BYTES
        with (work/"records.ndjson").open("xb") as out:
            if result.success:
                for rec in result.records:
                    if not allowed_record(req["route"],rec,context):raise ValueError("Reader returned unapproved record")
                    data=encode(rec)+b"\n"
                    if len(data)>MAX_LINE or count>=MAX_RECORDS or total+len(data)>limit:
                        raise ValueError("Reader IPC record budget exceeded")
                    out.write(data);sha.update(data);count+=1;total+=len(data)
    finally:
        if spool is not None:spool.close()
    if digest(inp)!=context["source_sha256"]:raise ValueError("Reader modified disposable input")
    manifest={"schema":SCHEMA,"nonce":req["nonce"],"route":req["route"],"source_sha256":context["source_sha256"],
              "success":bool(result.success),"metadata":result.metadata,"diagnostics":result.diagnostics,
              "record_count":count,"record_bytes":total,"record_sha256":sha.hexdigest()}
    data=encode(manifest)
    if len(data)>MAX_META:raise ValueError("Reader IPC manifest budget exceeded")
    with (work/"manifest.json").open("xb") as out:out.write(data)
    return 0


if __name__=="__main__":
    # -I ignores PYTHONPATH. Source launcher supplies only trusted import
    # roots captured from the running app, not values from project data.
    if len(sys.argv)<2:raise SystemExit(2)
    repo=Path(__file__).resolve().parents[2]
    sys.path.insert(0,str(repo))
    for value in sys.argv[2:]:
        p=Path(value).resolve(strict=True)
        if not p.is_dir():raise SystemExit(2)
        sys.path.insert(1,str(p))
    raise SystemExit(worker_main(sys.argv[1]))
