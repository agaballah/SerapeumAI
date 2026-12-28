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
MODE_SCHEMA="pdfium-text-render-command-spans/v1"
MAX_MODE_SPANS=8192
MAX_MODE_BYTES=128*1024
PAINT_MODES=frozenset((0,1,2,4,5,6))
NONPAINT_MODES=frozenset((3,7))
UNKNOWN_MODE=-1
GENERATED_MODE=-2

def mode_evidence(manifest,chars=None):
    """Validate compact source rendering-command spans, not actual visibility."""
    v=manifest.get("render_command_spans")
    if not isinstance(v,dict):
        return {"status":"RENDER_COMMAND_SCOPE_UNAVAILABLE","review_required":True}
    base={k:v[k] for k in ("schema","status","spans","counts") if k in v}
    if (set(base)!={"schema","status","spans","counts"} or base["schema"]!=MODE_SCHEMA
        or v.get("sha256")!=digest(base) or not isinstance(base["spans"],list)
        or len(base["spans"])>MAX_MODE_SPANS or len(canonical(base).encode())>MAX_MODE_BYTES):
        raise ValueError("Invalid render command span receipt")
    if base["status"]=="RENDER_COMMAND_SCOPE_BUDGET_HELD":
        if base["spans"] or base["counts"]:raise ValueError("Unexpected incomplete render span data")
        return {**v,"review_required":True}
    if base["status"]!="RENDER_COMMAND_SCOPE_CAPTURED":raise ValueError("Unknown render command status")
    from collections import Counter
    counts=Counter();pos=0;objects=set()
    for span in base["spans"]:
        if not isinstance(span,list) or len(span)!=4:raise ValueError("Invalid render span")
        a,b,m,obj=span
        if (type(a) is not int or type(b) is not int or not 0<=a<b<=MAX_PAGE_CHARS or a!=pos
            or type(m) is not int or m not in range(-2,8) or (obj is not None and (type(obj) is not int or not 0<=obj<MAX_PAGE_CHARS))
            or (m==GENERATED_MODE and obj is not None) or (m>=0 and obj is None)):
            raise ValueError("Invalid render span identity")
        if obj is not None and obj not in objects:
            if obj!=len(objects):raise ValueError("Invalid local text object ordinal")
            objects.add(obj)
        if chars is not None and any((c.get("pdfium_generated_flag")==1)!=(m==GENERATED_MODE) for c in chars[a:b]):
            raise ValueError("Generated character render span mismatch")
        counts[str(m)]+=b-a;pos=b
    if pos!=manifest.get("characters") or counts[str(GENERATED_MODE)]!=manifest.get("generated_characters") or dict(counts)!=base["counts"]:raise ValueError("Render span coverage mismatch")
    return {**v,"review_required":any(counts[str(x)] for x in (UNKNOWN_MODE,3,7))}

def mode_scope(manifest):
    try:return mode_evidence(manifest).get("review_required",True)
    except (ValueError,TypeError,KeyError):return True


def capture_page_text(page,source_sha256,page_no,run_id,first_ordinal,remaining_bytes):
    import pypdfium2
    import pypdfium2.raw as R
    info={"schema":SCHEMA,"source_sha256":source_sha256,"page_no":page_no,
          "run_id":run_id,"backend":{"package":str(pypdfium2.PYPDFIUM_INFO),"engine":str(pypdfium2.PDFIUM_INFO)},
          "coordinate_frame":"PDFium native PDF user space; not calibrated or normalized",
          "status":"HOLD","use":"SOURCE_REVIEW_ONLY"}
    records=[];used=0;entries=[];count=0;generated=0;missing_box=0;map_errors=0;invalid_unicode=0;unresolved_native=0
    budget=min(remaining_bytes,MAX_PAGE_BYTES)
    spans=[];objects={};mode_budget_held=False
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
                # Local PDFium text-object ordinal is encounter order, not
                # a PDF object number or stable native stream operator ID.
                # Generated characters have no authored mode. No mode proves
                # display: clipping, optional content, opacity remain separate.
                if not mode_budget_held:
                    mode=GENERATED_MODE if gen==1 else UNKNOWN_MODE;obj=None
                    if gen==0:
                        try:
                            handle=R.FPDFText_GetTextObject(tp.raw,i)
                            if handle:
                                ptr=C.cast(handle,C.c_void_p).value
                                obj=objects.setdefault(ptr,len(objects))
                                rm=int(R.FPDFTextObj_GetTextRenderMode(handle))
                                mode=rm if rm in range(8) else UNKNOWN_MODE
                        except (AttributeError,TypeError,ValueError,RuntimeError):pass
                    if spans and spans[-1][2:]==[mode,obj]:spans[-1][1]=i+1
                    else:spans.append([i,i+1,mode,obj])
                    if len(spans)>MAX_MODE_SPANS:
                        mode_budget_held=True;spans=[];objects.clear()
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
        from collections import Counter
        counts=Counter()
        for a,b,m,obj in spans:counts[str(m)]+=b-a
        mode_base={"schema":MODE_SCHEMA,"status":"RENDER_COMMAND_SCOPE_CAPTURED","spans":spans,"counts":dict(counts)}
        if mode_budget_held or len(canonical(mode_base).encode())>MAX_MODE_BYTES:
            mode_base={"schema":MODE_SCHEMA,"status":"RENDER_COMMAND_SCOPE_BUDGET_HELD","spans":[],"counts":{}}
        info["render_command_spans"]={**mode_base,"sha256":digest(mode_base)}
        mode_evidence(info)
        return info,records,used
    except (RuntimeError,ValueError,TypeError,AttributeError,OverflowError) as exc:
        # No incomplete page chunk sequence is accepted as complete.
        info.update(reason=str(exc)[:160],characters_observed=count,chunks=0)
        return info,[],0
