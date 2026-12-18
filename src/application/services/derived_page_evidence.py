"""Source-bound, non-governing page analysis receipts. No legacy page fallback."""
import hashlib
import json
import uuid
from src.infra.persistence.original_archive import resolve_archive,sha256_file


def _digest(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _source(db, project_id, version, doc_id=None, current=False):
    if not project_id or (getattr(db,"project_id",None) and db.project_id!=project_id):
        raise ValueError("Derived source is outside the mounted project")
    row=db.execute("""SELECT fv.*,fr.project_id FROM file_versions fv JOIN file_registry fr
        ON fr.file_id=fv.file_id WHERE fv.file_version_id=? AND fr.project_id=?""",(version,project_id)).fetchone()
    if not row or not row["archive_relpath"]:
        raise ValueError("Derived source version is missing")
    archive=resolve_archive(db.root_dir,row["sha256"],row["archive_relpath"])
    if not archive.is_file() or sha256_file(archive)!=row["sha256"]:
        raise ValueError("Derived source archive missing or corrupt")
    if current and not db.execute("""SELECT 1 FROM documents WHERE doc_id=? AND project_id=?
        AND abs_path=? AND file_hash=?""",(doc_id,project_id,row["source_path"],row["sha256"])).fetchone():
        raise ValueError("Derived inference source is superseded")
    return dict(row)


def source_pages(db, project_id, doc_id, version):
    source=_source(db,project_id,version,doc_id,current=True)
    rows=db.execute("SELECT page_no,text_content,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(version,)).fetchall()
    if not rows:
        raise ValueError("No exact native page input available")
    # Do not include legacy vision/summary/graph signals from mutable projections.
    return [{"doc_id":doc_id,"page_index":r[0]-1,"py_text":r[1] or "",
             "source_sha256":source["sha256"],"input_sha256":_digest(r[1]),
             "input_quality":(json.loads(r[2] or "{}").get("evidence_quality") or "PARSER_UNCERTIFIED")} for r in rows]


def persist_page(db, *, project_id, doc_id, version, page_no, input_sha256, model_receipt, result, analysis_status):
    source=_source(db,project_id,version,doc_id,current=True)
    row=db.execute("SELECT text_content FROM pdf_pages WHERE file_version_id=? AND page_no=?",(version,page_no)).fetchone()
    if not row or _digest(row[0])!=input_sha256:
        raise ValueError("Derived result does not match the exact page input")
    receipt=dict(model_receipt or {})
    identity=receipt.get("resolved_model") or receipt.get("model_path") or receipt.get("model")
    status="AI_REVIEW_ONLY" if analysis_status=="success" and identity and result.get("summary") else "AI_PARTIAL_HOLD"
    rid=uuid.uuid4().hex
    db.execute("""INSERT INTO derived_page_records(record_id,project_id,doc_id,file_version_id,source_sha256,
              page_no,input_sha256,model_receipt_json,status,result_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
              (rid,project_id,doc_id,version,source["sha256"],page_no,input_sha256,
               json.dumps(receipt,ensure_ascii=False,default=str),status,json.dumps(result,ensure_ascii=False,default=str),db._ts()))
    db.commit()
    return rid


def read_version(db, project_id,version, *, current=False, doc_id=None):
    """Returns only verified records; historical inspection is explicit."""
    try:
        source=_source(db,project_id,version,doc_id,current=current)
    except (ValueError,OSError):
        return []
    rows=db.execute("""SELECT * FROM derived_page_records WHERE project_id=? AND file_version_id=?
        ORDER BY rowid DESC""",(project_id,version)).fetchall()
    output=[]
    seen=set()
    for raw in rows:
        row=dict(raw)
        page_no=row["page_no"]
        if page_no in seen:
            continue
        seen.add(page_no)
        if row["source_sha256"]!=source["sha256"] or (doc_id and row["doc_id"]!=doc_id):
            continue
        page=db.execute("SELECT text_content FROM pdf_pages WHERE file_version_id=? AND page_no=?",(version,page_no)).fetchone()
        if not page or _digest(page[0])!=row["input_sha256"]:
            continue
        row["result"]=json.loads(row.pop("result_json"))
        row["model_receipt"]=json.loads(row.pop("model_receipt_json"))
        output.append(row)
    return sorted(output,key=lambda r:r["page_no"])


def read_current(db, project_id,doc_id=None):
    if not project_id or (getattr(db,"project_id",None) and db.project_id!=project_id):
        return []
    sql="""SELECT DISTINCT r.file_version_id,r.doc_id FROM derived_page_records r JOIN file_versions fv
        ON fv.file_version_id=r.file_version_id JOIN documents d ON d.doc_id=r.doc_id
        AND d.project_id=r.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
        WHERE r.project_id=?"""
    args=[project_id]
    if doc_id:
        sql+=" AND r.doc_id=?"
        args.append(doc_id)
    out=[]
    for version,did in db.execute(sql,tuple(args)).fetchall():
        out.extend(read_version(db,project_id,version,current=True,doc_id=did))
    return out


def inspector_text(db,project_id,version):
    rows=read_version(db,project_id,version)
    if not rows:
        return "AI-generated output not available for this exact version; unbound legacy outputs held; no current-document fallback."
    lines=["AI-generated review only; not certified and not governing engineering answers.",
           "Legacy/unbound vision and summaries are held. Model identity is the recorded preflight, not certification."]
    for row in rows:
        model=row["model_receipt"]
        label=model.get("resolved_model") or model.get("model_path") or model.get("model") or "UNVERIFIED"
        lines.extend([f"Page {row['page_no']} | {row['status']} | Model: {label}",
                      f"Source SHA-256: {row['source_sha256']} | Input SHA-256: {row['input_sha256']}",
                      json.dumps(row["result"],ensure_ascii=False,indent=2)])
    return "\n".join(lines)
