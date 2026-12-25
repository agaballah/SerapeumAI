"""Exact archived drawing-set scale permission check, before geometry use.

Known prohibitions take priority over incomplete/complex pages. A missing
native policy page never grants scale permission; no OCR or model is used.
"""
import json
from pypdf import PdfReader

from src.engine.extractors.pdf_written_anchor import NO_SCALING, NO_SCALE, Hold
from src.infra.persistence.original_archive import sha256_file


class ScalePolicyHold(Hold):
    def __init__(self, reason, *, source_page=None, literal=None):
        super().__init__(reason)
        self.evidence = ({"source_restriction_page":source_page,
                          "source_restriction_literal":literal} if source_page is not None else {})


def scan_native_scale_policy(archive,source_sha,selected_page,*,backend):
    """Raise before measurement when a source-set restriction is present.

    Earlier unknown raster pages are recorded but never mask a subsequently
    verified prohibition. Text extraction comes from the exact archived PDF.
    """
    from src.engine.extractors.pdf_resource_limits import check_source_size
    check_source_size(archive)
    reader=PdfReader(archive)
    if not 1<=selected_page<=len(reader.pages)<=1000:
        raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
    if sha256_file(archive)!=source_sha:
        raise ScalePolicyHold("ARCHIVED_BYTES_CHANGED")
    checked=0

    def inspect(index,native):
        nonlocal checked
        independent=reader.pages[index].extract_text() or ""
        checked+=len(native)+len(independent)
        if checked>2_000_000:
            raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
        # Include the local sheet as well as all general notes / other sheets.
        match=NO_SCALING.search(native) or NO_SCALING.search(independent)
        # NO SCALE is an explicit sheet declaration, not a document-wide ban.
        if index+1 == selected_page:
            match=match or NO_SCALE.search(native) or NO_SCALE.search(independent)
        if match:
            restriction_page=index+1
            raise ScalePolicyHold("SOURCE_PROHIBITS_SCALING",
                source_page=restriction_page if restriction_page!=selected_page else None,
                literal=match.group(0))


    try:
        if backend=="pdfium":
            import pypdfium2
            with pypdfium2.PdfDocument(archive) as doc:
                if len(doc)!=len(reader.pages):
                    raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
                for i in range(len(doc)):
                    p=doc[i]
                    try:
                        text=p.get_textpage()
                        try: native=text.get_text_range()
                        finally: text.close()
                        inspect(i,native)
                    finally:p.close()
        elif backend=="pymupdf":
            import fitz
            with fitz.open(str(archive),filetype="pdf") as doc:
                if len(doc)!=len(reader.pages):
                    raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
                for i in range(len(doc)):
                    inspect(i,doc[i].get_text())
        else:
            raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
    except ScalePolicyHold as exc:
        return {"status":"HOLD","reason":str(exc),"evidence":exc.evidence}
    except (ImportError,OSError,ValueError,TypeError,AttributeError,RuntimeError,KeyError):
        return {"status":"HOLD","reason":"SOURCE_SCALE_POLICY_UNVERIFIED","evidence":{}}
    if sha256_file(archive)!=source_sha:
        raise ScalePolicyHold("ARCHIVED_BYTES_CHANGED")
    return {"status":"CHECKED","page_count":len(reader.pages)}


def require_scale_policy(db,version,archive,selected_page,*,backend):
    """Verify archived native policy separately from database readiness."""
    from src.infra.services.document_reader_process import execute_document_review
    try:
        report,_,_=execute_document_review(archive,version["sha256"],{"kind":"pdf_scale","page":selected_page,"backend":backend},timeout=90)
    except (OSError,ValueError,RuntimeError,KeyError) as exc:
        raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED") from exc
    if report.get("status")=="HOLD":
        evidence=report.get("evidence",{})
        raise ScalePolicyHold(report.get("reason","SOURCE_SCALE_POLICY_UNVERIFIED"),
            source_page=evidence.get("source_restriction_page"),literal=evidence.get("source_restriction_literal"))
    n=report.get("page_count")
    if report.get("status")!="CHECKED" or type(n) is not int or not 1<=selected_page<=n<=1000:
        raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
    rows=db.execute("SELECT page_no,metadata_json FROM pdf_pages WHERE file_version_id=?",(version["file_version_id"],)).fetchall()
    indexed={r[0]:json.loads(r[1]) for r in rows}
    unknown=any(indexed.get(i,{}).get("composition") not in ("vector","empty") or indexed.get(i,{}).get("evidence_quality") not in ("NATIVE","EMPTY") for i in range(1,n+1))
    # Single-page historical MuPDF captures retain their incumbent
    # selected-page gate; unknown multi-page or PDFium never grants scale.
    if unknown and (n>1 or backend=="pdfium"):raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
