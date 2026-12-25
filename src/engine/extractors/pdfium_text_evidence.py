"""Bounded, located native PDFium character observations, not OCR or facts.

PDFium-generated whitespace, mapping failures and missing positions remain
explicit; decoded Unicode does not establish independently verified meaning.
"""
from __future__ import annotations
import ctypes as C
import math
from src.engine.extractors.pdfium_vector_evidence import canonical,digest

SCHEMA="pdfium-source-text/v1"
RECORD_TYPE="pdf_raw_text_chunk"
MAX_PAGE_CHARS=150_000
MAX_PAGE_BYTES=16*1024*1024
MAX_DOCUMENT_BYTES=64*1024*1024
MAX_CHUNK_BYTES=65536
MAX_CHUNK_ROWS=128

def capture_page_text(page,source_sha256,page_no,run_id,first_ordinal,remaining_bytes):
    import pypdfium2
    import pypdfium2.raw as R
    info={"schema":SCHEMA,"source_sha256":source_sha256,"page_no":page_no,
          "run_id":run_id,"backend":{"package":str(pypdfium2.PYPDFIUM_INFO),"engine":str(pypdfium2.PDFIUM_INFO)},
          "coordinate_frame":"PDFium native PDF user space; not calibrated or normalized",
          "status":"HOLD","use":"SOURCE_REVIEW_ONLY"}
    records=[];used=0;entries=[];count=0;generated=0;missing_box=0;map_errors=0;invalid_unicode=0;unresolved_native=0
    budget=min(remaining_bytes,MAX_PAGE_BYTES)
    def flush():
        nonlocal used,entries
        if not entries:return
        chunk=len(records)
        raw={"schema":SCHEMA,"source_sha256":source_sha256,"page_no":page_no,"chunk":chunk,"records":entries}
        size=len(canonical(raw).encode("utf-8"))
        if size>MAX_CHUNK_BYTES or used+size>budget:raise ValueError("NATIVE_TEXT_STORAGE_BUDGET")
        used+=size
        records.append({"type":"native_reader_record","data":{"run_id":run_id,"ordinal":first_ordinal+chunk,
            "native_or_derivative_id":f"pdf-text:{page_no}:{chunk}","record_type":RECORD_TYPE,
            "raw":raw,"derivative_sha256":digest(raw)}})
        entries=[]
    try:
        info["page_bbox"]=list(page._page.get_bbox());info["rotation"]=page.rotation
        tp=page._page.get_textpage()
        try:
            count=tp.count_chars()
            if not 0<=count<=MAX_PAGE_CHARS:raise ValueError("NATIVE_CHAR_BUDGET")
            for i in range(count):
                cp=int(R.FPDFText_GetUnicode(tp.raw,i))
                gen=int(R.FPDFText_IsGenerated(tp.raw,i))
                mapping=int(R.FPDFText_HasUnicodeMapError(tp.raw,i))
                angle=float(R.FPDFText_GetCharAngle(tp.raw,i))
                x,y=C.c_double(),C.c_double()
                has_origin=R.FPDFText_GetCharOrigin(tp.raw,i,C.byref(x),C.byref(y))
                origin=[x.value,y.value] if has_origin and all(math.isfinite(z) for z in (x.value,y.value)) else None
                try:
                    box=list(tp.get_charbox(i))
                    if not all(math.isfinite(v) for v in box):box=None
                except (RuntimeError,ValueError):box=None
                valid=0<cp<=0x10ffff and not 0xd800<=cp<=0xdfff
                generated+=gen==1;map_errors+=mapping!=0;missing_box+=box is None;invalid_unicode+=not valid
                unresolved_native+=gen!=1 and (gen!=0 or mapping!=0 or not valid or box is None)
                entries.append({"char_index":i,"unicode_codepoint":cp,"text":chr(cp) if valid else None,
                                "pdfium_generated_flag":gen,"unicode_map_error_flag":mapping,
                                "bbox_user_points":box,"origin_user_points":origin,
                                "angle_radians":angle if math.isfinite(angle) else None})
                if len(entries)==MAX_CHUNK_ROWS:flush()
            flush()
        finally:tp.close()
        info.update(status="NATIVE_TEXT_CAPTURED",characters=count,generated_characters=generated,
                    mapping_error_flags=map_errors,invalid_unicode=invalid_unicode,missing_boxes=missing_box,
                    unresolved_native_characters=unresolved_native,
                    chunks=len(records),encoded_bytes=used,first_ordinal=first_ordinal,
                    chunk_set_sha256=digest([r["data"]["derivative_sha256"] for r in records]))
        return info,records,used
    except (RuntimeError,ValueError,TypeError,AttributeError,OverflowError) as exc:
        # No incomplete page chunk sequence is accepted as complete.
        info.update(reason=str(exc)[:160],characters_observed=count,chunks=0)
        return info,[],0
