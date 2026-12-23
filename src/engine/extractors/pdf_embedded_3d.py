"""Bounded source-bound embedded PRC evidence; no annotation action executes.

The independent CLI is optional and is not distributed by this module. The
existing PDFium/text/vector paths remain unchanged; extracted 3D meshes and
product attributes are review-only, never quantity approval.
"""
from __future__ import annotations
import hashlib,json,math,os,subprocess,sys,tempfile,time,zlib
from pathlib import Path
from src.infra.persistence.original_archive import capture_original

MAX_STREAM=32*1024*1024
MAX_JSON=192*1024*1024
MAX_RECORD=4*1024*1024
MAX_RECORDS=15000
MAX_TOTAL_RECORD_BYTES=160*1024*1024
TIMEOUT=90

def helper_for():
    root=Path(os.environ.get("SERAPEUM_APP_ROOT") or (Path(sys.executable).parent if getattr(sys,"frozen",False) else Path(__file__).resolve().parents[3]))
    base=root/"native_readers"/"prc"
    path=base/("nano_prc_json_export.exe" if os.name=="nt" else "nano_prc_json_export")
    return path.resolve() if path.is_file() and path.resolve().is_relative_to(base.resolve()) else None

def _bytes(stream):
    raw=getattr(stream,"_data",None)
    if not isinstance(raw,bytes) or len(raw)>MAX_STREAM:
        raise ValueError("Embedded 3D stream has unavailable or oversized encoded data")
    filters=stream.get("/Filter")
    if not filters:return raw
    if str(filters)!="/FlateDecode" or stream.get("/DecodeParms"):
        raise ValueError("Embedded 3D stream filter not qualified")
    dec=zlib.decompressobj()
    data=dec.decompress(raw,MAX_STREAM+1)
    if len(data)>MAX_STREAM or dec.unconsumed_tail or dec.unused_data or not dec.eof:
        raise ValueError("Embedded 3D decoded data exceeds limit or is malformed")
    return data

def _json(data):
    value=json.dumps(data,ensure_ascii=False,separators=(",",":"),allow_nan=False)
    if len(value.encode("utf-8"))>MAX_RECORD:raise ValueError("3D record exceeds size limit")
    return value

def _run(helper,source,target,max_output):
    start=time.monotonic()
    from src.infra.services.reader_process_environment import reader_environment
    proc=subprocess.Popen([str(helper),source.name,target.name],cwd=source.parent,env=reader_environment(helper,source.parent),stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        while proc.poll() is None:
            if time.monotonic()-start>TIMEOUT:raise RuntimeError("3D reader timeout")
            if target.exists() and target.stat().st_size>max_output:raise RuntimeError("3D reader output exceeds byte budget")
            time.sleep(.1)
        if proc.returncode or not target.is_file() or target.is_symlink() or target.stat().st_size>max_output:
            raise RuntimeError("3D reader failed or returned oversized output")
    finally:
        if proc.poll() is None:proc.kill();proc.wait(timeout=10)

def capture_annotation(annotation,page,index,context):
    summary={"page":page,"annotation_index":index,"status":"HOLD","quantity_status":"REVIEW_ONLY_NO_CERTIFIED_TAKEOFF"}
    records=[]
    try:
        value=annotation.get("/3DD")
        if not value:raise ValueError("Missing embedded 3D stream")
        stream=value.get_object()
        kind=str(stream.get("/Subtype"))
        summary["stream_subtype"]=kind
        raw=_bytes(stream)
        if kind not in ("/PRC","/U3D"):raise ValueError("Unsupported embedded 3D subtype")
        magic=b"PRC" if kind=="/PRC" else b"U3D"
        if not raw.startswith(magic):raise ValueError("Embedded stream signature mismatch")
        digest=hashlib.sha256(raw).hexdigest()
        summary.update({"stream_sha256":digest,"stream_bytes":len(raw),"source_sha256":context.get("source_sha256")})
        # Standalone extractors may inspect the stream but cannot invent an archive link.
        if not context.get("run_id") or not context.get("db_root"):
            summary["reason"]="Standalone stream inspection only"
            return summary,records
        with tempfile.TemporaryDirectory(prefix="serapeum-pdf3d-") as tmp:
            tmp=Path(tmp);source=tmp/("source."+kind[1:].lower());source.write_bytes(raw)
            stream_sha,rel,_,_=capture_original(source,context["db_root"])
            assert stream_sha==digest
            summary.update({"stream_archive_relpath":rel,"status":"RAW_STREAM_ARCHIVED"})
            helper=helper_for()
            if kind!="/PRC" or not helper:
                summary["reason"]="Independent local 3D decoder unavailable for this subtype"
                return summary,records
            target=tmp/"decoded.json"
            budget=min(MAX_JSON,int(context.get("3d_decode_budget",MAX_JSON)))
            if budget<1024:raise RuntimeError("Document 3D decode budget exhausted")
            _run(helper,source,target,budget)
            if hashlib.sha256(source.read_bytes()).hexdigest()!=digest:raise ValueError("3D decoder modified its input")
            output_sha,outrel,size,_=capture_original(target,context["db_root"])
            summary.update({"decoder":"nanoPRC-json-export","decoded_sha256":output_sha,
                            "decoded_archive_relpath":outrel,"decoded_bytes":size})
            import ijson  # optional streaming JSON parser, required only for this reader
            total=0;node_count=0;tessellation_count=0;mesh_count=0;wire_count=0;vertex_count=0;triangle_count=0
            def append(kind0,key,data):
                nonlocal total
                encoded=_json({"page":page,"annotation_index":index,"source_sha256":context["source_sha256"],
                               "stream_sha256":digest,"data":data})
                total+=len(encoded.encode("utf-8"))
                if len(records)>=MAX_RECORDS or total>MAX_TOTAL_RECORD_BYTES:raise ValueError("3D decoded evidence exceeds record budget")
                records.append({"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":0,
                    "native_or_derivative_id":f"pdf3d:{page}:{index}:{key}","record_type":kind0,
                    "raw":encoded,"derivative_sha256":output_sha},
                    "provenance":{"page":page,"method":"embedded_3d_review_only"}})
            with target.open("rb") as f:
                tree=next(ijson.items(f,"model_tree",use_float=True))
            stack=[(tree,None)]
            while stack:
                node,parent=stack.pop()
                if not isinstance(node,dict):raise ValueError("3D model node is not an object")
                i=node_count;node_count+=1
                kids=node.get("children",[])
                if not isinstance(kids,list):raise ValueError("Invalid model-tree children")
                append("pdf_3d_model_node",f"node:{i}",{"node_index":i,"parent_index":parent,
                      **{k:v for k,v in node.items() if k!="children"}})
                stack.extend((t,i) for t in reversed(kids))
            with target.open("rb") as f:
                for mesh in ijson.items(f,"tessellations.item",use_float=True):
                    verts=mesh.get("vertices",[])
                    for v in verts:
                        pos=v.get("position",[])
                        if len(pos)!=3 or any(not isinstance(a,(int,float)) or not math.isfinite(a) for a in pos):
                            raise ValueError("Invalid 3D mesh position")
                    for prim in mesh.get("primitives",[]):
                        ids=prim.get("indices",[])
                        if any(type(i) is not int or i<0 or i>=len(verts) for i in ids):raise ValueError("3D mesh index out of range")
                        if prim.get("type")=="triangles":
                            if len(ids)%3:raise ValueError("Unexpected triangle index count")
                            triangle_count+=len(ids)//3
                    vertex_count+=len(verts)
                    if mesh.get("type")=="3D_Wire":wire_count+=1
                    elif any(p.get("type")=="triangles" for p in mesh.get("primitives",[])):mesh_count+=1
                    append("pdf_3d_tessellation",f"tessellation:{tessellation_count}",mesh);tessellation_count+=1
            if not node_count or not tessellation_count:raise RuntimeError("3D reader returned no model tree or tessellations")
            summary.update({"status":"DECODED_REVIEW_ONLY","node_count":node_count,"tessellation_count":tessellation_count,"mesh_count":mesh_count,"wire_tessellation_count":wire_count,
                            "vertex_count":vertex_count,"triangle_count":triangle_count,
                            "reason":"Embedded representation only; no independent geometry or quantity certification"})
            return summary,records
    except Exception as exc:
        summary["status"]="HOLD"
        summary["reason"]=str(exc)[:300]
        return summary,[]
