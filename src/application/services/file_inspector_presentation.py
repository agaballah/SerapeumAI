from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.infra.dependency_status import DependencyHealthChecker


def _safe_json(value: Any) -> Any:
    if value in (None, ""):
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except Exception:
        return value


def _fmt_ts(value: Any) -> str:
    if value in (None, ""):
        return "Not recorded"
    try:
        return datetime.fromtimestamp(float(value)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(value)


def _trim(text: Any, limit: int = 240) -> str:
    raw = " ".join(str(text or "").split())
    if len(raw) <= limit:
        return raw
    return raw[: limit - 3].rstrip() + "..."




def _looks_like_header(line: str) -> bool:
    raw = " ".join(str(line or "").split())
    if not raw or len(raw) > 90:
        return False
    alpha = [c for c in raw if c.isalpha()]
    if not alpha:
        return False
    if raw.endswith(':'):
        return True
    upper_ratio = sum(1 for c in alpha if c.isupper()) / max(len(alpha), 1)
    return upper_ratio > 0.7 and len(raw.split()) <= 10


def _looks_like_clause_heading(line: str) -> bool:
    raw = " ".join(str(line or "").split())
    if not raw or len(raw) > 140:
        return False
    return bool(re.match(r"^(?:[A-Z]-?\d+|\d+(?:\.\d+)*|[A-Z]\.|[IVX]+\.)\s+", raw))


def _looks_like_table_line(line: str) -> bool:
    raw = str(line or "")
    if '	' in raw:
        return True
    parts = [p.strip() for p in raw.split('  ') if p.strip()]
    return len(parts) >= 3


def _format_table_line(line: str) -> str:
    raw = str(line or '').rstrip()
    if '	' in raw:
        parts = [p.strip() for p in raw.split('	') if p.strip()]
    else:
        parts = [p.strip() for p in raw.split('  ') if p.strip()]
    return ' | '.join(parts) if parts else ' '.join(raw.split())


def _reflow_deterministic_text(text: Any) -> str:
    lines = [ln.rstrip() for ln in str(text or '').splitlines()]
    out: list[str] = []
    paragraph: list[str] = []

    def flush_paragraph():
        nonlocal paragraph
        if paragraph:
            joined = ' '.join(part.strip() for part in paragraph if part.strip())
            if joined:
                out.append(joined)
            paragraph = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            if out and out[-1] != '':
                out.append('')
            continue
        if _looks_like_clause_heading(stripped):
            flush_paragraph()
            if out and out[-1] != '':
                out.append('')
            out.append(f"[Clause] {stripped}")
            continue
        if _looks_like_table_line(line):
            flush_paragraph()
            out.append(f"[Table] {_format_table_line(line)}")
            continue
        if _looks_like_header(stripped):
            flush_paragraph()
            if out and out[-1] != '':
                out.append('')
            out.append(f"[Header] {stripped}")
            continue
            flush_paragraph()
            out.append(f"[Table] {_format_table_line(line)}")
            continue
        paragraph.append(stripped)
    flush_paragraph()
    while out and out[-1] == '':
        out.pop()
    return "\n".join(out).strip()



def _group_blocks_by_page(blocks: List[Dict[str, Any]]) -> Dict[int, List[Dict[str, Any]]]:
    grouped: Dict[int, List[Dict[str, Any]]] = {}
    for block in blocks:
        page_idx = int(block.get('page_index') or 0)
        grouped.setdefault(page_idx, []).append(block)
    return grouped


def _format_structured_blocks(page_blocks: List[Dict[str, Any]]) -> List[str]:
    lines: List[str] = []
    for block in page_blocks:
        heading = ' '.join(str(block.get('heading_title') or '').split()).strip()
        body = _reflow_deterministic_text(block.get('text') or '')
        if heading:
            lines.append(f"[Section] {heading}")
        if body:
            lines.append(body)
        if heading or body:
            lines.append('')
    while lines and lines[-1] == '':
        lines.pop()
    return lines

def _basename(path: str | None) -> str:
    path = str(path or "").replace("/", os.sep).replace("\\", os.sep)
    return os.path.basename(path) or "Unknown file"


def _optional_pdf_metadata(file_path: str | None) -> Dict[str, Any]:
    if not file_path or not os.path.exists(file_path) or not str(file_path).lower().endswith(".pdf"):
        return {}
    for mod in ("pypdf", "PyPDF2"):
        try:
            lib = __import__(mod)
            reader_cls = getattr(lib, "PdfReader", None)
            if not reader_cls:
                continue
            reader = reader_cls(file_path)
            meta = getattr(reader, "metadata", None) or {}
            out = {}
            for src_key, dst_key in {
                "/Producer": "producer",
                "/Creator": "creator",
                "/Author": "author",
                "/Subject": "subject",
                "/Title": "title",
                "/ModDate": "modified",
            }.items():
                if meta.get(src_key):
                    out[dst_key] = str(meta.get(src_key))
            return out
        except Exception:
            continue
    return {}


def _first_nonempty(*values: Any) -> str:
    for value in values:
        if value not in (None, "", [], {}):
            return str(value)
    return ""


class _RowWrap:
    def __init__(self, row: Any):
        self.row = dict(row) if row is not None else {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.row.get(key, default)



def build_file_inspector_payload(db: Any, *, file_id: Optional[str] = None, file_path: Optional[str] = None, file_version_id: Optional[str] = None, page_no: Optional[int] = None) -> Dict[str, str]:
    if file_version_id or getattr(db,"project_id",None):
        row=resolve_inspector_version(db,file_version_id=file_version_id,file_id=file_id,file_path=file_path)
        return build_versioned_inspector_payload(db,row,page_no=page_no)
    file_version = _resolve_file_version(db, file_id=file_id, file_path=file_path)
    document = _resolve_document(db, file_version=file_version, file_path=file_path)
    pages = db.list_pages(document.get("doc_id")) if document.get("doc_id") else []
    runs = _query_rows(db, "SELECT * FROM extraction_runs WHERE file_version_id=? ORDER BY started_at DESC", (file_version.get("file_version_id"),)) if file_version.get("file_version_id") else []
    blocks = _query_rows(db, "SELECT * FROM doc_blocks WHERE doc_id=? ORDER BY page_index, id", (document.get("doc_id"),)) if document.get("doc_id") else []

    source_path = _first_nonempty(file_version.get("source_path"), document.get("abs_path"), file_path)
    title = _basename(source_path)

    return {
        "title": title,
        "consolidated_review": _build_consolidated_review(document, file_version, pages, blocks, runs, source_path),
        "full_metadata": _build_full_metadata(document, file_version, pages, source_path),
        "raw_deterministic_extraction": _build_raw_deterministic(document, file_version, pages, blocks),
        "ai_output_only": _build_ai_output(document, pages),
    }


def _query_one(db: Any, sql: str, params: tuple[Any, ...]) -> Dict[str, Any]:
    try:
        row = db.execute(sql, params).fetchone()
        return dict(row) if row else {}
    except Exception:
        return {}


def _query_rows(db: Any, sql: str, params: tuple[Any, ...]) -> List[Dict[str, Any]]:
    try:
        return [dict(r) for r in db.execute(sql, params).fetchall()]
    except Exception:
        return []


def _resolve_file_version(db: Any, *, file_id: Optional[str], file_path: Optional[str]) -> Dict[str, Any]:
    if file_id:
        row = _query_one(db, "SELECT * FROM file_versions WHERE file_id=? ORDER BY imported_at DESC LIMIT 1", (file_id,))
        if row:
            return row
    if file_path:
        row = _query_one(db, "SELECT * FROM file_versions WHERE source_path=? ORDER BY imported_at DESC LIMIT 1", (file_path,))
        if row:
            return row
        base = _basename(file_path)
        row = _query_one(db, "SELECT * FROM file_versions WHERE source_path LIKE ? ORDER BY imported_at DESC LIMIT 1", (f"%{base}",))
        if row:
            return row
    return {}


def _resolve_document(db: Any, *, file_version: Dict[str, Any], file_path: Optional[str]) -> Dict[str, Any]:
    source_path = _first_nonempty(file_version.get("source_path"), file_path)
    if source_path:
        row = _query_one(db, "SELECT * FROM documents WHERE abs_path=? OR file_name=? OR rel_path=? LIMIT 1", (source_path, source_path, source_path))
        if row:
            return row
        row = _query_one(db, "SELECT * FROM documents WHERE file_name=? LIMIT 1", (_basename(source_path),))
        if row:
            return row
    return {}


def _build_consolidated_review(document: Dict[str, Any], file_version: Dict[str, Any], pages: List[Dict[str, Any]], blocks: List[Dict[str, Any]], runs: List[Dict[str, Any]], source_path: str) -> str:
    py_pages = [p for p in pages if str(p.get("py_text") or "").strip()]
    ocr_pages = [p for p in pages if str(p.get("ocr_text") or "").strip()]
    ai_pages = [p for p in pages if str(p.get("page_summary_short") or p.get("page_summary_detailed") or p.get("vision_general") or p.get("vision_detailed") or "").strip()]
    snippets: List[str] = []
    for page in py_pages[:2] + ocr_pages[:2]:
        page_no = int(page.get("page_index") or 0) + 1
        text = _first_nonempty(page.get("py_text"), page.get("ocr_text"))
        if text:
            snippets.append(f"- Extraction p.{page_no}: {_trim(text, 180)}")
    for page in ai_pages[:2]:
        page_no = int(page.get("page_index") or 0) + 1
        ai_text = _first_nonempty(page.get("page_summary_short"), page.get("page_summary_detailed"), page.get("vision_general"), page.get("vision_detailed"))
        if ai_text:
            snippets.append(f"- AI review p.{page_no}: {_trim(ai_text, 180)}")

    lines = [
        f"File: {_basename(source_path)}",
        f"Document type: {_first_nonempty(document.get('doc_type'), 'general document')}",
        f"Imported: {_fmt_ts(file_version.get('imported_at'))}",
        f"Pages detected: {len(pages)}",
        f"Deterministic extraction coverage: {len(py_pages)} page(s) with direct text, {len(ocr_pages)} page(s) with OCR text",
        f"AI interpretation coverage: {len(ai_pages)} page(s)",
    ]

    # Dependency-aware status
    file_ext = str(file_version.get("file_ext") or "").lower()
    dep_info = DependencyHealthChecker.get_dependency_info_for_extension(file_ext)
    if dep_info and dep_info.get("severity") == "critical":
        prefix = "Required source runtime unavailable for fresh extraction" if runs else "Extraction blocked"
        lines.append(f"⚠  {prefix}: required dependency '{dep_info['dependency']}' is missing.")
        lines.append(f"   Install with: {dep_info['install_command']}")
    elif dep_info:
        lines.append(f"Optional source helper unavailable: {dep_info['dependency']} (affected review scope held).")
    if runs:
        latest = runs[0]
        run_status = latest.get('status', 'UNKNOWN')
        if run_status == 'FAILED':
            lines.append(f"Extraction failed: {run_status}")
        else:
            lines.append(f"Latest extraction run: {run_status} using {latest.get('extractor_id') or latest.get('extractor_name') or 'extractor'}")
    elif not (dep_info and dep_info.get("severity") == "critical"):
        lines.append("Extraction run: pending")
    if blocks:
        lines.append(f"Structured deterministic blocks: {len(blocks)}")
    lines.append("")
    lines.append("Readable review highlights")
    lines.extend(snippets or ["- No readable review highlights recorded yet."])
    return "\n".join(lines)


def _build_full_metadata(document: Dict[str, Any], file_version: Dict[str, Any], pages: List[Dict[str, Any]], source_path: str) -> str:
    doc_meta = _safe_json(document.get("meta_json")) or {}
    pdf_meta = _optional_pdf_metadata(source_path)
    file_stats = {}
    if source_path and os.path.exists(source_path):
        try:
            st = os.stat(source_path)
            file_stats = {
                "size_bytes": st.st_size,
                "modified": _fmt_ts(st.st_mtime),
                "created": _fmt_ts(getattr(st, "st_ctime", None)),
            }
        except Exception:
            file_stats = {}

    combined = {
        "file": {
            "name": _basename(source_path),
            "path": source_path or "Not recorded",
            "extension": file_version.get("file_ext") or document.get("file_ext") or "Not recorded",
            "sha256": file_version.get("sha256") or document.get("file_hash") or "Not recorded",
            **file_stats,
        },
        "document": {
            "doc_id": document.get("doc_id") or "Not recorded",
            "project_id": document.get("project_id") or "Not recorded",
            "doc_type": document.get("doc_type") or "Not recorded",
            "doc_title": document.get("doc_title") or "Not recorded",
        },
        "container_metadata": {
            "producer": pdf_meta.get("producer") or doc_meta.get("producer") or "Not recorded",
            "creator": pdf_meta.get("creator") or doc_meta.get("creator") or "Not recorded",
            "author": pdf_meta.get("author") or doc_meta.get("author") or "Not recorded",
            "software": doc_meta.get("software") or doc_meta.get("software_version") or "Not recorded",
            "title": pdf_meta.get("title") or doc_meta.get("title") or document.get("doc_title") or "Not recorded",
            "subject": pdf_meta.get("subject") or doc_meta.get("subject") or "Not recorded",
        },
        "ingestion": {
            "file_version_id": file_version.get("file_version_id") or "Not recorded",
            "file_id": file_version.get("file_id") or "Not recorded",
            "imported_at": _fmt_ts(file_version.get("imported_at")),
            "pages_detected": len(pages),
        },
        "raw_document_meta_json": doc_meta,
    }
    return json.dumps(combined, indent=2, ensure_ascii=False)


def _build_raw_deterministic(document: Dict[str, Any], file_version: Dict[str, Any], pages: List[Dict[str, Any]], blocks: List[Dict[str, Any]]) -> str:
    file_ext = str(file_version.get("file_ext") or document.get("file_ext") or "").lower()
    lines = [
        "Deterministic / parser extraction only",
        "No AI narrative is included in this tab.",
        "",
    ]
    blocks_by_page = _group_blocks_by_page(blocks)
    for page in pages:
        page_no = int(page.get("page_index") or 0) + 1
        py_text = _reflow_deterministic_text(page.get("py_text") or "")
        ocr_text = _reflow_deterministic_text(page.get("ocr_text") or "")
        page_blocks = blocks_by_page.get(int(page.get("page_index") or 0), [])
        if not py_text and not ocr_text and not page_blocks:
            continue
        lines.append(f"--- PAGE {page_no} ---")
        if page_blocks:
            lines.append("[Structured Sections]")
            lines.extend(_format_structured_blocks(page_blocks[:8]))
            if page_blocks and lines and lines[-1] != '':
                lines.append('')
        if py_text:
            lines.append("[Direct Text]")
            lines.append(py_text)
        if ocr_text:
            lines.append("[OCR / Parser Text]")
            lines.append(ocr_text)
        lines.append("")
    if len(lines) <= 3:
        if file_ext in {'.xlsx', '.xls'}:
            lines.append('No deterministic page text is recorded for this workbook. Structured deterministic spreadsheet extraction is not yet available in this build, so workbook semantics remain limited to stored deterministic metadata only.')
        else:
            lines.append("No deterministic extraction has been recorded yet.")
    return "\n".join(lines)


def _build_ai_output(document: Dict[str, Any], pages: List[Dict[str, Any]]) -> str:
    lines = [
        "AI-generated / non-governing output only",
        "This tab contains AI interpretation and synthesis. It does not represent certified truth by itself.",
        "",
    ]
    for page in pages:
        page_no = int(page.get("page_index") or 0) + 1
        short = str(page.get("page_summary_short") or "").strip()
        detailed = str(page.get("page_summary_detailed") or "").strip()
        vg = str(page.get("vision_general") or "").strip()
        vd = str(page.get("vision_detailed") or "").strip()
        vocr = str(page.get("vision_ocr_text") or "").strip()
        if not any([short, detailed, vg, vd, vocr]):
            continue
        lines.append(f"--- PAGE {page_no} ---")
        if short:
            lines.append(f"[AI Summary] {short}")
        if detailed:
            lines.append(f"[AI Detailed Summary]\n{detailed}")
        if vg:
            lines.append(f"[AI Vision Review]\n{vg}")
        if vd:
            lines.append(f"[AI Detailed Vision]\n{vd}")
        if vocr:
            lines.append(f"[AI OCR Interpretation]\n{vocr}")
        lines.append("")
    if len(lines) <= 3:
        lines.append("No AI-generated outputs have been recorded yet.")
    return "\n".join(lines)

def build_dwg_native_source_payload(db,file_version_id,native_handle):
    """Exact original DWG object selected by original hex handle, never a derivative handle."""
    from src.engine.extractors.dwg_native_source import parse_source_packet, REVISION, MAX_PACKET_BYTES
    from src.infra.persistence.original_archive import resolve_archive,sha256_file
    if not re.fullmatch(r"[0-9a-fA-F]{1,16}",str(native_handle)):raise ValueError("Enter a native DWG hexadecimal handle")
    identity=format(int(str(native_handle),16),"X")
    row=db.execute("SELECT fv.source_path,fv.sha256,fv.archive_relpath,fv.file_version_id,fr.project_id FROM file_versions fv JOIN file_registry fr ON fv.file_id=fr.file_id WHERE fv.file_version_id=?",(file_version_id,)).fetchone()
    if not row or (getattr(db,"project_id",None) and row["project_id"]!=db.project_id) or os.path.splitext(row["source_path"])[1].lower()!=".dwg":raise ValueError("Original DWG source version unavailable")
    verified_inspector_archive(db,dict(row))
    run=db.execute("SELECT run_id,status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(file_version_id,)).fetchone()
    if not run or run["status"] not in ("SUCCESS","PARTIAL"):raise ValueError("Native source review unavailable")
    info=json.loads(run["diagnostics_json"] or "{}");meta=info.get("reader_diagnostics",{})
    if info.get("reader")!="acadrust" or info.get("reader_revision")!=REVISION or info.get("original_sha256")!=row["sha256"] or meta.get("dwg_native_source_status")!="REVIEW_ONLY":raise ValueError("Original native DWG packet unavailable; derivative only or held")
    packet_sha=meta.get("dwg_native_source_packet_sha256");rel=meta.get("dwg_native_source_packet_archive_relpath")
    if not packet_sha or not rel:raise ValueError("Native DWG source packet identity unavailable")
    archive=resolve_archive(db.root_dir,packet_sha,rel)
    if not archive.is_file() or archive.is_symlink() or archive.stat().st_size>MAX_PACKET_BYTES or sha256_file(archive)!=packet_sha:raise ValueError("Native DWG source packet archive failed verification")
    packet=parse_source_packet(archive)
    if packet["status"]!="REVIEW_ONLY":raise ValueError("Native DWG source packet held")
    expected=[x for x in packet["rows"] if x["handle"]==identity]
    if len(expected)!=1:raise ValueError("Native object handle outside qualified source packet")
    source_row=expected[0];kind="dwg_native_"+source_row["entity_kind"].lower()
    def stored(record,kind):
        matches=db.execute("SELECT ordinal,raw_json FROM native_reader_records WHERE file_version_id=? AND run_id=? AND native_or_derivative_id=? AND record_type=? ORDER BY ordinal LIMIT 2",(file_version_id,run["run_id"],record["handle"],kind)).fetchall()
        if len(matches)!=1 or json.loads(matches[0]["raw_json"])!={**record,"source_sha256":row["sha256"],"packet_sha256":packet_sha,"can_govern_quantity":False}:raise ValueError("Native DWG persisted source record differs from archived packet")
        return matches[0]["ordinal"]
    ordinal=stored(source_row,kind);layers=[x for x in packet["layers"] if x["handle"]==source_row["layer_handle"]]
    if len(layers)>1:raise ValueError("Ambiguous native layer reference")
    layer=layers[0] if layers else None
    if layer is not None:stored(layer,"dwg_native_layer")
    return {"status":"NATIVE_DWG_OBJECT_SOURCE_REVIEW_ONLY","file_version_id":file_version_id,"source_sha256":row["sha256"],"source_path":row["source_path"],"run_id":run["run_id"],"packet_sha256":packet_sha,"record_ordinal":ordinal,"original_handle":identity,"native_object":source_row,"native_layer":layer,"quantity_authority":False,"limitations":"Original AC1032 circle/polyline and exact referenced layer only; other native objects, source field completeness and engineering quantities held."}


def build_rvt_element_parameter_payload(db, file_version_id, element_id):
    """Retrieve exact decoded saved parameters, not inferred IFC properties.

    The normal inspector preview limits the raw rows to 200. This lookup
    deliberately does not use that preview, nor search another file version.
    """
    from src.infra.persistence.original_archive import resolve_archive, sha256_file
    if not re.fullmatch(r"[0-9]{1,19}", str(element_id)):
        raise ValueError("Enter a native Revit element ID")
    identity = str(int(element_id))
    row = db.execute(
        "SELECT fv.source_path,fv.sha256,fv.archive_relpath,fv.file_version_id,"
        "fr.project_id FROM file_versions fv JOIN file_registry fr "
        "ON fv.file_id=fr.file_id WHERE fv.file_version_id=?", (file_version_id,)
    ).fetchone()
    if not row or (getattr(db, "project_id", None) and row["project_id"] != db.project_id):
        raise ValueError("Native source version is not in mounted project")
    if os.path.splitext(row["source_path"])[1].lower() not in (".rvt", ".rfa"):
        raise ValueError("This lookup is for original Revit files only")
    verified_inspector_archive(db, dict(row))
    run = db.execute(
        "SELECT run_id,status,diagnostics_json FROM extraction_runs "
        "WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1", (file_version_id,)
    ).fetchone()
    if not run or run["status"] not in ("SUCCESS", "PARTIAL"):
        raise ValueError("No successful native reader extraction for this version")
    info = json.loads(run["diagnostics_json"] or "{}")
    if (info.get("reader") != "rvt-rs" or
            info.get("original_sha256") != row["sha256"] or
            info.get("native_reader_status") != "DERIVATIVE_REVIEW_ONLY"):
        raise ValueError("Native reader source identity unavailable")
    digest = info.get("derivative_sha256")
    relative = info.get("derivative_archive_relpath")
    if not digest or not relative:
        raise ValueError("Native reader derivative identity unavailable")
    derivative = resolve_archive(db.root_dir, digest, relative)
    if not derivative.is_file() or sha256_file(derivative) != digest:
        raise ValueError("Native reader derivative archive failed verification")
    records = db.execute(
        "SELECT ordinal,record_type,raw_json,derivative_sha256 FROM native_reader_records "
        "WHERE file_version_id=? AND run_id=? AND native_or_derivative_id=? "
        "ORDER BY ordinal LIMIT 3", (file_version_id, run["run_id"], identity)
    ).fetchall()
    if len(records) != 1:
        raise ValueError("Native element missing or ambiguous in this extraction")
    rec = records[0]
    raw = json.loads(rec["raw_json"])
    if (rec["derivative_sha256"] != digest or str(raw.get("id")) != identity
            or raw.get("class_name") != rec["record_type"]):
        raise ValueError("Native element record identity mismatch")
    params = raw.get("parameters")
    if not isinstance(params, list) or len(params) > 5000 or any(not isinstance(p, dict) for p in params):
        raise ValueError("Saved parameter evidence unavailable or exceeds review budget")
    return {"status": "NATIVE_DECODED_PARAMETER_REVIEW_ONLY",
            "file_version_id": file_version_id, "source_sha256": row["sha256"],
            "source_path": row["source_path"], "run_id": run["run_id"],
            "derivative_sha256": digest, "reader_revision": info.get("reader_revision"),
            "revit_year": info.get("reader_diagnostics", {}).get("revit_year"),
            "native_element_id": identity, "element_class": rec["record_type"],
            "record_ordinal": rec["ordinal"], "parameter_count": len(params),
            "parameters": params,
            "limitations": "Decoded saved fields only; unnamed IDs are not inferred; no completeness, quantity or fact approval."}


def build_native_reader_payload(db, file_version_id):
    """Exact source-version review only; no ordinary CAD/IFC or model evidence."""
    row=db.execute("SELECT fv.source_path,fv.sha256,fv.archive_relpath,fv.file_version_id,fr.project_id FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fv.file_version_id=?",(file_version_id,)).fetchone()
    if not row or (getattr(db,"project_id",None) and row["project_id"]!=db.project_id):
        raise ValueError("Native source version is not in mounted project")
    run=db.execute("SELECT run_id,status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(file_version_id,)).fetchone()
    info=json.loads(run["diagnostics_json"] or "{}") if run else {}
    records=[]
    if run:
        for r in db.execute("SELECT native_or_derivative_id,record_type,raw_json FROM native_reader_records WHERE run_id=? AND file_version_id=? ORDER BY ordinal LIMIT 200",(run["run_id"],file_version_id)).fetchall():
            records.append({"id":r[0],"type":r[1],"raw":json.loads(r[2])})
    header="Native file review only - no certified takeoff"
    summary="\n".join([header,"Source: "+str(row["source_path"]),"Version: "+str(row["file_version_id"]),"Original SHA-256: "+str(row["sha256"]),
             "Reader status: "+str(info.get("native_reader_status",run["status"] if run else "PENDING")),
             "Derivative SHA-256: "+str(info.get("derivative_sha256","not available")),
             "Coverage: "+"; ".join(info.get("coverage_holds",[])), "Raw records: "+str(info.get("raw_record_count",0))])
    text_layout=info.get("source_text_layout_status_counts")
    if text_layout:
        summary+="\nNative DGN source text layout: "+json.dumps(text_layout,ensure_ascii=False)+". Font IDs and raw payload/source style fields only; glyph mapping and effective display not certified."
    source_meta_types={"rvt_native_basic_file_info","rvt_native_project_information"}
    records=[r for r in records if r["type"] not in source_meta_types]
    metadata_archive_ok=False
    if run and run["status"] in ("SUCCESS","PARTIAL") and any(info.get("reader_diagnostics",{}).get(k) for k in ("basic_file_info_summary","project_information_summary")):
        try:
            verified_inspector_archive(db,dict(row))
            metadata_archive_ok=True
        except (ValueError,OSError):
            summary+="\nNative project metadata HOLD: archived original failed verification."
    for key,kind,caption in (("basic_file_info_summary","rvt_native_basic_file_info","Original saved Revit file metadata"),
                             ("project_information_summary","rvt_native_project_information","Original embedded Revit Project Information")):
        if metadata_archive_ok and run and info.get("reader_diagnostics",{}).get(key):
            match=db.execute("SELECT raw_json FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=?",(file_version_id,run["run_id"],kind)).fetchone()
            if match:
                source_meta=json.loads(match[0])
                if source_meta.get("source_sha256")==row["sha256"]:
                    summary+="\n"+caption+": source review only; original stream SHA-256 "+source_meta["stream_sha256"]
                    records.insert(0,{"type":kind,"id":source_meta["stream_name"],"raw":source_meta})
                else:
                    summary+="\n"+caption+": HOLD, source identity mismatch."
    family=info.get("reader_diagnostics",{}).get("family_catalogue_summary")
    if family:
        summary+=f"\nNative family catalogue: {family.get('family_title')}; declared variations {family.get('declared_variation_count')}. Source catalogue only, not installed quantity."
    inv=info.get("reader_diagnostics",{}).get("element_inventory_summary")
    if inv:
        summary+=f"\nNative internal element table: {inv.get('row_count')} records; {inv.get('source_field_status')}. These are not physical model quantities."
    if run and family:
        f=db.execute("SELECT raw_json FROM native_reader_records WHERE run_id=? AND file_version_id=? AND record_type='rvt_native_family_catalogue'",(run["run_id"],file_version_id)).fetchone()
        if f:
            catalogue=json.loads(f[0])
            records.insert(0,{"type":"rvt_native_family_catalogue","id":"PartAtom","raw":catalogue})
    if run and info.get("reader")=="acadrust" and run["status"] in ("SUCCESS","PARTIAL"):
        # Explicit source-note review is not limited to the 200-record raw
        # preview. Native DWG handles remain derivative identifiers.
        try:
            from src.infra.persistence.original_archive import resolve_archive,sha256_file
            if info.get("original_sha256")!=row["sha256"]:
                raise ValueError("Source identity mismatch")
            verified_inspector_archive(db,dict(row))
            digest=info.get("derivative_sha256")
            derivative=resolve_archive(db.root_dir,digest,info.get("derivative_archive_relpath"))
            if not derivative.is_file() or sha256_file(derivative)!=digest:
                raise ValueError("Derivative archive failed verification")
            note_rows=db.execute("SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='dxf_multileader' ORDER BY ordinal LIMIT 201",(file_version_id,run["run_id"])).fetchall()
            notes=[]
            for r in note_rows[:200]:
                raw=json.loads(r["raw_json"])
                if r["derivative_sha256"]!=digest or str(raw.get("handle"))!=r["native_or_derivative_id"]:
                    raise ValueError("Derivative note record identity mismatch")
                if raw.get("multileader_note_status")!="LITERAL_TEXT_REVIEW_ONLY":
                    continue
                note=raw["multileader_note"]
                notes.append({"derivative_handle":r["native_or_derivative_id"],
                              "layout":raw.get("layout"),"layer":raw.get("layer"),
                              "raw_text":note["raw_text"],"plain_text":note["plain_text"]})
            if notes:
                summary+="\nSaved multileader notes (derivative review only; not verified leader targets):"
                preview="\n".join(f'{n["derivative_handle"]} | {n["layer"]} | {n["plain_text"]}' for n in notes)
                summary+="\n"+preview[:32000]
                if len(preview)>32000:
                    summary+="\nNote text preview shortened; full raw values retained."
            if len(note_rows)>200:
                summary+="\nNote review preview capped at 200; full records retained."
        except (ValueError,OSError,KeyError,TypeError):
            summary+="\nMultileader note review HOLD: source/derivative evidence unavailable."
    return {"title":_basename(row["source_path"]), "consolidated_review":summary,
            "full_metadata":json.dumps({"source":dict(row),"reader":info},indent=2,ensure_ascii=False),
            "raw_deterministic_extraction":header+"\nFirst 200 records; full raw records preserved in project database.\n"+json.dumps(records,indent=2,ensure_ascii=False),
            "ai_output_only":"Native derivative is not an AI or certified evidence source."}


# Production inspector: the immutable version registry, not the latest document
# basename or mutable source file, is authoritative.
def resolve_inspector_version(db, *, file_version_id=None, file_id=None, file_path=None):
    project=getattr(db,"project_id",None)
    sql="""SELECT fv.*,fr.project_id AS registry_project_id FROM file_versions fv
            JOIN file_registry fr ON fr.file_id=fv.file_id WHERE 1=1"""
    params=[]
    if not any((file_version_id,file_id,file_path)):
        raise ValueError("No exact source identity supplied")
    for field,value in (("file_version_id",file_version_id),("file_id",file_id),("source_path",file_path)):
        if value is not None:
            sql+=f" AND fv.{field}=?"
            params.append(value)
    if project:
        sql+=" AND fr.project_id=?"
        params.append(project)
    sql+=" ORDER BY fv.imported_at DESC, fv.rowid DESC LIMIT 1"
    row=db.execute(sql,tuple(params)).fetchone()
    if row is None:
        raise ValueError("Exact source/version is unavailable in this workspace; no fallback")
    return dict(row)

def verified_inspector_archive(db,row):
    from src.infra.persistence.original_archive import resolve_archive,sha256_file
    if not row.get("archive_relpath"):
        raise ValueError("Original archive path not recorded")
    archive=resolve_archive(db.root_dir,row["sha256"],row["archive_relpath"])
    if not archive.is_file() or sha256_file(archive)!=row["sha256"]:
        raise ValueError("Archived original missing or failed SHA-256 verification")
    return archive

def resolve_intake_inspector_source(db,project_id,project_root,inventory,source_path,observed_sha):
    """Open the exact current mounted intake row, never "latest basename".

    A held/failed read may have an immutable archived original; an unsafe,
    pending or changed live file must not silently open an older version.
    """
    from pathlib import Path
    from src.application.services.project_intake import authorized_source
    from src.infra.persistence.original_archive import sha256_file
    if not db or db.project_id!=project_id or not project_root or Path(db.root_dir).parent.resolve()!=Path(project_root).resolve():
        raise ValueError("Project changed. Reopen the intake list for this project.")
    if not isinstance(source_path,str) or not isinstance(observed_sha,str) or not re.fullmatch(r"[0-9a-f]{64}",observed_sha):
        raise ValueError("This source has no captured current version to inspect. Check its intake status.")
    if not isinstance(inventory,dict) or inventory.get(source_path)!=observed_sha:
        raise ValueError("File selection changed. Select its current intake row again.")
    live=authorized_source(project_root,source_path)
    if sha256_file(live)!=observed_sha:
        raise ValueError("Source changed since intake. Sync Project before opening this current source.")
    rows=db.execute("""SELECT v.file_version_id FROM file_versions v JOIN file_registry f ON f.file_id=v.file_id
        JOIN documents d ON d.project_id=f.project_id AND d.abs_path=v.source_path AND d.file_hash=v.sha256
        WHERE f.project_id=? AND v.source_path=? AND v.sha256=? LIMIT 2""",(project_id,source_path,observed_sha)).fetchall()
    if len(rows)!=1:raise ValueError("The current version is not captured or is ambiguous. Wait for intake or review the file status.")
    row=resolve_inspector_version(db,file_path=source_path,file_version_id=rows[0][0])
    verified_inspector_archive(db,row)
    return row


class ArchivedPdfPageUnavailable(ValueError):
    pass


def render_archived_pdf_page(db, row, page_no, *, backend="pymupdf", zoom=1, with_frame=False,cancel=None):
    """Render one exact archived PDF page, never the current live source."""
    archive=verified_inspector_archive(db,row)
    if type(page_no) is not int or page_no < 1:
        raise ArchivedPdfPageUnavailable(f"Page {page_no} unavailable.")
    if type(zoom) not in (float, int) or not 1 <= zoom <= 3:
        raise ValueError("Archived PDF preview zoom must be between 1 and 3.")
    from src.infra.services.document_reader_process import execute_document_review,ReviewOperationError
    from PIL import Image
    try:
        payload,pixels,raw=execute_document_review(archive,row["sha256"],{"kind":"pdf_render","page":page_no,
            "backend":backend,"zoom":zoom,"with_frame":with_frame,"review":False},cancel=cancel)
    except ReviewOperationError as exc:
        if exc.status=="PAGE_UNAVAILABLE":raise ArchivedPdfPageUnavailable(str(exc)) from exc
        raise
    image=Image.frombytes("RGB",(pixels["width"],pixels["height"]),raw)
    if with_frame:return image,payload["count"],payload["frame"]
    return image,payload["count"]


def recover_archived_pdf_region(db, *, file_version_id, page_no, rectangle):
    """Read a bounded stroke region without changing the partial page record."""
    from src.engine.extractors.pdf_stroke_region import can_recover_region
    if not getattr(db,"project_id",None) or not file_version_id or type(page_no) is not int or page_no<1:
        return {"status":"HOLD","reason":"EXACT_PROJECT_VERSION_PAGE_REQUIRED"}
    try:
        version=resolve_inspector_version(db,file_version_id=file_version_id)
        if str(version.get("file_ext","")).lower().lstrip(".")!="pdf":
            return {"status":"HOLD","reason":"SOURCE_NOT_PDF"}
        row=_query_one(db,"SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                      (file_version_id,page_no))
        if not row or not can_recover_region(_safe_json(row["metadata_json"]) or {}):
            return {"status":"HOLD","reason":"NO_BUDGET_LIMITED_NATIVE_PAGE"}
        from src.infra.persistence.original_archive import resolve_archive
        if not version.get("archive_relpath"):
            return {"status":"HOLD","reason":"ARCHIVED_ORIGINAL_MISSING"}
        path=resolve_archive(db.root_dir,version["sha256"],version["archive_relpath"])
        from src.infra.persistence.original_archive import sha256_file
        if sha256_file(path)!=version["sha256"]:return {"status":"HOLD","reason":"ARCHIVED_BYTES_CHANGED"}
        from src.infra.services.document_reader_process import execute_document_review
        result,_,_=execute_document_review(path,version["sha256"],{"kind":"pdf_region","page":page_no,"rectangle":list(rectangle)},timeout=25)
        if result["status"]=="REGION_STROKES_CAPTURED":
            result.update(file_version_id=file_version_id,project_id=version["registry_project_id"])
        return result
    except (OSError,ValueError,TypeError,KeyError):
        return {"status":"HOLD","reason":"SOURCE_OR_REGION_UNAVAILABLE"}


def measure_archived_pdf_line(db, *, file_version_id, page_no, **selection):
    """Read only the exact verified archived PDF; never resolve a live revision."""
    from src.engine.extractors.pdf_written_anchor import MAX_WORDS, measure_from_page, scaling_restriction
    if not getattr(db,"project_id",None) or not file_version_id or type(page_no) is not int or page_no<1:
        return {"status":"HOLD","reason":"EXACT_PROJECT_VERSION_PAGE_REQUIRED"}
    try:
        version=resolve_inspector_version(db,file_version_id=file_version_id)
        if str(version.get("file_ext","")).lower().lstrip(".")!="pdf":
            return {"status":"HOLD","reason":"SOURCE_NOT_PDF"}
        archive=verified_inspector_archive(db,version)
        row=_query_one(db,"SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                       (file_version_id,page_no))
        if not row:
            return {"status":"HOLD","reason":"EXACT_PAGE_NOT_AVAILABLE"}
        meta=_safe_json(row["metadata_json"])
        if not isinstance(meta,dict):
            return {"status":"HOLD","reason":"EXACT_PAGE_NOT_AVAILABLE"}
        if meta.get("pdfium_raw_vector_manifest") is not None:
            from src.application.services.pdfium_measurement_evidence import build_review_metadata
            from src.engine.extractors.pdf_written_anchor import Hold
            try:
                meta=build_review_metadata(db,file_version_id,page_no)
                expected_manifest=selection.pop("expected_vector_manifest",None)
                if expected_manifest!=meta["native_vector_evidence"]["source_manifest_sha256"]:
                    return {"status":"HOLD","reason":"VECTOR_SELECTION_SOURCE_CHANGED"}
            except Hold as exc:
                return {"status":"HOLD","reason":str(exc),**getattr(exc,"evidence",{})}
        frame=meta.get("pdf_written_anchor_evidence")
        if meta.get("native_vector_evidence",{}).get("coordinate_frame")=="pymupdf_unrotated_page_points":
            from src.application.services.pdf_scale_policy import require_scale_policy,ScalePolicyHold
            try:
                require_scale_policy(db,version,archive,page_no,backend="pymupdf")
            except ScalePolicyHold as exc:
                return {"status":"HOLD","reason":str(exc),**exc.evidence}
        if isinstance(frame,dict) and frame.get("status")=="CAPTURED" and "scaling_restriction" not in frame:
            # Backups made before the restriction was stored can still be used.
            # Check the exact archived text instead of requiring re-import.
            try:
                from src.infra.services.document_reader_process import execute_document_review
                notice,_,_=execute_document_review(archive,version["sha256"],{"kind":"pdf_words","page":page_no})
                frame["scaling_restriction"]=notice["scaling_restriction"]
            except (ImportError, OSError, ValueError, IndexError, RuntimeError):
                return {"status":"HOLD","reason":"ARCHIVED_SCALE_NOTICE_UNVERIFIED"}
        result=measure_from_page(meta,
                                 source_sha=version["sha256"],page_no=page_no,**selection)
        if result["status"]=="REVIEW_ONLY":
            result["file_version_id"]=file_version_id
            result["project_id"]=version["registry_project_id"]
        return result
    except (OSError,ValueError,TypeError,KeyError):
        return {"status":"HOLD","reason":"SOURCE_OR_SELECTION_UNAVAILABLE"}


def build_versioned_inspector_payload(db,version,page_no=None):
    vid=version["file_version_id"]
    source=version["source_path"]
    title=_basename(source)
    ext=str(version.get("file_ext") or "").lower()
    scope=version["registry_project_id"]
    # All deterministic raw evidence is indexed against the version.
    document=_query_one(db,"SELECT * FROM documents WHERE project_id=? AND abs_path=? AND file_hash=? LIMIT 1",(scope,source,version["sha256"]))
    quality="CURRENT_REGISTERED" if document else "HISTORICAL_OR_NOT_CURRENT"
    run=_query_one(db,"SELECT * FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,))
    info=_safe_json(run.get("diagnostics_json")) or {}
    if not isinstance(info,dict):
        info={"unparsed_diagnostics":info}
    try:
        archive=verified_inspector_archive(db,version)
        archive_status="VERIFIED_SHA256"
    except Exception as exc:
        archive=None
        archive_status="HOLD: "+str(exc)
    summaries=[f"File: {title}",f"Source: {source}",f"Version: {vid}",f"Project: {scope}",
               f"Source status: {quality}",f"Original SHA-256: {version['sha256']}",
               f"Archive: {archive_status}",f"Extraction: {run.get('status','PENDING')}",
               "Parser evidence is not a certified engineering conclusion."]
    if quality=="CURRENT_REGISTERED" and archive is not None and run.get("status") in ("SUCCESS","PARTIAL"):
        from src.application.services.source_recovery import read_current_coverage
        try:
            cov=read_current_coverage(db,vid);contract=cov.get("current_capability_contract") or cov.get("capability_contract")
            summaries.append("Recorded source capability assessment: "+cov["status"]+"; current observed scope below, no independent accuracy.")
            if contract:
                for c in contract["capabilities"]:
                    count=(f" ({c['observed']}/{c['expected']})" if type(c['expected']) is int else f" ({c['observed']} observed)" if type(c['observed']) is int else "")
                    summaries.append(f"  {c['required_authored_information']}: {c['state']}{count}")
                summaries.append("Eligible raw recovery skills: "+(", ".join(contract["eligible_approved_skills"]) or "none established; explicit holds remain"))
                routing=cov.get("recovery_routing",{})
                summaries.append("Current approved native recovery: "+(", ".join(routing.get("current_automatic_literal_skills",[])) or "none established"))
                summaries.append("Current eligible review-only recovery: "+(", ".join(routing.get("eligible_review_only_skills",[])) or "none established"))
                if routing.get("primary_reader_retry_eligible"):summaries.append("Primary reader requalification available (not a model skill).")
                for scope in routing.get("scope_dispositions",[]):
                    summaries.append(f"  Recovery scope {scope['scope']}: {scope['disposition']}")
        except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:
            summaries.append("Current source capability assessment HOLD: "+str(exc)[:160])
    for key in ("coverage_holds","ocr_holds","ocr_unverified_pages","unsupported_format","native_reader_status","schedule_status","scope_suggestion","storage_scope","scope_decision"):
        if info.get(key):
            summaries.append(f"{key}: "+json.dumps(info[key],ensure_ascii=False))
    tables=("pdf_pages","register_rows","ifc_projects","ifc_spatial_structure","ifc_elements",
            "p6_projects","p6_activities","p6_relations","p6_raw_rows","p6_calendars",
            "cad_drawings","cad_entities","cad_layers","cad_blocks")
    counts={}
    raw=["Exact-version deterministic / parser evidence only.",
         "No AI output, no live-file fallback. Preview limited to first 100 records per table.",""]
    location=None
    if ext in (".dgn","dgn") and info.get("v7_reference_source_status_counts"):
        from src.application.services.dgn_reference_source_review import read_references
        refs=read_references(db,version,run,archive,info)
        raw.append(f"Verified V7 source reference attachments: {len(refs['records'])}; {refs['status']}; external geometry not opened.")
        summaries.append("External V7 attachment geometry remains unresolved; source references are not a complete drawing.")
        if refs["status"]=="HOLD":
            raw.append("HOLD: "+refs["reason"])
        else:
            raw.append(_trim(json.dumps(refs["records"][:50],ensure_ascii=False),16000))
    gltf=info.get("gltf_source")
    if ext in (".glb",".gltf") and isinstance(gltf,dict):
        from src.engine.extractors.gltf_source import RECORD_TYPE
        actual=_query_one(db,"SELECT COUNT(*) AS n FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=?",(vid,run.get("run_id"),RECORD_TYPE)).get("n",0)
        summaries.append("Original glTF scene inventory: "+json.dumps(gltf.get("scene_counts",{}),ensure_ascii=False)+"; geometry accessor review only, no BIM or certified quantity.")
        summaries.append(f"Decoded embedded position accessors: {gltf.get('decoded_position_accessors',0)}/{gltf.get('native_position_accessors',0)}; external resources never opened.")
        if archive is None or gltf.get("source_sha256")!=version["sha256"] or actual!=gltf.get("source_record_count"):
            raw.append("HOLD: glTF source original or record-set identity/count differs.")
        else:
            counts[RECORD_TYPE]=actual
            raw.append(f"--- Original glTF authored scene: {actual} records; first 100 review locations ---")
            for entry in _query_rows(db,"SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=? ORDER BY ordinal LIMIT 100",(vid,run['run_id'],RECORD_TYPE)):
                data=_safe_json(entry['raw_json']) or {}
                if entry['derivative_sha256']!=version['sha256'] or data.get('source_sha256')!=version['sha256']:
                    raw.append('HOLD: glTF original source identity differs.');continue
                raw.append(_trim(json.dumps(data,ensure_ascii=False),12000))
    literal_info=info.get("structured_literal_source")
    if literal_info and literal_info.get("status")=="SOURCE_RECORDS_RETAINED":
        if archive is None or literal_info.get("source_sha256")!=version["sha256"]:
            summaries.append("Literal source records HOLD: original source identity unavailable.")
        else:
            from src.engine.extractors.structured_source import canonical,RECORD_TYPE
            import hashlib
            count=_query_one(db,"SELECT COUNT(*) AS n FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=?",(vid,run["run_id"],RECORD_TYPE)).get("n",0)
            summaries.append("Literal source records: "+str(literal_info.get("items",0))+" in "+str(count)+" chunks; raw values and logical locations only.")
            if count!=literal_info.get("chunks"):
                raw.append("HOLD: literal source chunk count mismatch.")
            else:
                for entry in _query_rows(db,"SELECT ordinal,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type=? ORDER BY ordinal LIMIT 5",(vid,run["run_id"],RECORD_TYPE)):
                    data=_safe_json(entry["raw_json"]) or {}
                    if data.get("source_sha256")!=version["sha256"] or data.get("chunk")!=entry["ordinal"] or hashlib.sha256(canonical(data).encode("utf-8")).hexdigest()!=entry["derivative_sha256"]:
                        raw.append("HOLD: literal source chunk digest mismatch.")
                        continue
                    raw.append(_trim(json.dumps(data,ensure_ascii=False),16000))
    note_info=info.get("excel_note_source")
    if note_info and (note_info.get("declared_parts") or note_info.get("held_parts")):
        from src.application.services.excel_note_source_review import read_notes
        checked=read_notes(db,version,run,archive,info)
        summaries.append("Original Excel authored notes: "+str(note_info.get("note_count",0))+"; "+checked["status"]+"; source review only.")
        raw.append(f"Verified authored Excel cell notes: {len(checked['records'])}; {checked['status']}; not approved facts.")
        if checked["status"]=="HOLD":raw.append("HOLD: "+checked["reason"])
        else:
            raw.append(_trim(json.dumps(checked["records"][:100],ensure_ascii=False),25000))
            if checked.get("held_parts"):raw.append("HOLD: "+json.dumps(checked["held_parts"],ensure_ascii=False))
    definition_info=info.get("workbook_native_definitions")
    if isinstance(definition_info,dict):
        summaries.append("Original workbook source definitions: "+str(definition_info.get("counts",{}))+"; "+str(definition_info.get("status"))+"; authored formula descriptors, not computed values.")
        raw.append("Select this source and request Review workbook definition source, or Review workbook formula source on sheet \"Sheet name\" cell A1. Shared follower expressions are derived, not authored.")
    picture_info=info.get("office_picture_source")
    recovered_picture_scope=(ext in (".docx",".pptx",".xlsx",".xlsm","docx","pptx","xlsx","xlsm") and quality=="CURRENT_REGISTERED" and archive is not None and db.execute("SELECT 1 FROM source_recovery_receipts WHERE file_version_id=? AND extraction_run_id=? AND status='OFFICE_RAW_PICTURE_MANIFEST' LIMIT 1",(vid,run.get("run_id"))).fetchone())
    if recovered_picture_scope or (isinstance(picture_info,dict) and (picture_info.get("declared_media") or picture_info.get("hold_count"))):
        from src.application.services.office_picture_source_review import read_pictures
        checked=read_pictures(db,version,run,archive,info)
        summaries.append("Original Office picture/media custody: "+checked["status"]+"; source review only, no visual interpretation.")
        if checked["status"]=="HOLD":raw.append("HOLD: "+checked["reason"])
        else:
            counts["office_picture_source"]=len(checked["records"])
            for record in checked["records"][:100]:
                if record.get("kind")=="PICTURE":
                    from src.application.services.embedded_raster_review import review_key
                    raw.append("Embedded picture review key: "+review_key(version["sha256"],record["id"])+"; select this exact file and request Review embedded image <key> with OCR.")
                raw.append(_trim(json.dumps(record,ensure_ascii=False),10000))
            raw.append("Exact archived source bytes; preview capped to first 100 source records. No visual interpretation.")
            if checked.get("held_parts"):raw.append("HOLD: "+_trim(json.dumps(checked["held_parts"],ensure_ascii=False),10000))
    chart_info=info.get("office_chart_source")
    if chart_info and chart_info.get("declared_parts"):
        summaries.append("Original Office chart source: "+json.dumps(chart_info,ensure_ascii=False))
        if archive is not None and run.get("run_id"):
            count=_query_one(db,"SELECT COUNT(*) AS n FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='office_chart_source'",(vid,run["run_id"])).get("n",0)
            counts["office_chart_source"]=count
            for item in _query_rows(db,"SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='office_chart_source' ORDER BY ordinal LIMIT 20",(vid,run["run_id"])):
                record=_safe_json(item["raw_json"]) or {}
                if item["derivative_sha256"]!=version["sha256"] or record.get("source_sha256")!=version["sha256"]:
                    raw.append("HOLD: chart source identity mismatch.")
                    continue
                raw.append(f"--- {item['native_or_derivative_id']} | original saved chart source, review only ---")
                raw.append(json.dumps({k:v for k,v in record.items() if k!="nodes"},ensure_ascii=False))
                preview=[n for n in record.get("nodes",[]) if n.get("text") and n["text"].strip()][:100]
                raw.append(_trim(json.dumps(preview,ensure_ascii=False),10000))
                raw.append("Preview only; full original XML source retained in project archive and records.")
    pptx_native=info.get("pptx_native_source")
    if isinstance(pptx_native,dict):
        from src.application.services.pptx_native_source_review import read_native_presentation
        checked=read_native_presentation(db,version,run,archive,info)
        summaries.append("Original PPTX components: "+checked["status"]+"; authored slide/layout/notes structures only, no rendered interpretation.")
        if checked["status"]=="HOLD":raw.append("HOLD: "+checked["reason"])
        else:
            counts["pptx_native_source"]=len(checked["records"])
            for r in checked["records"]:
                if r["kind"]=="SLIDE_ORDER":
                    raw.append(_trim(json.dumps(r,ensure_ascii=False),18000))
                elif r["kind"]=="COMPONENT" and r.get("role")=="SLIDE":
                    raw.append(_trim(json.dumps({k:v for k,v in r.items() if k!="nodes"},ensure_ascii=False),10000))
            raw.append("Exact component trees and source relationship records retained; complete source review is not rendered slide reconstruction.")
            if checked.get("held_parts"):raw.append("HOLD: "+_trim(json.dumps(checked["held_parts"],ensure_ascii=False),10000))
    numbering=info.get("word_numbering_source")
    if isinstance(numbering,dict):
        from src.application.services.word_numbering_source_review import read_numbering
        checked=read_numbering(db,version,run,archive,info)
        summaries.append("Original Word numbering: "+checked["status"]+"; direct authored controls only, displayed numbering not resolved.")
        if checked["status"]=="HOLD":raw.append("HOLD: "+checked["reason"])
        else:
            counts["word_numbering_source"]=len(checked["records"])
            # Show explicit controls first, never imply displayed clause numbers.
            explicit=[x for x in checked["records"] if x.get("direct_link",{}).get("status") not in (None,"NO_DIRECT_NUMBERING_CONTROL")]
            for record in explicit[:100]:
                raw.append(_trim(json.dumps(record,ensure_ascii=False),10000))
            raw.append("Exact native definitions and all authored paragraph control paths retained; displayed numbering and inherited styles not interpreted.")
            if checked.get("held_parts"):raw.append("HOLD: "+_trim(json.dumps(checked["held_parts"],ensure_ascii=False),10000))
    word_review=info.get("word_review_source")
    if word_review and (word_review.get("records") or word_review.get("held_parts")):
        summaries.append("Original Word notes/comments/revisions/textboxes: "+json.dumps(word_review,ensure_ascii=False))
        if archive is not None and run.get("run_id"):
            count=_query_one(db,"SELECT COUNT(*) AS n FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='word_review_source'",(vid,run["run_id"])).get("n",0)
            counts["word_review_source"]=count
            for item in _query_rows(db,"SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='word_review_source' ORDER BY ordinal LIMIT 100",(vid,run["run_id"])):
                record=_safe_json(item["raw_json"]) or {}
                if item["derivative_sha256"]!=version["sha256"] or record.get("source_sha256")!=version["sha256"]:
                    raw.append("HOLD: Word review source identity mismatch.")
                    continue
                raw.append(f"--- {item['native_or_derivative_id']} | source review only, not governing revision ---")
                raw.append(_trim(json.dumps(record,ensure_ascii=False),10000))
    if ext==".doc" and info.get("native_doc_field_status"):
        summaries.append("Original DOC field cache: "+str(info["native_doc_field_status"])+"; saved historical display only, never the current date.")
        if archive is not None and run.get("run_id") and info["native_doc_field_status"]=="NATIVE_DOC_FIELD_CACHE_REVIEW_ONLY":
            total=_query_one(db,"SELECT COUNT(*) AS n FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='legacy_doc_field_cache'",(vid,run["run_id"])).get("n",0)
            counts["legacy_doc_field_cache"]=total
            entries=_query_rows(db,"SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='legacy_doc_field_cache' ORDER BY ordinal LIMIT 100",(vid,run["run_id"]))
            raw.append("Original DOC field instructions and saved result, with source byte locations:")
            for item in entries:
                record=_safe_json(item["raw_json"]) or {}
                if item["derivative_sha256"]!=version["sha256"] or record.get("source_sha256")!=version["sha256"]:
                    raw.append("HOLD: field cache source identity mismatch.")
                    continue
                raw.extend([f"--- {item['native_or_derivative_id']} | historical cache only ---",
                            json.dumps(record,indent=2,ensure_ascii=False),""])
    if ext==".doc" and info.get("native_doc_header_story_status"):
        summaries.append("Original DOC header/footer stories: "+str(info["native_doc_header_story_status"])+
                         "; logical section slots only, no inferred printed page or dynamic field values.")
        if archive is not None and run.get("run_id") and info["native_doc_header_story_status"]=="NATIVE_DOC_HEADER_STORY_REVIEW_ONLY":
            total=_query_one(db,"SELECT COUNT(*) AS n FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='legacy_doc_header_story'",(vid,run["run_id"])).get("n",0)
            counts["legacy_doc_header_story"]=total
            entries=_query_rows(db,"SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='legacy_doc_header_story' ORDER BY ordinal LIMIT 100",(vid,run["run_id"]))
            raw.append("Original DOC header/footer source story boundaries and raw control fields:")
            for item in entries:
                record=_safe_json(item["raw_json"]) or {}
                if item["derivative_sha256"]!=version["sha256"] or record.get("source_sha256")!=version["sha256"]:
                    raw.append("HOLD: header story source identity mismatch.")
                    continue
                raw.extend([f"--- {item['native_or_derivative_id']} | section {record.get('section_ordinal')} / {record.get('slot')} ---",
                            json.dumps(record,indent=2,ensure_ascii=False),""])
    if ext==".doc" and info.get("native_doc_main_story_status"):
        summaries.append("Original DOC main story: "+str(info["native_doc_main_story_status"])+
                         "; authored logical text and controls, not printed pages, verified table topology or governing facts.")
        if archive is not None and run.get("run_id") and info["native_doc_main_story_status"]=="NATIVE_DOC_MAIN_STORY_REVIEW_ONLY":
            total=_query_one(db,"SELECT COUNT(*) AS n FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='legacy_doc_main_story'",(vid,run["run_id"])).get("n",0)
            counts["legacy_doc_main_story"]=total
            entries=_query_rows(db,"SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='legacy_doc_main_story' ORDER BY ordinal LIMIT 100",(vid,run["run_id"]))
            raw.append("Original DOC main story native text segments and exact byte offsets (bounded preview; full evidence retained):")
            for item in entries:
                record=_safe_json(item["raw_json"]) or {}
                if item["derivative_sha256"]!=version["sha256"] or record.get("source_sha256")!=version["sha256"]:
                    raw.append("HOLD: main story source identity mismatch.")
                    continue
                raw.extend([f"--- {item['native_or_derivative_id']} | review only ---",_trim(json.dumps(record,ensure_ascii=False),10000),""])
    if info.get("legacy_ppt_source"):
        ppt=info["legacy_ppt_source"]
        summaries.append(f"Original binary PPT: {ppt.get('active_slide_count',0)} logical slide references; {ppt.get('atom_count',0)} authored text atoms. Rendering, layout and masters/notes applicability held.")
        entries=_query_rows(db,"SELECT native_or_derivative_id,raw_json,derivative_sha256 FROM native_reader_records WHERE file_version_id=? AND run_id=? AND record_type='legacy_ppt_text_atom' ORDER BY ordinal LIMIT 100",(vid,run["run_id"]))
        raw.append("Original binary PPT physical text atoms with source offsets, active/historical role (review only):")
        for item in entries:
            rec=_safe_json(item["raw_json"]) or {}
            if item["derivative_sha256"]!=version["sha256"] or rec.get("source_sha256")!=version["sha256"]:
                raw.append("HOLD: presentation atom source identity mismatch.");continue
            raw.extend([f"--- {item['native_or_derivative_id']} | {rec.get('role')} ---",_trim(json.dumps(rec,ensure_ascii=False),10000),""])
    if info.get("pdf_embedded_3d_receipts"):
        for rec in info["pdf_embedded_3d_receipts"]:
            summaries.append("Embedded 3D evidence: "+json.dumps(rec,ensure_ascii=False))
        # Mesh payloads can be large; preserve the full archive and database,
        # but preview only bounded model nodes and counts in the Inspector.
        for kind in ("pdf_3d_model_node","pdf_3d_tessellation"):
            count=_query_one(db,"SELECT COUNT(*) AS n FROM native_reader_records WHERE file_version_id=? AND record_type=?",(vid,kind)).get("n",0)
            counts[kind]=count
        preview=_query_rows(db,"SELECT native_or_derivative_id,raw_json FROM native_reader_records WHERE file_version_id=? AND record_type='pdf_3d_model_node' ORDER BY ordinal LIMIT 10",(vid,))
        for item in preview:
            raw.extend([f"--- {item['native_or_derivative_id']} | 3D review-only ---",_trim(item["raw_json"],1200),""])
    if scope=="GLOBAL" and info.get("standard_id"):
        standard=_query_one(db,"SELECT * FROM standards WHERE id=?",(info["standard_id"],))
        authority=_safe_json(standard.get("meta")) or {}
        if authority.get("file_version_id")==vid and authority.get("source_sha256")==version["sha256"]:
            summaries.extend([f"Reference {key}: {authority.get(key,'UNKNOWN')}" for key in
                ("code","edition","region","publisher","source_type","authority_status")])
            summaries.append("Reference candidate: extracted wording is review-only; project edition selection is separate.")
            rows=_query_rows(db,"SELECT path,text,meta FROM clauses WHERE standard_id=? ORDER BY path LIMIT 100",(standard["id"],))
            total=_query_one(db,"SELECT COUNT(*) AS n FROM clauses WHERE standard_id=?",(standard["id"],)).get("n",0)
            counts["reference_clauses"]=total
            for row in rows:
                provenance=_safe_json(row["meta"]) or {}
                if provenance.get("source_sha256")!=version["sha256"]:
                    raw.append(f"--- {row['path']} | HOLD: unbound clause ---")
                    continue
                raw.extend([f"--- {row['path']} | {provenance.get('quality','UNCLASSIFIED')} ---",row["text"],""])
        else:
            summaries.append("Reference identity HOLD: no exact source-bound authority record.")
    # A compact source-locator index precedes verbose records. IDs and long
    # JSON fields otherwise push engineering names outside the visible viewport.
    index=["Source record index (preview only):"]
    for table in tables:
        if not _query_one(db,"SELECT name FROM sqlite_master WHERE type='table' AND name=?",(table,)):
            continue
        cnt=_query_one(db,f"SELECT COUNT(*) AS n FROM {table} WHERE file_version_id=?",(vid,)).get("n",0)
        if not cnt:
            continue
        counts[table]=cnt
        if table=="pdf_pages":
            if page_no is not None:
                if not isinstance(page_no,int) or page_no<1:
                    raise ValueError("Invalid cited page")
                records=_query_rows(db,"SELECT * FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page_no))
                if not records:
                    raise ValueError("Cited page unavailable in exact source version")
            else:
                records=_query_rows(db,"SELECT * FROM pdf_pages WHERE file_version_id=? ORDER BY page_no LIMIT 100",(vid,))
            for row in records:
                meta=_safe_json(row["metadata_json"]) or {}
                if not isinstance(meta,dict): meta={"raw_metadata":meta}
                label=meta.get("location") or f"Page {row['page_no']}"
                glyphs=meta.get("pdfium_raw_text_manifest")
                if isinstance(glyphs,dict):
                    raw.append(f"Native PDF located characters: {glyphs.get('characters',0)}; "
                               f"{glyphs.get('status','HOLD')}; generated whitespace and mapping flags retained, review only.")
                    if page_no is not None:
                        from src.application.services.pdfium_raw_text_review import read_page as read_text_page
                        checked=read_text_page(db,vid,row["page_no"])
                        if checked["status"]=="NATIVE_TEXT_CAPTURED":
                            raw.append(f"Verified {len(checked['characters'])} native character observations; first 100 shown.")
                            raw.append(_trim(json.dumps(checked["characters"][:100],ensure_ascii=False),16000))
                        else:
                            raw.append("HOLD: "+checked.get("reason","Native character source unavailable"))
                operands=meta.get("pdf_authored_text_operand_manifest")
                if isinstance(operands,dict):
                    raw.append(f"Authored PDF text-show operations: {operands.get('text_show_operations',0)}; "
                               f"{operands.get('status','HOLD')}; original encoded operands, separate from normalized glyphs.")
                    if page_no is not None:
                        from src.application.services.pdf_authored_text_review import read_page as read_operands,declared_identity_h_text,embedded_cmap_candidates
                        checked=read_operands(db,vid,row["page_no"])
                        if checked["status"] in ("AUTHORED_TEXT_SOURCE_CAPTURED","PARTIAL_SOURCE_HOLD"):
                            raw.append(f"Verified {len(checked['records'])} authored source observations; first 50 shown.")
                            raw.append(_trim(json.dumps(checked["records"][:50],ensure_ascii=False),16000))
                            if "authored_clip_status" in checked["manifest"]:
                                cm=checked["manifest"]
                                raw.append(f"Authored clip paths: {cm['authored_clip_count']}; Form bounding boxes: {cm['authored_form_bbox_count']}; {cm['authored_clip_status']}. Source operands only, not inferred visible extent.")
                                raw.append(_trim(json.dumps([v for v in checked["records"] if v["kind"] in ("authored_clip","authored_form_bbox")][:20],ensure_ascii=False),12000))
                            else:
                                raw.append("Authored clip position and Form bounds not captured by this extraction version.")
                            literal=declared_identity_h_text(checked)
                            if literal["status"]=="DECLARED_SOURCE_MAP_REVIEW_ONLY":
                                raw.append(f"Explicit Identity-H source map: {literal['mapped_codes']}/{literal['identity_h_codes']} mapped codes; "
                                           "original map values only, not display or reading order.")
                                raw.append(_trim(json.dumps(literal["rows"][:50],ensure_ascii=False),16000))
                            candidate=embedded_cmap_candidates(checked)
                            if candidate.get("status")=="EMBEDDED_FONT_CANDIDATE_REVIEW_ONLY" and (candidate.get("codes") or candidate.get("holds")):
                                raw.append(f"Missing Unicode-map font evidence: {candidate['unique_candidate_codes']}/{candidate['codes']} unique embedded glyph candidates; {candidate['ambiguous_codes']} ambiguous, {candidate['unmapped_codes']} unmapped. Original bytes retained; verify visible source. No automatic approval.")
                                raw.append(_trim(json.dumps(candidate["rows"][:50],ensure_ascii=False),16000))
                        else:
                            raw.append("HOLD: "+checked.get("reason","Authored operands unavailable"))
                layers=meta.get("pdf_authored_optional_content")
                if isinstance(layers,dict) and layers.get("status")!="NOT_DECLARED":
                    raw.append(f"Authored PDF drawing layers: {len(layers.get('groups',[]))} source groups; {layers.get('status','HOLD')}. "
                               "Default configuration is source metadata; effective visibility not evaluated.")
                    meta={**meta,"pdf_authored_optional_content":{k:v for k,v in layers.items() if k not in ("groups","default","alternates")}}
                if page_no is not None:
                    from src.application.services.pdf_optional_content_review import read_page as read_layer_source
                    lr=read_layer_source(db,vid,row["page_no"])
                    if lr.get("records") or lr.get("holds"):
                        raw.append(f"Verified authored drawing layer locations: {len(lr.get('records',[]))} marked ranges/XObject references; "
                                   f"{lr['status']}; source only, not rendered visibility.")
                        raw.append(_trim(json.dumps({"groups":lr.get("configuration",{}).get("groups",[])[:30],
                            "records":[{**v,"paint_locations":v.get("paint_locations",[])[:20]} for v in lr.get("records",[])[:30]],"holds":lr.get("holds",[])},ensure_ascii=False),16000))
                tagged=meta.get("pdf_authored_table_source")
                if isinstance(tagged,dict):
                    raw.append(f"Authored PDF table tags: {tagged.get('record_count',0)}; {tagged.get('status','HOLD')}. "
                               "Publisher-declared structure only, not inferred grid or cell meaning.")
                    meta={**meta,"pdf_authored_table_source":{k:v for k,v in tagged.items() if k!="records"}}
                if page_no is not None:
                    from src.application.services.pdf_tagged_table_review import read_page as read_tagged_tables
                    tagged_review=read_tagged_tables(db,vid,row["page_no"])
                    if tagged_review.get("records") or tagged_review.get("holds"):
                        raw.append(f"Verified authored table/source content: {len(tagged_review.get('records',[]))} hierarchy records and "
                                   f"{len(tagged_review.get('marks',[]))} marked-content occurrences; {tagged_review['status']}; review only.")
                        raw.append(_trim(json.dumps({"records":tagged_review.get("records",[])[:30],"marks":tagged_review.get("marks",[])[:30],"holds":tagged_review.get("holds",[])},ensure_ascii=False),16000))
                viewports=meta.get("pdf_viewport_evidence")
                if isinstance(viewports,dict):
                    from src.application.services.pdf_viewport_source_review import read_viewport_source
                    checked=read_viewport_source(archive,version["sha256"],viewports)
                    raw.append(f"Verified authored PDF view declarations: {len(checked['records'])}/{checked.get('declared_count','unknown')}; {checked['status']}; literal source only, no physical scale certification.")
                    if checked["status"]=="HOLD":raw.append("HOLD: "+checked["reason"])
                    else:
                        raw.append(_trim(json.dumps({"records":checked['records'][:100],"holds":checked.get("holds",[])},ensure_ascii=False),64000))
                    viewports={**viewports,"authored_viewport_source":{k:v for k,v in viewports.get("authored_viewport_source",{}).items() if k!="records"}}
                    meta={**meta,"pdf_viewport_evidence":viewports}
                    for view in viewports.get("viewports", []):
                        name=_trim(view.get("name") or f"View {view.get('viewport_index')}",80)
                        ratio=_trim(view.get("declared_ratio") or "not supplied",60)
                        raw.append(f"PDF view {name}: declared scale {ratio}; "
                                   f"{view.get('status','HOLD')} ({view.get('reason','unverified')}).")
                vector=meta.get("native_vector_evidence")
                if isinstance(vector,dict):
                    paths=vector.get("paths",[])
                    raw.append(f"PDF drawing geometry: {vector.get('status','UNKNOWN')}; "
                               f"{len(paths)} stored paths; page points; scale unverified; review only.")
                    meta={**meta,"native_vector_evidence":{**vector,"paths":paths[:12],
                          "inspector_preview_paths":min(len(paths),12)}}

                pdfium_manifest=meta.get("pdfium_raw_vector_manifest")
                if isinstance(pdfium_manifest,dict):
                    if page_no is not None:
                        from src.application.services.pdfium_raw_vector_review import read_page
                        checked=read_page(db,vid,row["page_no"])
                        if checked["status"]=="RAW_VECTOR_CAPTURED":
                            n=checked["manifest"]["counts"]["paths"]
                            raw.append(f"PDFium raw drawing geometry: {n} path occurrences verified from stored source chunks; no scale or quantity; review only.")
                        else:
                            raw.append(f"PDFium raw drawing geometry HOLD: {checked.get('reason','unavailable')}.")
                    else:
                        raw.append(f"PDFium raw geometry: stored manifest {pdfium_manifest.get('status','UNKNOWN')}; select exact page to verify. Review only.")

                drawing_markers=meta.get("pdf_drawing_markers")
                if isinstance(drawing_markers,dict):
                    markers=drawing_markers.get("markers",[])
                    raw.append(f"PDF drawing labels: {len(markers)} located native observations; {drawing_markers.get('status','HOLD')}. View identity and scale assignment require review.")
                    for marker in markers[:12]:
                        raw.append(f"  {marker['kind']}: {_trim(marker['literal'],80)}")
                    meta={**meta,"pdf_drawing_markers":{**drawing_markers,"markers":markers[:12],"inspector_preview_only":len(markers)>12}}

                anchors=meta.get("pdf_written_anchor_evidence")
                if isinstance(anchors,dict):
                    labels=anchors.get("labels", [])
                    raw.append(f"PDF written dimension candidates: {len(labels)} native; "
                               f"{anchors.get('status','HOLD')}; selection and review required.")
                    meta={**meta,"pdf_written_anchor_evidence":{**anchors,"labels":labels[:12],
                          "inspector_preview_labels":min(len(labels),12)}}

                widget_fields=meta.get("pdf_widget_source_fields")
                if isinstance(widget_fields,list) and widget_fields:
                    filled=sum(w.get("value_status")=="SOURCE_VALUE_PRESENT_UNVERIFIED" for w in widget_fields)
                    captured=sum(w.get("evidence_status")=="FORM_FIELD_REVIEW_ONLY" for w in widget_fields)
                    raw.append(f"Native PDF fields: {captured}/{len(widget_fields)} captured; {filled} explicit source values. "
                               "Missing values remain unknown. Appearance and actions are not evaluated.")
                markup_fields=meta.get("pdf_markup_source_fields")
                if isinstance(markup_fields,list) and markup_fields:
                    complete=sum(w.get("evidence_status")=="NATIVE_MARKUP_SOURCE_REVIEW_ONLY" for w in markup_fields)
                    raw.append(f"Native PDF markup: {complete}/{len(markup_fields)} scoped source records; "
                               "PDF user-space only, no calibrated measurement or action execution.")
                    meta={**meta,"pdf_markup_source_fields":markup_fields[:20],
                          "markup_preview_only":len(markup_fields)>20}
                font_mapping=meta.get("native_font_mapping_evidence")
                if isinstance(font_mapping,dict):
                    candidates=font_mapping.get("rows",[])
                    raw.append(f"Native PDF text HOLD: {font_mapping.get('numeric_conflict_count','unresolved')} numeric glyph conflicts between declared Unicode and the embedded font. Original text retained; inspect the visible page. No automatic fact or dimension approval.")
                    meta={**meta,"native_font_mapping_evidence":{**font_mapping,"rows":candidates[:12],"inspector_preview_only":len(candidates)>12,"stored_operand_count":len(candidates)}}
                ocr_candidates=meta.get("ocr_candidates")
                if isinstance(ocr_candidates,dict):
                    passes=ocr_candidates.get("passes",[])
                    total=sum(len(p.get("words",[])) for p in passes)
                    raw.append(f"Supplemental OCR: {total} unverified word observations across {len(passes)} passes. "
                               "May disagree with the primary OCR; not facts or measured dimensions.")
                    for candidate in passes:
                        numeric=candidate if candidate.get("strategy")=="SOURCE_NUMERIC_GLYPH_TABLE" else candidate.get("numeric_glyph_table_review")
                        if isinstance(numeric,dict):
                            rows=numeric.get("rows",[])
                            raw.append(f"Numeric glyph review: {len(rows)} source regions with separate script hypotheses; no truth selected.")
                            numeric.update(rows=rows[:12],stored_region_count=len(rows),inspector_preview_only=len(rows)>12)
                    meta={**meta,"ocr_candidates":{**ocr_candidates,
                          "passes":[{**p,"word_count":len(p.get("words",[])),
                                     "words":p.get("words",[])[:12]} for p in passes],
                          "inspector_preview_only":True}}
                if page_no is not None: location=label
                raw.extend([f"--- {label} | {meta.get('evidence_quality','UNCLASSIFIED')} ---",
                            str(row["text_content"] or ""),json.dumps(meta,indent=2,ensure_ascii=False),""])
        else:
            order="sheet_name,row_index" if table=="register_rows" else "rowid"
            records=_query_rows(db,f"SELECT * FROM {table} WHERE file_version_id=? ORDER BY {order} LIMIT 100",(vid,))
            raw.append(f"--- {table}: {cnt} stored, {len(records)} displayed ---")
            for i,row in enumerate(records,1):
                for k in list(row):
                    if k.endswith("_json"): row[k]=_safe_json(row[k])
                # Show identifying source fields without inventing or
                # substituting any source value. Full record follows below.
                labels=[f"{key}={row[key]}" for key in
                          ("name","entity_type","task_name","task_code","activity_name","activity_id",
                           "layer","layer_name","handle","block_name","code","sheet_name","row_index","record_type")
                          if row.get(key) not in (None,"")]
                if table=="register_rows":
                    for key in ("data_json","row_data_json","raw_json"):
                        fields=row.get(key)
                        if isinstance(fields,dict):
                            # Brief preview of stored scalar values, full data
                            # incl. formulas and metadata below.
                            labels.extend(f"{k}={str(v)[:96]}" for k,v in list(fields.items())[:6]
                                          if isinstance(v,(str,int,float)) and v!="")
                if labels:
                    index.append(f"{table} #{i}: "+" | ".join(labels))
                raw.append(f"--- {table} record {i} ---")
                raw.append(json.dumps(row,indent=2,ensure_ascii=False,default=str))
    if len(index)>1:
        raw=raw[:3]+index+["","Full source records:"]+raw[3:]
    if page_no is not None and location is None:
        raise ValueError("Cited page unavailable in exact source version")
    summaries.append("Stored coverage: "+json.dumps(counts))
    if location:
        summaries.append("Cited location: "+location)
    if not counts:
        raw.append("No deterministic records available. See extraction and coverage status.")
    # Only the explicitly bound derived lane may be presented as exact-version AI.
    from src.application.services.derived_page_evidence import inspector_text
    ai=inspector_text(db,scope,vid) if scope!="GLOBAL" else "AI-generated output not available for this exact version; no current-document fallback."
    return {"title":title,"consolidated_review":"\n".join(summaries),
          "full_metadata":json.dumps({"source":version,"archive_status":archive_status,"coverage":counts,"run":run,"diagnostics":info},indent=2,ensure_ascii=False,default=str),
          "raw_deterministic_extraction":"\n".join(raw),"ai_output_only":ai,
          "archive_path":str(archive) if archive else None,"file_version_id":vid}
