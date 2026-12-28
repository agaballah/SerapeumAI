"""Exact-version authored optional-content source review; no visibility result."""
import json,sqlite3
from src.engine.extractors.pdf_optional_content_source import SCHEMA,MAX_BYTES,MAX_GROUPS
from src.engine.extractors.pdf_source_text_operands import OCG_PAINT_OPS,MAX_OCG_MARK_ROWS,MAX_OCG_PAINT_LOCATIONS
from src.engine.extractors.pdfium_vector_evidence import canonical,digest
from src.application.services.pdf_authored_text_review import read_page as read_operands
from src.infra.persistence.original_archive import resolve_archive,sha256_file

def reconstruct(items,manifest,groups):
    """Check all linked chunks and occurrence paths before displaying anything."""
    allowed={op.decode("ascii") for op in OCG_PAINT_OPS}
    text={(tuple(v["scope"]),v["operation_index"],v["operator"]) for v in items if v.get("kind")=="text_show"}
    scopes={tuple(v["scope"]) for v in items if v.get("kind")=="content_scope"}
    marks={};parts={};xobjects=[]
    for row in items:
        kind=row.get("kind")
        if kind not in ("authored_ocg_mark","authored_ocg_paint_chunk","authored_ocg_xobject"):continue
        scope=tuple(row["scope"]);op=row["operation_index"];key=scope,op
        if scope not in scopes or type(op) is not int or op<0:
            raise ValueError("OCG_SOURCE_SCOPE_INVALID")
        if kind=="authored_ocg_mark":
            if key in marks or tuple(row["group"]) not in groups or type(row["end_operation_index"]) is not int or row["end_operation_index"]<=op:
                raise ValueError("OCG_MARK_IDENTITY_INVALID")
            if type(row["paint_count"]) is not int or not 0<=row["paint_count"]<=MAX_OCG_PAINT_LOCATIONS:raise ValueError("OCG_PAINT_COUNT_INVALID")
            marks[key]={k:v for k,v in row.items() if k not in ("record_index","paint_count")};marks[key]["paint_locations"]=[]
        elif kind=="authored_ocg_paint_chunk":
            if key not in marks:raise ValueError("OCG_PAINT_MARK_UNRESOLVED")
            dest=marks[key]["paint_locations"];loc=row["locations"]
            if type(row["offset"]) is not int or row["offset"]!=len(dest) or not isinstance(loc,list) or not 0<len(loc)<=128:
                raise ValueError("OCG_PAINT_CHUNK_SEQUENCE_INVALID")
            for x in loc:
                child=tuple(x["scope"]);index=x["operation_index"];operator=x["operator"]
                if child not in scopes or type(index) is not int or index<0 or operator not in allowed:
                    raise ValueError("OCG_PAINT_SOURCE_LOCATION_INVALID")
                # Same stream or descendant Form occurrence must be inside
                # the publisher-authored marked range, never another invocation.
                if child[:len(scope)]!=scope:raise ValueError("OCG_PAINT_SCOPE_MISMATCH")
                outer=index if child==scope else child[len(scope)]
                if not op<outer<marks[key]["end_operation_index"]:raise ValueError("OCG_PAINT_OUTSIDE_MARK")
                if operator in ("Tj","TJ","'",'"') and (child,index,operator) not in text:raise ValueError("OCG_TEXT_SOURCE_LINK_UNRESOLVED")
                if dest and (*child,index)<=(*dest[-1]["scope"],dest[-1]["operation_index"]):raise ValueError("OCG_PAINT_SEQUENCE_INVALID")
                dest.append(x)
        else:
            if tuple(row["group"]) not in groups:raise ValueError("OCG_XOBJECT_GROUP_UNRESOLVED")
            xobjects.append({k:v for k,v in row.items() if k!="record_index"})
    counts={(tuple(v["scope"]),v["operation_index"]):v["paint_count"] for v in items if v.get("kind")=="authored_ocg_mark"}
    if any(len(v["paint_locations"])!=counts[k] for k,v in marks.items()):raise ValueError("OCG_PAINT_COUNT_MISMATCH")
    if (len(marks)+len(xobjects)>MAX_OCG_MARK_ROWS or len(marks)!=manifest["authored_ocg_mark_count"] or
        len(xobjects)!=manifest["authored_ocg_xobject_count"] or
        sum(len(v["paint_locations"]) for v in marks.values())!=manifest["authored_ocg_paint_locations"] or
        manifest["authored_ocg_paint_locations"]>MAX_OCG_PAINT_LOCATIONS):raise ValueError("OCG_MEMBERSHIP_MANIFEST_MISMATCH")
    return sorted([*marks.values(),*xobjects],key=lambda x:(x["scope"],x["operation_index"],x["kind"]))

def read_page(db,vid,page):
    def hold(reason):return {"status":"HOLD","reason":reason,"use":"SOURCE_REVIEW_ONLY"}
    try:
        if type(page) is not int or page<1:return hold("EXACT_PAGE_REQUIRED")
        source=db.execute("SELECT fv.sha256,fv.archive_relpath,fr.project_id FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fv.file_version_id=?",(vid,)).fetchone()
        if not source or source["project_id"]!=db.project_id:return hold("SOURCE_VERSION_NOT_IN_PROJECT")
        run=db.execute("SELECT run_id,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
        if not run or run["status"] not in ("SUCCESS","PARTIAL"):return hold("LATEST_EXTRACTION_NOT_COMPLETE")
        if not db.execute("SELECT 1 FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page)).fetchone():return hold("EXACT_PAGE_REQUIRED")
        pg=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(vid,)).fetchone()
        m=json.loads(pg[0]).get("pdf_authored_optional_content") if pg else None
        if not isinstance(m,dict) or m.get("schema")!=SCHEMA or m.get("source_sha256")!=source["sha256"] or m.get("run_id")!=run["run_id"]:
            return hold("OCG_SOURCE_NOT_CAPTURED")
        if not source["archive_relpath"] or sha256_file(resolve_archive(db.root_dir,source["sha256"],source["archive_relpath"]))!=source["sha256"]:
            return hold("ARCHIVE_MISSING_OR_CHANGED")
        if m.get("status")=="HOLD":return hold(m.get("reason","OCG_SOURCE_HELD"))
        payload={k:m[k] for k in ("groups","default","alternates")}
        if (len(payload["groups"])>MAX_GROUPS or len(canonical(payload).encode("utf-8"))>MAX_BYTES or digest(payload)!=m.get("content_sha256")):
            return hold("OCG_SOURCE_CONFIGURATION_INTEGRITY_FAILED")
        groups={tuple(g["object"]) for g in payload["groups"]}
        if len(groups)!=len(payload["groups"]):return hold("OCG_SOURCE_GROUP_IDENTITY_INVALID")
        review=read_operands(db,vid,page);rm=review.get("manifest",{})
        if review.get("status") not in ("AUTHORED_TEXT_SOURCE_CAPTURED","PARTIAL_SOURCE_HOLD"):
            return {"status":"PARTIAL_SOURCE_HOLD","holds":[review.get("reason","OCG_SOURCE_OPERANDS_UNAVAILABLE")],"configuration":payload,"records":[],"use":"SOURCE_REVIEW_ONLY"}
        if rm.get("authored_ocg_status") not in ("CAPTURED","PARTIAL_SOURCE_HOLD"):return hold("OCG_MEMBERSHIP_NOT_CAPTURED")
        marks=reconstruct(review["records"],rm,groups)
        holds=list(m.get("holds",[]))+list(rm.get("authored_ocg_holds",[]))
        status="PARTIAL_SOURCE_HOLD" if holds or m["status"]=="PARTIAL_SOURCE_HOLD" or rm["authored_ocg_status"]=="PARTIAL_SOURCE_HOLD" else m["status"]
        return {"status":status,"use":"SOURCE_REVIEW_ONLY","source_sha256":source["sha256"],"page":page,
                "configuration":payload,"records":marks,"holds":holds,"visibility":"NOT_EVALUATED","can_govern_truth":False}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,sqlite3.Error) as exc:
        return hold(str(exc)[:160] or "OCG_SOURCE_UNAVAILABLE")
