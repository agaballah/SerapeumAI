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


def require_scale_policy(db, version, archive, selected_page, *, backend):
    """Raise before measurement when a source-set restriction is present.

    Earlier unknown raster pages are recorded but never mask a subsequently
    verified prohibition. Text extraction comes from the exact archived PDF.
    """
    from src.engine.extractors.pdf_resource_limits import check_source_size
    check_source_size(archive)
    reader=PdfReader(archive)
    if not 1<=selected_page<=len(reader.pages)<=1000:
        raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
    source_sha=version["sha256"]
    if sha256_file(archive)!=source_sha:
        raise ScalePolicyHold("ARCHIVED_BYTES_CHANGED")
    checked=0
    unknown=False

    def inspect(index,native):
        nonlocal checked,unknown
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
        state=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                         (version["file_version_id"],index+1)).fetchone()
        meta=json.loads(state[0]) if state else {}
        if meta.get("composition") not in ("vector","empty") or meta.get("evidence_quality") not in ("NATIVE","EMPTY"):
            unknown=True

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
    except ScalePolicyHold:
        raise
    except (ImportError,OSError,ValueError,TypeError,AttributeError,RuntimeError,KeyError):
        raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
    if sha256_file(archive)!=source_sha:
        raise ScalePolicyHold("ARCHIVED_BYTES_CHANGED")
    # Selected page was already required to be native in PDFium. Incumbent
    # single-page historical captures lack the new composition values, so
    # the existing selected-page measurement provenance gate remains intact.
    if unknown and (len(reader.pages)>1 or backend=="pdfium"):
        raise ScalePolicyHold("SOURCE_SCALE_POLICY_UNVERIFIED")
