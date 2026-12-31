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
import tempfile
from contextlib import contextmanager

ROUTES={
    "office_picture_operation":{".docx",".pptx",".xlsx",".xlsm"}, "ifc_material_operation":{".ifc"}, "doc_operation":{".doc"}, "mpp_derivative":{".xml"}, "cad_operation":{".dxf"}, "workbook_operation":{".xlsx"}, "pdf_operation":{".pdf"}, "raster_operation":{".png",".jpg",".jpeg",".bmp",".tif",".tiff",".webp"},
    "pdf":{".pdf"},
    "image":{".png",".jpg",".jpeg",".bmp",".tif",".tiff",".webp"},
    "word":{".docx",".odt"}, "excel":{".xlsx",".xlsm",".xls"},
    "pptx":{".pptx"}, "ppt_legacy":{".ppt"}, "dxf":{".dxf"}, "dgn":{".dgn"}, "p6":{".xer"},
    "text":{".txt",".md",".log"}, "csv":{".csv",".tsv"},
    "json":{".json"}, "gltf":{".glb",".gltf"}, "yaml":{".yaml",".yml"}, "xml":{".xml"},
}
MAX_REQUEST=16*1024
MAX_META=8*1024*1024
MAX_LINE=32*1024*1024
MAX_RECORD_BYTES=128*1024*1024
MAX_SPOOL_RECORD_BYTES=512*1024*1024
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
    if set(req)!={"schema","nonce","route","source_name","context","include_appenders","ocr_languages","pdf_backend","operation"} or req["schema"]!=SCHEMA or not re.fullmatch(r"[0-9a-f]{32}",req["nonce"]):
        raise ValueError("Invalid document reader request")
    name=req["source_name"];route=req["route"];ctx=req["context"]
    if (route not in ROUTES or not isinstance(name,str) or name in ("",".","..") or
            any(c in name for c in ("/","\\",":","\x00")) or Path(name).suffix.lower() not in ROUTES[route]):
        raise ValueError("Unapproved worker source type")
    if not isinstance(ctx,dict) or set(ctx)!=CONTEXT_KEYS or any(not isinstance(v,str) or not v or len(v)>256 for v in ctx.values()):
        raise ValueError("Invalid bounded reader context")
    if not re.fullmatch(r"[0-9a-f]{64}",ctx["source_sha256"]) or type(req["include_appenders"]) is not bool:
        raise ValueError("Missing exact reader source identity")
    if route in {"image","pdf"}:
        if not isinstance(req["ocr_languages"],str) or len(req["ocr_languages"])>128 or not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*",req["ocr_languages"]):
            raise ValueError("Invalid worker OCR language selection")
    elif req["ocr_languages"] is not None:raise ValueError("Unexpected OCR language selection")
    if route=="pdf":
        if req["pdf_backend"] not in ("pdfium","pymupdf"):raise ValueError("Invalid PDF backend")
    elif req["pdf_backend"] is not None:raise ValueError("Unexpected PDF backend")
    from src.workers.document_review_operations import validate_operation
    validate_operation(route,req["operation"])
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
    if route in ("pdf_operation","raster_operation","workbook_operation","cad_operation","doc_operation","ifc_material_operation","office_picture_operation"):
        return (typ=="document_review_result" and set(data)=={"source_sha256","operation","payload","pixels"}
                and data["source_sha256"]==context["source_sha256"] and isinstance(data["operation"],dict)
                and isinstance(data["payload"],dict) and (data["pixels"] is None or isinstance(data["pixels"],dict)))
    if route=="gltf":
        from src.engine.extractors.gltf_source import SCHEMA,RECORD_TYPE
        raw=data.get("raw")
        return (typ=="native_reader_record" and data.get("record_type")==RECORD_TYPE and
                data.get("run_id")==context["run_id"] and data.get("derivative_sha256")==context["source_sha256"] and
                type(data.get("ordinal")) is int and data["ordinal"]>=0 and isinstance(raw,dict) and
                raw.get("schema")==SCHEMA and raw.get("source_sha256")==context["source_sha256"] and
                raw.get("can_govern_truth") is False and raw.get("authority")=="ORIGINAL_SOURCE_REVIEW_ONLY" and
                isinstance(raw.get("pointer"),str) and raw["pointer"].startswith("/") and
                data.get("native_or_derivative_id")=="gltf:"+raw["pointer"])
    if route=="ppt_legacy":
        from src.engine.extractors.legacy_ppt_source import MAX_ATOM,HOLD,TEXT_TYPES,sha
        if typ=="pdf_page":
            meta=data.get("metadata")
            return (type(data.get("page_no")) is int and data["page_no"]>0 and isinstance(data.get("text_content"),str)
                    and isinstance(meta,dict) and meta.get("source_type")=="legacy_office_unverified"
                    and meta.get("location_kind")=="native_ppt_slide_text" and meta.get("evidence_quality")==HOLD
                    and meta.get("source_sha256")==context["source_sha256"] and meta.get("can_govern_project_fact") is False)
        raw=data.get("raw")
        if (typ!="native_reader_record" or data.get("run_id")!=context["run_id"] or data.get("record_type")!="legacy_ppt_text_atom"
            or data.get("derivative_sha256")!=context["source_sha256"] or not isinstance(raw,dict)
            or raw.get("source_sha256")!=context["source_sha256"] or raw.get("can_govern_project_fact") is not False
            or type(data.get("ordinal")) is not int or data["ordinal"]<0
            or type(raw.get("offset")) is not int or raw["offset"]<0
            or data.get("native_or_derivative_id")!=f"ppt:text:{raw['offset']}"
            or raw.get("record_type") not in TEXT_TYPES or not isinstance(raw.get("raw_hex"),str)
            or len(raw["raw_hex"])>MAX_ATOM*2):return False
        try:
            payload=bytes.fromhex(raw["raw_hex"])
            if len(payload)!=raw.get("byte_count") or sha(payload)!=raw.get("raw_sha256"):return False
            if raw.get("status")==HOLD:
                text=payload.decode("utf-16le" if raw["record_type"]==4000 else "latin1","strict")
                return "\x00" not in text and text==raw.get("literal")
            return raw.get("status")=="PPT_TEXT_ENCODING_HOLD" and raw.get("literal") is None
        except (ValueError,UnicodeError):return False
    if route=="mpp_derivative":
        return (typ=="mspdi_record" and data.get("run_id")==context["run_id"] and data.get("source_kind")=="MPP_DERIVATIVE"
                and type(data.get("ordinal")) is int and data["ordinal"]>=0 and data.get("record_kind") in {"project","task","relation","calendar","raw_xml_section","raw_xml_root"}
                and isinstance(data.get("source_uid"),str) and isinstance(data.get("raw"),dict))
    if route=="dgn":
        return typ=="native_reader_record" and data.get("run_id")==context["run_id"] and data.get("derivative_sha256")==context["source_sha256"] and isinstance(data.get("record_type"),str) and bool(re.fullmatch(r"dgn_[a-z0-9_]{1,100}",data["record_type"]))
    if route=="dxf":
        return bool(re.fullmatch(r"dxf_[a-z0-9_]{1,100}",typ))
    if route=="p6":return typ in {"p6_raw_row","p6_project","p6_wbs","p6_activity","p6_relation"}
    if route=="excel" and typ=="register_row":
        return isinstance(data.get("sheet_name"),str) and type(data.get("row_index")) is int and isinstance(data.get("content"),dict)
    if route=="pdf":
        if typ=="pdf_page":
            meta=strict_json(data["metadata"]) if isinstance(data.get("metadata"),str) else data.get("metadata")
            return (type(data.get("page_no")) is int and data["page_no"]>0 and isinstance(data.get("text_content"),str)
                    and isinstance(meta,dict) and meta.get("pdf_page_backend") in ("pdfium","pymupdf"))
        if typ=="doc_blocks":
            blocks=data.get("blocks")
            return data.get("doc_id")==context["doc_id"] and isinstance(blocks,list) and all(
                isinstance(b,dict) and type(b.get("page_index")) is int and b["page_index"]>=0 and isinstance(b.get("text"),str)
                and isinstance(b.get("block_id"),str) and b["block_id"].startswith(context["doc_id"]+"_") for b in blocks)
        if typ=="doc_classification":
            return isinstance(data.get("doc_type"),str) and isinstance(data.get("keywords_found"),list)
        if typ!="native_reader_record" or data.get("run_id")!=context["run_id"] or type(data.get("ordinal")) is not int or data["ordinal"]<0:return False
        kind=data.get("record_type");raw=data.get("raw");digest=data.get("derivative_sha256")
        if not isinstance(digest,str) or not re.fullmatch(r"[0-9a-f]{64}",digest):return False
        kinds={"pdf_raw_vector_chunk":"pdf-vector","pdf_raw_text_chunk":"pdf-text","pdf_authored_text_operand_chunk":"pdf-authored-text"}
        if kind in kinds:
            return (isinstance(raw,dict) and raw.get("source_sha256")==context["source_sha256"]
                    and type(raw.get("page_no")) is int and raw["page_no"]>0 and type(raw.get("chunk")) is int and raw["chunk"]>=0
                    and isinstance(raw.get("records"),list) and data.get("native_or_derivative_id")==f"{kinds[kind]}:{raw['page_no']}:{raw['chunk']}"
                    and digest==hashlib.sha256(json.dumps(raw,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest())
        if kind in ("pdf_3d_model_node","pdf_3d_tessellation") and isinstance(raw,str):
            raw=strict_json(raw)
            return isinstance(raw,dict) and raw.get("source_sha256")==context["source_sha256"] and isinstance(raw.get("data"),dict)
        return False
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
        if route=="excel" and data.get("record_type")=="workbook_native_definition":
            from src.engine.extractors.workbook_native_definitions import SCHEMA,FAMILIES
            raw=data.get("raw")
            return isinstance(raw,dict) and raw.get("schema")==SCHEMA and raw.get("kind") in FAMILIES and raw.get("source_sha256")==context["source_sha256"] and raw.get("can_govern_truth") is False and data.get("native_or_derivative_id")==raw.get("id") and data.get("run_id")==context["run_id"] and data.get("derivative_sha256")==context["source_sha256"]
        if route=="excel" and data.get("record_type")=="excel_authored_cell_note":
            from src.engine.extractors.excel_note_source import SCHEMA,_cell
            raw=data.get("raw"); fields=raw.get("fields") if isinstance(raw,dict) else None
            return (data.get("run_id")==context["run_id"] and data.get("derivative_sha256")==context["source_sha256"]
                and type(data.get("ordinal")) is int and data["ordinal"]>=0 and isinstance(fields,dict)
                and raw.get("schema")==SCHEMA and raw.get("source_sha256")==context["source_sha256"]
                and raw.get("use")=="LITERAL_CLASSIC_NOTE_REVIEW_ONLY" and raw.get("can_govern_truth") is False
                and isinstance(raw.get("id"),str) and data.get("native_or_derivative_id")=="excel-note:"+raw["id"]
                and isinstance(fields.get("attributes"),dict) and _cell(fields["attributes"].get("ref"))
                and isinstance(fields.get("text"),str) and isinstance(fields.get("author"),str))
        kinds={"word":{"office_chart_source","word_review_source"},"excel":{"office_chart_source"},"pptx":{"office_chart_source"}}
        if route=="pptx" and data.get("record_type")=="pptx_native_source":
            raw=data.get("raw")
            return isinstance(raw,dict) and raw.get("source_sha256")==context["source_sha256"] and raw.get("schema")=="serapeum.pptx-native-source/v1" and raw.get("can_govern_truth") is False and data.get("native_or_derivative_id")==raw.get("id") and raw.get("kind") in ("RELATIONSHIPS","COMPONENT","COMPONENT_CHUNK","SLIDE_ORDER") and data.get("run_id")==context["run_id"] and data.get("derivative_sha256")==context["source_sha256"]
        if route=="word" and data.get("record_type")=="word_numbering_source":
            raw=data.get("raw")
            return isinstance(raw,dict) and raw.get("source_sha256")==context["source_sha256"] and raw.get("schema")=="serapeum.word-numbering-source/v1" and raw.get("can_govern_truth") is False and data.get("native_or_derivative_id")==raw.get("id") and raw.get("kind") in ("RELATIONSHIPS","DEFINITIONS","PARAGRAPH_CONTROL") and data.get("run_id")==context["run_id"] and data.get("derivative_sha256")==context["source_sha256"]
        if route in kinds and data.get("record_type")=="office_picture_source":
            raw=data.get("raw")
            return isinstance(raw,dict) and raw.get("source_sha256")==context["source_sha256"] and raw.get("schema")=="serapeum.office-picture-source/v1" and raw.get("can_govern_truth") is False and data.get("native_or_derivative_id")==raw.get("id") and raw.get("kind") in ("MEDIA","PICTURE","UNMAPPED_RELATIONSHIP") and data.get("run_id")==context["run_id"] and data.get("derivative_sha256")==context["source_sha256"]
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
    if route in ("pdf_operation","raster_operation","workbook_operation","cad_operation","doc_operation","ifc_material_operation","office_picture_operation"):
        from src.workers.document_review_operations import review_source
        return review_source(route,path,context)
    if route=="ppt_legacy":
        from src.engine.extractors.legacy_ppt_source import extract_legacy_ppt
        return extract_legacy_ppt(path,context)
    if route=="mpp_derivative":
        from src.engine.extractors.mpxj_wrapper import _result,derivative_identity_inventory
        result=_result(path,context,"MPP_DERIVATIVE",{"derivative_source_sha256":context["source_sha256"]})
        result.metadata["mpp_derivative_identity_inventory"]=derivative_identity_inventory(result.records)
        return result
    if route=="pdf":
        from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
        instance=UniversalPdfExtractor(page_backend=context["pdf_backend"])
    elif route=="image":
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
    elif route=="gltf":
        from src.engine.extractors.gltf_source import GltfSourceExtractor
        instance=GltfSourceExtractor()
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
        from src.engine.extractors.office_picture_source import append_picture_source
        append_picture_source(result,path,context)
        if ext in (".xlsx",".xlsm"):
            from src.engine.extractors.excel_note_source import append_notes
            append_notes(result,path,context)
            from src.engine.extractors.workbook_native_definitions import append_definitions
            append_definitions(result,path,context)
        if ext==".pptx":
            from src.engine.extractors.pptx_native_source import append_pptx_source
            append_pptx_source(result,path,context)
        if ext==".docx":
            from src.engine.extractors.word_review_source import append_word_review_source
            append_word_review_source(result,path,context)
    return result


def _source_process_limits(route=None):
    # Real POSIX process resource limits for development runs; not an OS
    # file/network sandbox. Windows frozen worker is limited by the job.
    if os.name!="nt":
        import resource
        resource.setrlimit(resource.RLIMIT_AS,(2*1024**3,2*1024**3))
        resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_SPOOL_RECORD_BYTES,MAX_SPOOL_RECORD_BYTES))
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        cpu=600 if route=="pdf" else 180
        resource.setrlimit(resource.RLIMIT_CPU,(cpu,cpu+5))
    # Defense-in-depth for Python networking. OS-level zero-network is
    # provided only by the AppContainer in the packaged Windows path.
    import socket
    def denied(*a,**kw):raise OSError("Document reader networking disabled")
    socket.socket.connect=denied
    socket.socket.connect_ex=denied
    socket.create_connection=denied


def _verified_private_temp_path(scratch, identity, path, *, windows_access_denied=False):
    """Verify every confined directory component without following a reparse point.

    Windows' strict realpath requests a normalized path from a handle. A
    zero-capability AppContainer can be denied that namespace operation even
    when lstat can read the exact directory entry. Only the specific WinError
    5 case may use non-strict canonicalization, and only with independently
    available, stable nonzero file identities for the entire confined chain.
    No path outside the launcher-authorized scratch can be admitted.
    """
    scratch,path=Path(scratch),Path(path)
    if not scratch.is_absolute() or not path.is_absolute():
        raise ValueError("Document reader temporary directory path not absolute")
    try:relative=path.relative_to(scratch)
    except ValueError:raise ValueError("Temporary directory outside reader scratch") from None
    if ".." in relative.parts:
        raise ValueError("Temporary directory outside reader scratch")
    def snapshot():
        cursor=scratch
        root=require_plain_directory(cursor)
        if root!=identity:
            raise ValueError("Document reader scratch identity changed")
        chain=[root]
        for component in relative.parts:
            cursor=cursor/component
            chain.append(require_plain_directory(cursor))
        return tuple(chain)
    before=snapshot()
    try:
        canonical=path.resolve(strict=True)
    except PermissionError as exc:
        if not windows_access_denied or getattr(exc,"winerror",None)!=5:
            raise
        # CPython can return only parent-enumerated attributes after a denied
        # Windows handle open, with no file index. That is insufficient for
        # this fallback. Require actual file identities on the scratch volume.
        if any(dev!=identity[0] or ino<=0 for dev,ino in before):
            raise ValueError("Document reader temporary directory identity unavailable") from exc
        canonical=path.resolve(strict=False)
    if canonical!=path or snapshot()!=before:
        raise ValueError("Linked or replaced document reader temporary directory path")
    return before


def _inherited_worker_mkdtemp(scratch, identity, suffix=None, prefix=None, dir=None):
    """Create only a child of the pre-authorized disposable scratch.

    CPython 3.12.4+ gives Windows mode 0700 a protected owner/admin DACL.
    tempfile.mkdtemp uses that mode and would discard the AppContainer SID
    inherited from work. Omit the mode only in this confined scratch tree;
    never change the application's normal secure tempfile creation.
    """
    if require_plain_directory(scratch)!=identity:
        raise ValueError("Document reader scratch identity changed")
    suffix="" if suffix is None else suffix
    prefix=tempfile.gettempprefix() if prefix is None else prefix
    if any(not isinstance(x,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{0,128}",x) for x in (prefix,suffix)):
        raise ValueError("Unsafe document reader temporary directory name")
    if suffix.endswith("."):
        raise ValueError("Unsafe document reader temporary directory suffix")
    if dir is None:
        parent=scratch
    else:
        if isinstance(dir,bytes):
            raise ValueError("Unsafe document reader temporary directory parent")
        parent=Path(dir)
        if not parent.is_absolute():parent=Path.cwd()/parent
    parent_chain=_verified_private_temp_path(scratch,identity,parent,windows_access_denied=os.name=="nt")
    for _ in range(64):
        candidate=parent/(prefix+os.urandom(16).hex()+suffix)
        try:
            # Inherit Windows ACL/integrity from the exact authorized work
            # subtree. On POSIX the production stdlib 0700 path is unchanged.
            os.mkdir(candidate)
        except FileExistsError:
            continue
        candidate_chain=_verified_private_temp_path(scratch,identity,candidate,windows_access_denied=os.name=="nt")
        if candidate_chain[:-1]!=parent_chain:
            raise ValueError("Document reader temporary directory parent identity changed")
        return str(candidate)
    raise FileExistsError("Document reader temporary directory name budget exhausted")


@contextmanager
def _worker_temp_scope(work):
    """Bind every default temporary file to the verified disposable worker.

    A frozen AppContainer process may resolve/cache an inaccessible AC/Temp
    even when its launcher supplied TEMP/TMP. Never grant or use that profile
    path; the pre-authorized request workspace is the only writable scope.
    """
    work=Path(work)
    before=require_plain_directory(work)
    if work.resolve()!=Path.cwd().resolve() or work.name!="work":
        raise ValueError("Scratch requires the exact disposable reader work directory")
    work=work.resolve()
    scratch=work/"scratch"
    # On Windows inherit the launcher-authorized private work DACL and low
    # integrity label, rather than replacing them with CPython's 0700 DACL.
    scratch.mkdir(mode=0o777 if os.name=="nt" else 0o700,exist_ok=False)
    identity=require_plain_directory(scratch)
    if scratch.resolve().parent!=work or require_plain_directory(work)!=before:
        raise ValueError("Document reader scratch identity changed")
    keys=("TEMP","TMP","TMPDIR")
    old_env={key:os.environ.get(key) for key in keys}
    old_temp=tempfile.tempdir
    old_mkdtemp=tempfile.mkdtemp
    try:
        # Set the Python cache explicitly as well as the child-process
        # environment. The worker is a single-use, isolated process.
        tempfile.tempdir=str(scratch)
        if os.name=="nt":
            # TemporaryDirectory resolves mkdtemp from this module; preserve
            # its normal lifecycle while using inherited ACLs only here.
            tempfile.mkdtemp=lambda suffix=None,prefix=None,dir=None: _inherited_worker_mkdtemp(scratch,identity,suffix,prefix,dir)
        for key in keys:os.environ[key]=str(scratch)
        yield scratch
    finally:
        tempfile.tempdir=old_temp
        tempfile.mkdtemp=old_mkdtemp
        for key,value in old_env.items():
            if value is None:os.environ.pop(key,None)
            else:os.environ[key]=value
        if require_plain_directory(work)!=before or require_plain_directory(scratch)!=identity:
            raise ValueError("Document reader scratch identity changed")


def worker_main(work):
    work=Path(work)
    require_plain_directory(work)
    work=work.resolve()
    if work!=Path.cwd().resolve() or work.name!="work":return 2
    req,inp=request_from_disk(work)
    _source_process_limits(req["route"])
    with _worker_temp_scope(work):
        return _run_worker_request(work,req,inp)


def _write_pdf_progress(work,req,page,visited,total,phase):
    """Advisory progress only; a page visit is never an accepted page."""
    try:
        payload={"schema":"pdf-visit-progress/v1","nonce":req["nonce"],"source_sha256":req["context"]["source_sha256"],
                 "page":page,"visited":visited,"total":total,"phase":phase}
        (work/"pdf-progress.tmp").write_bytes(encode(payload))
        os.replace(work/"pdf-progress.tmp",work/"pdf-progress.json")
    except OSError:
        pass


def _run_worker_request(work,req,inp):
    context=req["context"]
    if req["route"] in ("image","pdf"):
        from src.engine.extractors import local_ocr
        local_ocr._worker_languages.set(local_ocr.validate_languages(req["ocr_languages"]))
    # Never load application user config or attach a project database.
    spool=None
    if req["route"] in ("dgn","pdf"):
        from src.engine.extractors.pdf_record_spool import PdfRecordSpool
        spool=PdfRecordSpool(work)
        reader_context={**context,req["route"]+"_record_spool":spool}
        if req["route"]=="pdf":
            cas=work/"derivatives";cas.mkdir()
            reader_context.update(db_root=cas,pdf_backend=req["pdf_backend"],on_page_progress=lambda *args:_write_pdf_progress(work,req,*args))
            if (work/"ocr-recovery-in").is_dir() and (work/"ocr-recovery-out").is_dir():
                from src.engine.extractors.pdf_primary_ocr_recovery import WorkerRecovery
                reader_context["primary_ocr_recovery"]=WorkerRecovery(work,req)
    else:reader_context=context
    if req["route"] in ("pdf_operation","raster_operation","workbook_operation","cad_operation","doc_operation","ifc_material_operation","office_picture_operation"):
        reader_context={**context,"operation":req["operation"],"operation_workspace":work}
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
