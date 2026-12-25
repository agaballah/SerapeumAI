"""Bounded exact native PDF reference page indexing; no OCR or semantic inference."""
import hashlib,re

QUALITY="NATIVE_SELECTED_REFERENCE_PAGE"
LOCATOR=re.compile(r"PDF page (\d+), native chars (\d+)-(\d+)\Z")

def selected_pages(value):
    if not isinstance(value,(list,tuple)) or not 1<=len(value)<=20 or any(type(p)!=int or p<1 or p>10000 for p in value) or len(set(value))!=len(value):
        raise ValueError("Choose 1–20 distinct physical PDF pages.")
    return sorted(value)

def _native_page_text(archive,page):
    import pypdfium2
    from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count
    check_source_size(archive)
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
    if not text.strip():raise ValueError("Selected reference page has no native text; review required, no OCR authority.")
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
