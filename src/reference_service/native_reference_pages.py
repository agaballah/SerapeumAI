"""Bounded exact native PDF reference page indexing; no OCR or semantic inference."""
import hashlib,re

QUALITY="NATIVE_SELECTED_REFERENCE_PAGE"
LOCATOR=re.compile(r"PDF page (\d+), native chars (\d+)-(\d+)\Z")

def selected_pages(value):
    if not isinstance(value,(list,tuple)) or not 1<=len(value)<=20 or any(type(p)!=int or p<1 or p>10000 for p in value) or len(set(value))!=len(value):
        raise ValueError("Choose 1–20 distinct physical PDF pages.")
    return sorted(value)

def _native_page_text(archive,page,backend="pdfium"):
    import pypdfium2
    from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count
    check_source_size(archive)
    if backend=="pypdf":
        from pypdf import PdfReader
        reader=PdfReader(str(archive))
        if not 1<=page<=check_page_count(len(reader.pages)):raise ValueError("Selected physical page unavailable.")
        text=(reader.pages[page-1].extract_text() or "").strip()
        if not text or len(text)>150000:raise ValueError("Reference native page absent or beyond text budget.")
        return text
    if backend!="pdfium":raise ValueError("Invalid native reference backend")
    with pypdfium2.PdfDocument(str(archive)) as doc:
        if not 1<=page<=check_page_count(len(doc)):raise ValueError("Selected physical page unavailable.")
        pg=doc[page-1]
        try:
            tp=pg.get_textpage()
            try:
                if tp.count_chars()>150000:raise ValueError("Reference page text budget exceeded.")
                text=tp.get_text_range().replace("\r\n","\n").strip()
            finally:tp.close()
        finally:pg.close()
    if not text.strip() or len(text)>150000:raise ValueError("Selected reference page lacks bounded native text; review required, no OCR authority.")
    return text

def native_page_text(archive,page,source_sha=None):
    from src.infra.services.document_reader_process import execute_document_review
    from src.infra.persistence.original_archive import sha256_file
    source_sha=source_sha or sha256_file(archive)
    payload,_,_=execute_document_review(archive,source_sha,{"kind":"pdf_reference_text","page":page})
    return payload["text"]


def index_pages(archive,source_sha,pages):
    rows=[];holds=[]
    for page in selected_pages(pages):
        try:text=native_page_text(archive,page,source_sha)
        except (ValueError,RuntimeError,IndexError) as exc:holds.append(f"Physical page {page}: {exc}");continue
        # Full native page as bounded original evidence, not cut semantic clauses.
        rows.append({"path":f"PDF page {page}, native chars 1-{len(text)}","text":text,
                     "meta":{"quality":QUALITY,"source_sha256":source_sha,"page_no":page,
                             "native_text_sha256":hashlib.sha256(text.encode()).hexdigest()}})
    return rows,holds

def verify_indexed_page(archive,path,text,meta):
    m=LOCATOR.fullmatch(path)
    if meta.get("quality")!=QUALITY:
        if m:raise ValueError("Selected native reference page quality receipt missing.")
        return
    if not m or int(m[1])!=meta.get("page_no") or int(m[2])!=1:
        raise ValueError("Native reference page locator differs.")
    actual=native_page_text(archive,int(m[1]),meta.get("source_sha256"))
    if len(actual)!=int(m[3]) or hashlib.sha256(actual.encode()).hexdigest()!=meta.get("native_text_sha256") or actual!=text:
        raise ValueError("Indexed native reference excerpt differs from original physical page.")

# Ordinary reference imports store exact 1-based inclusive character spans.
# All selected-reference consumers must re-bind the indexed text, not merely
# check that an unrelated unchanged archive exists.
SPAN=re.compile(r"(.+), chars ([1-9]\d*)-([1-9]\d*)\Z")
PDF_PAGE=re.compile(r"PDF page ([1-9]\d*)\Z")


def _matches_span(source,start,end,text):
    return 1<=start<=end<=len(source) and source[start-1:end]==text


def verify_indexed_clause(archive,original_name,path,text,meta):
    """Revalidate exact original-backed clauses for all supported reference
    imports. Supplied JSON remains declared/unverified, never certification.
    OCR/mapped-font/corrupt or ambiguous reference wording cannot supply a
    selected professional method merely because the archive hash matches."""
    import json
    from pathlib import Path
    from src.infra.persistence.original_archive import sha256_file
    if not isinstance(meta,dict) or not isinstance(text,str) or not text.strip():
        raise ValueError("Reference clause evidence missing.")
    digest=meta.get("source_sha256");archive=Path(archive)
    if not digest or sha256_file(archive)!=digest:raise ValueError("Reference source archive identity differs.")
    if meta.get("quality")==QUALITY or LOCATOR.fullmatch(path):
        return verify_indexed_page(archive,path,text,meta)
    ext=Path(original_name).suffix.lower()
    if ext==".json":
        from src.workers.document_reader_worker import strict_json
        if meta.get("quality")!="SUPPLIED_UNVERIFIED" or archive.stat().st_size>64*1024*1024:
            raise ValueError("Supplied reference JSON is not an exact declared clause record.")
        document=strict_json(archive.read_bytes())
        if not isinstance(document,dict) or not isinstance(document.get("clauses"),list):
            raise ValueError("Supplied reference JSON has no clause array.")
        norm=lambda s:" ".join(str(s).split()).casefold()
        candidates=[(str(v["path"]).strip(),str(v["text"])) for v in document["clauses"]
                    if isinstance(v,dict) and v.get("path") and v.get("text") and norm(v["path"])==norm(path)]
        if not candidates or len({t.strip() for _,t in candidates})!=1 or (path,text) not in candidates:
            raise ValueError("Supplied indexed clause differs from its exact original locator or has conflicting source rows.")
        return
    match=SPAN.fullmatch(path)
    if not match:raise ValueError("Reference clause lacks a supported exact original locator.")
    label,start,end=match[1],int(match[2]),int(match[3])
    if len(text)!=end-start+1 or end-start+1>1000:raise ValueError("Reference span length differs.")
    quality=meta.get("quality")
    if ext in (".txt",".md") and quality=="NATIVE_LOGICAL":
        from src.engine.extractors.structured_source import MAX_BYTES,decode_source
        if archive.stat().st_size>MAX_BYTES:raise ValueError("Reference text exceeds local reader budget.")
        source,_,_,hold=decode_source(archive.read_bytes(),ext)
        if label=="Logical document text" and not hold and _matches_span(source,start,end,text):return
    elif ext==".pdf" and quality=="NATIVE":
        page=PDF_PAGE.fullmatch(label)
        if page:
            from src.infra.services.document_reader_process import execute_document_review
            # Legacy imports did not retain the backend in clause metadata.
            # Both existing native renderers may witness the exact same source
            # page span; neither OCR nor approximate string matching is used.
            for backend in ("pdfium","pypdf"):
                try:payload,_,_=execute_document_review(archive,digest,{"kind":"pdf_reference_text","page":int(page[1]),"backend":backend})
                except (ValueError,OSError,RuntimeError,ImportError):continue
                if _matches_span(payload["text"],start,end,text):return
    elif ext==".docx" and quality=="NATIVE_LOGICAL":
        candidates=[value for loc,value in _native_docx_records(str(archive),digest) if loc==label]
        if len(candidates)==1 and _matches_span(candidates[0],start,end,text):return
    raise ValueError("Indexed reference wording or locator cannot be reverified as exact native source evidence; inspect and reselect the original.")


from functools import lru_cache
@lru_cache(maxsize=2)
def _native_docx_records(archive,digest):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from shutil import copyfile
    from src.infra.services.document_reader_process import execute_reader
    with TemporaryDirectory(prefix="reference-word-review-") as tmp:
        source=Path(tmp)/"source.docx";copyfile(archive,source)
        result=execute_reader("word",source,{"doc_id":"reference-review","file_version_id":digest,"run_id":"reference-review","source_sha256":digest},include_appenders=False)
    if not result.success:raise ValueError("Reference original Word source unavailable.")
    records=[]
    for r in result.records:
        if r["type"]!="pdf_page":continue
        d=r["data"];meta=d.get("metadata") or {}
        if meta.get("evidence_quality")=="NATIVE_LOGICAL" and meta.get("location"):
            records.append((meta["location"],d["text_content"]))
    if sum(len(v) for _,v in records)>1_000_000:raise ValueError("Reference Word source exceeds bounded review.")
    return tuple(records)
