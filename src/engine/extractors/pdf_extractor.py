import logging
import json
import hashlib
import re
import os
import io
import math
import tempfile
from typing import List, Dict, Any, Optional
from pypdf import PdfReader
try:
    import fitz  # Default backend, until the alternative is qualified.
except ImportError:
    fitz = None
from src.engine.extractors import local_ocr, independent_ocr
from PIL import Image

from src.engine.extractors.base import BaseExtractor, ExtractionResult
from src.engine.extractors.pdf_resource_limits import (
    check_source_size,check_page_count,rect_dimensions,guarded_pixmap,MAX_TEXT_CHARS,
)
from src.engine.extractors.pdf_vector_evidence import MAX_DOCUMENT_ITEMS, capture_page_vectors
from src.engine.extractors.pdf_viewport_evidence import read_viewport_declarations
from src.engine.extractors.pdf_written_anchor import capture_written_anchors

logger = logging.getLogger(__name__)

def _text_layer_evidence(text, native, method):
    """Identify exact native and OCR spans without duplicating stored text.

    Offsets refer to the persisted pdf_page.text_content (Unicode code points,
    zero-based and end-exclusive), not PDF coordinates. OCR never promotes
    native evidence; a missing visual layer does not erase native observations.
    """
    def segment(start,end,status):
        return {"status":status,"char_start":start,"char_end":end,
                "sha256_utf8":hashlib.sha256(text[start:end].encode("utf-8")).hexdigest()}
    native_receipt={"status":"NO_NATIVE_TEXT","char_start":None,"char_end":None,"sha256_utf8":None}
    if native:
        if not text.startswith(native):
            raise ValueError("Persisted PDF native layer no longer matches source extraction")
        native_receipt=segment(0,len(native),"RAW_NATIVE_TEXT")
    ocr_receipt={"status":"NOT_REQUESTED","char_start":None,"char_end":None,"sha256_utf8":None}
    if method=="hybrid_mixed":
        bridge=native+"\n--OCR--\n"
        if not native or not text.startswith(bridge):
            raise ValueError("Mixed PDF text layer has no exact OCR boundary")
        ocr_receipt=segment(len(bridge),len(text),"OCR_REVIEW_ONLY")
    elif method=="pytesseract_ocr":
        if native:
            raise ValueError("OCR-only evidence unexpectedly includes native text")
        ocr_receipt=segment(0,len(text),"OCR_REVIEW_ONLY")
    elif method=="ocr_unavailable":
        ocr_receipt["status"]="OCR_REQUIRED_HELD"
    return {"schema":"pdf-text-layers/v1","offset_basis":"PERSISTED_TEXT_UNICODE_0_BASED_END_EXCLUSIVE",
            "native":native_receipt,"ocr":ocr_receipt}


def _needs_vector_text_review(path_count, outlined_review):
    """Existing drawing signals, not native-text presence, determine review."""
    return path_count >= 400 or bool(outlined_review and
        outlined_review.get("status") not in (None,"NO_QUALIFIED_OUTLINED_SHAFT"))


def _vector_text_review(page,lang,source_sha,page_no,backend):
    """Full visible drawing page, separate from the exact native text lane."""
    result={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"rendered_page_pixels_top_left",
            "baseline_unchanged":True,"passes":[]}
    receipt=None
    try:
        pix=guarded_pixmap(page,dpi=150)
        with Image.open(io.BytesIO(pix.tobytes("png"))) as im:rgb=im.convert("RGB")
        if not 0<rgb.width*rgb.height<=40_000_000:
            raise ValueError("Drawing review canvas budget exceeded")
        digest=hashlib.sha256(rgb.tobytes()).hexdigest()
        result.update(width=rgb.width,height=rgb.height)
        receipt={"schema":"pdf-visual-render/v1","source_sha256":source_sha,"physical_page_no":page_no,
                 "pdf_page_backend":backend,"render_dpi":150,"page_rect_points":list(page.rect),
                 "page_rotation_degrees":page.rotation,"coordinate_space":"rendered_page_pixels_top_left",
                 "width":rgb.width,"height":rgb.height,"rgb_pixel_sha256":digest,
                 "render_device_origin_px":[int(getattr(pix,"x",0)),int(getattr(pix,"y",0))],
                 "presentation_points_per_pixel":72/150,
                 "mapping_limit":"Presentation pixels only; no calibrated engineering units."}
        lane={"strategy":"PDF_VECTOR_FULL_PAGE_TESSERACT","status":"UNAVAILABLE","authority":"OCR_REVIEW_ONLY",
              "angle_degrees":0,"psm":None,"languages":lang,"words":[],
              "width":rgb.width,"height":rgb.height,"rgb_pixel_sha256":digest}
        try:
            _,coverage=local_ocr.recognize_evidence(rgb,lang)
            if coverage.get("status")!="OCR_UNVERIFIED":raise ValueError(coverage.get("reason","OCR regions unavailable"))
            lane.update(status="UNVERIFIED" if coverage.get("words") else "NO_WORDS",words=coverage.get("words",[]))
        except Exception as exc:lane["reason"]=str(exc)[:180]
        result["passes"].append(lane)
        if independent_ocr.source_candidate_enabled():
            try:
                candidate=independent_ocr.independent_image_candidate(rgb)
                if candidate and candidate.get("status") in ("UNVERIFIED","NO_WORDS") and (
                    candidate.get("rgb_pixel_sha256")!=digest or candidate.get("width")!=rgb.width or candidate.get("height")!=rgb.height):
                    raise ValueError("Independent drawing candidate render identity mismatch")
            except Exception as exc:
                candidate={"strategy":"INDEPENDENT_RAPIDOCR","status":"UNAVAILABLE","authority":"OCR_REVIEW_ONLY","reason":str(exc)[:180],"words":[]}
            if candidate is not None:result["passes"].append(candidate)
        return result,receipt
    except Exception as exc:
        result.update(status="OCR_REVIEW_HELD",reason=str(exc)[:180])
        return result,receipt


def _dominant_scan_dpi(page):
    """Only spend a second OCR pass on a genuinely high-density page scan."""
    try:
        rect=list(page.rect);w=rect[2]-rect[0];h=rect[3]-rect[1]
        if not all(math.isfinite(v) and v>0 for v in (w,h)):return None
        candidates=[]
        for info in page.get_image_info():
            if isinstance(info,dict):
                x,y,X,Y=info["bbox"];iw,ih=info["width"],info["height"]
                if X<=x or Y<=y:continue
                density=min(iw*72/(X-x),ih*72/(Y-y))
            else:
                x,y,X,Y=info.get_bounds();metadata=info.get_metadata()
                density=min(metadata.horizontal_dpi,metadata.vertical_dpi)
            if (X-x)*(Y-y)<.7*w*h or not math.isfinite(density):continue
            candidates.append(density)
        if not candidates:return None
        dpi=min(300,int(max(candidates)+.01),int(72*math.sqrt(12_000_000/(w*h))))
        return dpi if dpi>=225 else None
    except (AttributeError,KeyError,ValueError,TypeError,RuntimeError,OverflowError):
        return None


def _dominant_raster_page(page):
    """Area check, separate from high-resolution scan density qualification."""
    try:
        rect=list(page.rect);area=(rect[2]-rect[0])*(rect[3]-rect[1])
        if not math.isfinite(area) or area<=0:return False
        for info in page.get_image_info():
            box=info.get("bbox") if isinstance(info,dict) else info.get_bounds()
            x,y,X,Y=box
            if (X-x)*(Y-y)>=.7*area:return True
        return False
    except (AttributeError,KeyError,TypeError,ValueError,RuntimeError,OverflowError):
        return False


def _sparse_pdf_review(page,lang,base_size):
    dpi=_dominant_scan_dpi(page)
    if dpi is None:return None
    review_lang="eng" if "eng" in lang.split("+") else lang
    result={"strategy":"PDF_NATIVE_DENSITY_SPARSE","status":"UNAVAILABLE","authority":"OCR_REVIEW_ONLY",
            "angle_degrees":0,"psm":11,"languages":review_lang,"words":[]}
    try:
        pix=guarded_pixmap(page,dpi=dpi,max_pixels=12_100_000)
        with Image.open(io.BytesIO(pix.tobytes("png"))) as image:
            rgb=image.convert("RGB")
        if rgb.width*rgb.height>12_100_000:raise ValueError("Sparse scan render budget exceeded")
        _,tsv=local_ocr._recognize_text_and_regions(rgb,review_lang,timeout=25,psm=11)
        words=local_ocr._parse_regions(tsv,*rgb.size)
        # Keep exact supplementary coordinates as well as the primary canvas projection.
        for word in words:
            box=word["bbox_px"]
            word["source_render_bbox_px"]=box
            word["bbox_px"]=[round(v*base_size[i%2]/rgb.size[i%2],3) for i,v in enumerate(box)]
        result.update(status="UNVERIFIED",words=words,source_render={"render_dpi":dpi,"width":rgb.width,"height":rgb.height,
                      "rgb_pixel_sha256":hashlib.sha256(rgb.tobytes()).hexdigest(),
                      "coordinate_space":"supplementary_rendered_page_pixels_top_left",
                      "primary_canvas_mapping":"Presentation only; proportional raster coordinates, not drawing units."})
        # Reuse exactly the same high-density source render, with localized
        # OCR review in the configured languages rather than forcing English.
        from src.engine.extractors.localized_ocr import needs_review,review
        if needs_review(rgb,{"words":words}):
            localized=review(rgb,lang,budget_seconds=25)
            for word in localized.get("words",[]):
                box=word["bbox_px"]
                word["source_render_bbox_px"]=box
                word["bbox_px"]=[round(v*base_size[i%2]/rgb.size[i%2],3) for i,v in enumerate(box)]
            localized["selected_word_coordinate_space"]="primary_rendered_page_pixels_top_left"
            localized["native_render_source_coordinate_space"]="supplementary_rendered_page_pixels_top_left"
            result["localized_line_review"]=localized
        from src.engine.extractors.numeric_glyph_table_review import source_numeric_glyph_candidate
        numeric=source_numeric_glyph_candidate(rgb)
        if numeric is not None:result["numeric_glyph_table_review"]=numeric
    except Exception as exc:result["reason"]=str(exc)[:180]
    return result


class UniversalPdfExtractor(BaseExtractor):
    """
    Extracts text and metadata from ANY PDF.
    Features:
    1. Full Text Extraction (per page).
    2. Doc Type Classification (Scope, Spec, Drawing, Contract).
    """
    maturity = "PRODUCTION"

    def __init__(self, *, page_backend=None):
        if page_backend is None:
            from src.infra.config.pdf_backend import application_pdf_backend
            page_backend = application_pdf_backend()
        if page_backend not in ("pymupdf", "pdfium"):
            raise ValueError("Unsupported PDF page backend")
        self._page_backend = page_backend

    def _open_page_backend(self, file_path):
        if self._page_backend == "pdfium":
            from src.infra.adapters.pdfium_page_reader import PdfiumDocument
            return PdfiumDocument(file_path)
        if fitz is None:
            raise RuntimeError("The configured PyMuPDF reader is unavailable; no silent backend switch.")
        return fitz.open(file_path)

    @property
    def id(self) -> str:
        return "universal-pdf-extractor-v1"
        
    @property
    def version(self) -> str:
        return "1.1.5"
        
    @property
    def supported_extensions(self) -> List[str]:
        return [".pdf"]

    def extract(self, file_path: str, context: Dict[str, Any] = None) -> ExtractionResult:
        spool=(context or {}).get("pdf_record_spool")
        records=spool if spool is not None else []
        diagnostics = []
        doc = None
        
        def update_stage(stage: str, msg: str = ""):
            if context and "on_stage" in context:
                context["on_stage"](stage, msg)

        try:
            update_stage("INITIALIZING", "Sniffing PDF metadata and routing tools")
            check_source_size(file_path)
            reader = PdfReader(file_path)
            if reader.is_encrypted:raise ValueError("Encrypted PDF requires explicit unlocked source; original retained")
            check_page_count(len(reader.pages))
            doc = self._open_page_backend(file_path)
            
            full_text = ""
            page_texts = {}
            image_count = 0
            page_quality = {}
            vector_budget = MAX_DOCUMENT_ITEMS
            ocr_holds = []
            vector_holds = []
            annotation_holds = []
            font_mapping_holds = []
            outlined_dimension_holds = []
            vector_text_holds = []
            vector_text_review_pixels = 0
            outlined_review_pages = 0
            widget_total=0
            widget_captured=0
            widget_bytes=0
            widget_budget=16*1024*1024
            markup_observed=markup_captured=0
            markup_bytes=0
            markup_budget=16*1024*1024
            embedded_3d_receipts = []
            embedded_3d_records = []
            embedded_3d_budget = 192*1024*1024
            raw_vector_ordinal = 0
            raw_vector_count=0
            raw_text_count=0
            raw_text_budget=64*1024*1024
            native_text_holds=[]
            authored_text_count=0
            authored_text_holds=[]
            authored_clip_holds=[]
            viewport_source_holds=[]
            from src.engine.extractors.pdf_source_text_operands import MAX_DOCUMENT_BYTES as AUTHORED_TEXT_BUDGET
            authored_text_budget=AUTHORED_TEXT_BUDGET
            raw_vector_budget = 0
            source_sha = None
            from src.engine.extractors.numeric_glyph_table_review import numeric_source_enabled
            if self._page_backend == "pdfium" or independent_ocr.source_candidate_enabled() or numeric_source_enabled():
                from src.infra.persistence.original_archive import sha256_file
                source_sha = sha256_file(file_path)
                if (context or {}).get("source_sha256", source_sha) != source_sha:
                    raise RuntimeError("PDF source does not match registered version")
            if self._page_backend == "pdfium":
                from src.engine.extractors.pdfium_vector_evidence import MAX_DOCUMENT_BYTES, capture_page
                # Direct library callers retain the old capped in-memory path.
                # Mounted jobs write ordered records to bounded temporary disk
                # staging and persist with the same existing transaction.
                raw_vector_budget=spool.vector_budget if spool is not None else MAX_DOCUMENT_BYTES
            ocr_language = local_ocr.requested_languages()
            page_composition_counts = {
                "empty": 0,
                "vector": 0,
                "scanned": 0,
                "combined": 0,
            }
            pdf_document_metadata = self._extract_document_metadata(reader, doc)
            ocg_source=None;ocg_groups=None;ocg_holds=[]
            table_source=None
            table_marks={}
            table_holds=[]
            if self._page_backend=="pdfium":
                from src.engine.extractors.pdf_tagged_table_source import capture_document,requested_marks
                table_source=capture_document(reader,source_sha,(context or {}).get("run_id"))
                table_marks=requested_marks(table_source)
                from src.engine.extractors.pdf_optional_content_source import capture_document as capture_layers,group_refs
                ocg_source=capture_layers(reader,source_sha,(context or {}).get("run_id"))
                ocg_groups=group_refs(ocg_source)
                if ocg_source["status"] in ("HOLD","PARTIAL_SOURCE_HOLD"):
                    ocg_holds.append({"page":1,"reason":ocg_source.get("reason") or "; ".join(ocg_source.get("holds",[]))})

                if table_source["status"] in ("HOLD","PARTIAL_SOURCE_HOLD"):
                    table_holds.append({"page":1,"reason":table_source.get("reason") or "; ".join(table_source.get("holds",[]))})

            
            # Phase 1.1 Structural PDF Metadata Router
            update_stage("ROUTING_EXTRACTION", f"Processing {len(reader.pages)} pages dynamically")
            
            self._primary_ocr_recovery=(context or {}).get("primary_ocr_recovery")
            page_progress=(context or {}).get("on_page_progress")
            for i in range(len(reader.pages)):
                self._primary_ocr_page=i+1
                if page_progress:page_progress(i+1,i,len(reader.pages),"PAGE_STARTED")
                p_pypdf = reader.pages[i]
                p_fitz = doc[i]
                rect_dimensions(p_fitz.rect)
                
                # 1. Sniff composition
                if self._page_backend == "pdfium":
                    # The distribution reader must not decode the same complex
                    # page stream via pypdf merely to count images or read text.
                    native = p_fitz.get_native_text()
                    images = len(p_fitz.get_image_info())
                    image_count += images
                    composition = ("combined" if native else "scanned") if images else (
                        "vector" if native else ("scanned" if p_fitz.get_drawings() else "empty"))
                else:
                    composition = self._sniff_composition(p_pypdf, p_fitz)
                    image_count += len(p_pypdf.images)
                    native = self._extract_native(p_pypdf) if composition != "empty" else ""
                # Interactive annotation content is not part of the ordinary
                # native text/page stream. A publisher 3D PDF can have no page
                # content stream at all. Never label that source complete/empty,
                # nor execute annotation actions, media, or embedded files.
                annotation_types = []
                widgets=[]
                widget_skipped=0
                markup=[]
                markup_skipped=0
                try:
                    annots = p_pypdf.get("/Annots", [])
                    if hasattr(annots, "get_object"):
                        annots = annots.get_object()
                    for annotation_index, annotation in enumerate(annots):
                        try:
                            obj = annotation.get_object()
                            subtype = str(obj.get("/Subtype", "/Unknown"))
                        except Exception:
                            annotation_types.append("/UnreadableAnnotation")
                            continue
                        if subtype != "/Link":
                            annotation_types.append(subtype)
                        if subtype not in ("/Widget","/3D"):
                            from src.engine.extractors.pdf_annotation_source import capture_annotation as capture_markup
                            markup_observed+=1
                            if markup_observed<=10000 and markup_bytes<markup_budget:
                                observation=capture_markup(obj,i+1,annotation_index)
                                encoded=json.dumps(observation,ensure_ascii=False).encode("utf-8")
                                if len(encoded)<=128*1024 and markup_bytes+len(encoded)<=markup_budget:
                                    markup.append(observation)
                                    markup_bytes+=len(encoded)
                                    markup_captured+=observation["evidence_status"]=="NATIVE_MARKUP_SOURCE_REVIEW_ONLY"
                                    if subtype=="/Link" and observation["evidence_status"]!="NATIVE_MARKUP_SOURCE_REVIEW_ONLY":
                                        annotation_types.append(subtype)
                                else:
                                    markup_skipped+=1
                                    if subtype=="/Link":annotation_types.append(subtype)
                            else:
                                markup_skipped+=1
                                if subtype=="/Link":annotation_types.append(subtype)
                        if subtype=="/Widget":
                            from src.engine.extractors.pdf_widget_evidence import capture_widget
                            widget_total+=1
                            if widget_total<=10000 and widget_bytes<widget_budget:
                                w=capture_widget(obj,i+1,annotation_index)
                                encoded=json.dumps(w,ensure_ascii=False).encode("utf-8")
                                if len(encoded)<=128*1024 and widget_bytes+len(encoded)<=widget_budget:
                                    widgets.append(w)
                                    widget_bytes+=len(encoded)
                                    widget_captured+=w["evidence_status"]=="FORM_FIELD_REVIEW_ONLY"
                                else:widget_skipped+=1
                            else:widget_skipped+=1
                        if subtype == "/3D":
                            from src.engine.extractors.pdf_embedded_3d import capture_annotation
                            capture_context=dict(context or {})
                            if source_sha: capture_context.setdefault("source_sha256",source_sha)
                            if len(embedded_3d_receipts)>=4:
                                embedded_3d_receipts.append({"page":i+1,"annotation_index":annotation_index,"status":"HOLD","reason":"Document 3D annotation budget exhausted"})
                            else:
                                capture_context["3d_decode_budget"]=embedded_3d_budget
                                receipt,records3d=capture_annotation(obj,i+1,annotation_index,capture_context)
                                embedded_3d_budget=max(0,embedded_3d_budget-int(receipt.get("decoded_bytes",0)))
                                embedded_3d_receipts.append(receipt)
                                embedded_3d_records.extend(records3d)
                except Exception:
                    annotation_types.append("/UnreadableAnnotation")
                if annotation_types:
                    kinds = sorted(set(annotation_types))
                    annotation_holds.append({"page": i + 1, "types": kinds,
                        "count": len(annotation_types),
                        "reason": "PDF annotation content retained in original; native annotation decoding not qualified"})
                    if composition == "empty":
                        composition = "interactive"
                page_composition_counts[composition] = page_composition_counts.get(composition, 0) + 1
                
                # 2. Route to appropriate handler
                text = ""
                ocr_regions = None
                independent_page = None
                independent_render = None
                method = "native"
                
                if composition == "empty":
                    text = ""
                    method = "skipped_empty"
                elif composition == "interactive":
                    method = "interactive_annotation_held"
                    page_quality[i] = "ANNOTATION_UNVERIFIED"
                elif composition == "vector":
                    text = native
                    method = "pdfium_vector" if self._page_backend == "pdfium" else "pypdf_vector"
                elif composition in ("scanned", "combined"):
                    # OCR is evidence for review, never native/verified wording.
                    # Preserve any native layer even when local OCR is absent.
                    try:
                        recognized, ocr_regions = self._extract_ocr(p_fitz, ocr_language, with_regions=True)
                        # Move independent evidence off the primary OCR layer. The
                        # page still uses only configured primary/native text.
                        candidate = ocr_regions.pop("_independent_candidate", None)
                        sparse = ocr_regions.pop("_sparse_candidate", None)
                        numeric = ocr_regions.pop("_numeric_glyph_candidate", None)
                        localized = ocr_regions.pop("_localized_scan_candidate", None)
                        render = ocr_regions.pop("_independent_render", None)
                        if render is not None:
                            independent_render = {**render,"source_sha256":source_sha,"physical_page_no":i+1,"pdf_page_backend":self._page_backend}
                        if candidate is not None and render is not None:
                            independent_page = {"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"rendered_page_pixels_top_left",
                                                "width":render["width"],"height":render["height"],"baseline_unchanged":True,"passes":[candidate]}
                        if sparse is not None:
                            if independent_page is None:
                                independent_page={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"rendered_page_pixels_top_left",
                                    "width":ocr_regions["width"],"height":ocr_regions["height"],"baseline_unchanged":True,"passes":[]}
                            sparse["source_sha256"]=source_sha
                            sparse["physical_page_no"]=i+1
                            independent_page["passes"].append(sparse)
                        if localized is not None:
                            if independent_page is None:
                                independent_page={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"rendered_page_pixels_top_left",
                                    "width":ocr_regions["width"],"height":ocr_regions["height"],"baseline_unchanged":True,"passes":[]}
                            localized["source_sha256"]=source_sha
                            localized["physical_page_no"]=i+1
                            independent_page["passes"].append(localized)
                        if numeric is not None:
                            if independent_page is None:
                                independent_page={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"rendered_page_pixels_top_left","width":ocr_regions["width"],"height":ocr_regions["height"],"baseline_unchanged":True,"passes":[]}
                            numeric["source_sha256"]=source_sha
                            numeric["physical_page_no"]=i+1
                            independent_page["passes"].append(numeric)
                        if ocr_regions.get("primary_ocr_failed"):
                            raise RuntimeError(ocr_regions.get("reason","Configured primary OCR unavailable"))
                        if ocr_regions["status"]=="REGIONS_UNAVAILABLE":
                            ocr_holds.append({"page":i+1,"reason":ocr_regions["reason"]})
                        if not recognized.strip():
                            raise RuntimeError("No OCR text recognized")
                        text = (native + "\n--OCR--\n" if native else "") + recognized
                        method = "hybrid_mixed" if native else "pytesseract_ocr"
                        page_quality[i] = "OCR_UNVERIFIED"
                    except Exception as exc:
                        text = native
                        method = "ocr_unavailable"
                        page_quality[i] = "OCR_REQUIRED"
                        ocr_holds.append({"page": i+1, "reason": str(exc)})
                if i not in page_quality:
                    page_quality[i] = "NATIVE" if composition == "vector" else "EMPTY"
                
                from src.engine.extractors.pdf_font_mapping_evidence import capture_font_mapping
                font_mapping = capture_font_mapping(p_pypdf) if native else None
                if font_mapping:
                    font_mapping_holds.append({"page":i+1,"numeric_conflict_count":font_mapping.get("numeric_conflict_count"),"reason":font_mapping.get("reason","Embedded font and declared PDF Unicode disagree on numeric glyphs")})
                    page_quality[i] = "NATIVE_FONT_MAPPING_UNVERIFIED"
                if len(full_text)+len(text)+1>MAX_TEXT_CHARS:
                    raise ValueError("PDF native/OCR text exceeds local document budget; original retained")
                full_text += text + "\n"
                page_texts[i] = text
                
                vector, consumed = capture_page_vectors(p_fitz, self._page_backend, vector_budget)
                vector_budget -= consumed
                raw_vector_manifest = None
                outlined_review = None
                if self._page_backend == "pdfium":
                    raw_vector_manifest, raw_records, used_bytes = capture_page(
                        p_fitz, source_sha, i + 1, (context or {}).get("run_id"),
                        raw_vector_ordinal, raw_vector_budget)
                    raw_vector_ordinal += len(raw_records)
                    raw_vector_count += len(raw_records)
                    raw_vector_budget -= used_bytes
                    # Path-rich pages with sparse selectable text may contain
                    # outlined drawing labels. Their original source paths are
                    # captured above; the review OCR never enters native text.
                    path_count=raw_vector_manifest.get("counts",{}).get("paths",0)
                    if raw_vector_manifest.get("status")=="RAW_VECTOR_CAPTURED" and path_count:
                        sparse=path_count>=400 and sum(c.isalnum() for c in native)<path_count/10
                        from src.engine.extractors.pdf_outlined_dimension_review import from_capture
                        outlined_review=from_capture(p_fitz,raw_vector_manifest,raw_records,ocr_language,
                            allow_notched=sparse,render_allowed=outlined_review_pages<4)
                        if outlined_review and outlined_review.get("status")!="NO_QUALIFIED_OUTLINED_SHAFT":
                            outlined_review_pages+=1
                            outlined_dimension_holds.append({"page":i+1,"status":outlined_review.get("status"),
                                "reason":"Outlined dimension labels remain source review candidates; native text not complete."})
                        elif not sparse:outlined_review=None
                    if (composition=="vector" and native and raw_vector_manifest.get("status")=="RAW_VECTOR_CAPTURED"
                            and _needs_vector_text_review(path_count,outlined_review)):
                        rect=p_fitz.rect
                        pixels=math.ceil((rect[2]-rect[0])*150/72)*math.ceil((rect[3]-rect[1])*150/72)
                        if pixels<=0 or vector_text_review_pixels+pixels>120_000_000:
                            independent_page={"status":"OCR_REVIEW_HELD","reason":"Document drawing review render budget exceeded",
                                              "baseline_unchanged":True,"passes":[]}
                        else:
                            vector_text_review_pixels+=pixels
                            independent_page,independent_render=_vector_text_review(p_fitz,ocr_language,source_sha,i+1,self._page_backend)
                        available=any(q.get("status")=="UNVERIFIED" and q.get("words") for q in independent_page.get("passes",[]))
                        vector_text_holds.append({"page":i+1,"status":"OCR_REVIEW_ONLY" if available else "OCR_REVIEW_HELD",
                            "reason":"Possible outlined drawing text; full-page OCR review is separate from native text. Coverage and readings remain unverified."
                                     if available else "Possible outlined drawing text; full-page OCR review unavailable or bounded."})
                    records.extend(raw_records)
                    del raw_records
                    if raw_vector_manifest["status"] == "HOLD":
                        vector_holds.append({"page": i + 1, "reason": raw_vector_manifest["reason"]})
                raw_text_manifest=None
                authored_text_manifest=None
                if self._page_backend=="pdfium":
                    from src.engine.extractors.pdfium_text_evidence import capture_page_text
                    raw_text_manifest,text_records,text_bytes=capture_page_text(
                        p_fitz,source_sha,i+1,(context or {}).get("run_id"),raw_vector_ordinal,raw_text_budget)
                    raw_vector_ordinal+=len(text_records)
                    raw_text_count+=len(text_records)
                    raw_text_budget-=text_bytes
                    records.extend(text_records)
                    if raw_text_manifest["status"]=="HOLD":
                        native_text_holds.append({"page":i+1,"reason":raw_text_manifest["reason"]})
                    elif raw_text_manifest.get("unresolved_native_characters"):
                        native_text_holds.append({"page":i+1,"reason":"Native Unicode/position mapping incomplete; exact observations retained for source review"})
                    from src.engine.extractors.pdfium_text_evidence import mode_scope
                    if raw_text_manifest.get("status")=="NATIVE_TEXT_CAPTURED" and mode_scope(raw_text_manifest):
                        native_text_holds.append({"page":i+1,"reason":"Native text includes non-painted or unresolved render commands; exact source layer retained for review."})
                        if page_quality[i]=="NATIVE":page_quality[i]="NATIVE_RENDER_MODE_UNVERIFIED"
                    # Preserve authored encoded operands independently of the
                    # PDFium glyph projection (including repeated paints/RTL
                    # forms); no automatic semantic or visual normalization.
                    from src.engine.extractors.pdf_source_text_operands import capture_page_operands
                    authored_text_manifest,authored_records,authored_bytes=capture_page_operands(
                        p_pypdf,source_sha,i+1,(context or {}).get("run_id"),raw_vector_ordinal,authored_text_budget,table_marks.get(i+1),ocg_groups)
                    raw_vector_ordinal+=len(authored_records)
                    authored_text_count+=len(authored_records)
                    authored_text_budget-=authored_bytes
                    records.extend(authored_records)
                    if i+1 in table_marks and authored_text_manifest.get("authored_table_mark_status")!="CAPTURED":
                        table_holds.append({"page":i+1,"reason":"; ".join(authored_text_manifest.get("authored_table_mark_holds",[])) or authored_text_manifest.get("reason") or "Authored table mark source unavailable"})
                    if ocg_source is not None and ocg_source["status"]!="NOT_DECLARED" and authored_text_manifest.get("authored_ocg_status")!="CAPTURED":
                        ocg_holds.append({"page":i+1,"reason":"; ".join(authored_text_manifest.get("authored_ocg_holds",[])) or authored_text_manifest.get("reason") or "Authored layer membership unavailable"})
                    elif authored_text_manifest.get("authored_ocg_status")=="PARTIAL_SOURCE_HOLD":
                        ocg_holds.append({"page":i+1,"reason":"; ".join(authored_text_manifest.get("authored_ocg_holds",[]))})
                    if authored_text_manifest.get("authored_clip_status")!="CAPTURED":
                        authored_clip_holds.append({"page":i+1,"reason":"; ".join(authored_text_manifest.get("authored_clip_holds",[])) or authored_text_manifest.get("reason") or "Authored clip source unavailable"})
                    if (raw_text_manifest.get("unresolved_native_characters") and
                            "MISSING_TOUNICODE_REVIEW_REQUIRED" in authored_text_manifest.get("holds",[])):
                        # Do not index corrupt native Unicode as trustworthy
                        # document text. Exact source glyph and operand receipts
                        # and bounded region review remain available.
                        page_quality[i]="NATIVE_FONT_MAPPING_UNVERIFIED"
                        font_mapping_holds.append({"page":i+1,"reason":"Missing authored Unicode map with unresolved native glyphs"})
                    if authored_text_manifest["status"]!="AUTHORED_TEXT_SOURCE_CAPTURED":
                        authored_text_holds.append({"page":i+1,"reason":authored_text_manifest.get("reason") or
                            "; ".join(authored_text_manifest.get("holds",[])) or "Source operand scope incomplete"})
                if self._page_backend!="pdfium" and native:
                    native_text_holds.append({"page":i+1,"reason":"Legacy backend has no qualified native rendering-command receipt; original retained."})
                    if page_quality[i]=="NATIVE":page_quality[i]="NATIVE_RENDER_MODE_UNVERIFIED"
                viewports = read_viewport_declarations(p_pypdf,source_sha or (context or {}).get("source_sha256"))
                if viewports is not None and viewports.get("authored_viewport_source",{}).get("status")!="CAPTURED":
                    viewport_source_holds.append({"page":i+1,"reason":"Authored viewport source unavailable or partial; original retained"})
                written_anchors = (capture_written_anchors(p_fitz, p_pypdf)
                                   if vector and vector.get('status') == 'CAPTURED' else None)

                drawing_markers = (p_fitz.get_drawing_markers(p_pypdf,source_sha,i+1)
                                   if self._page_backend == "pdfium" and native else None)

                # Register Page Record
                records.append({
                    "type": "pdf_page",
                    "data": {
                        "page_no": i + 1,
                        "text_content": text,
                        "metadata": json.dumps({
                            "composition": composition,
                            "pdf_page_backend": self._page_backend,
                            "method": method,
                            "evidence_quality": page_quality[i],
                            "ocr_languages": ocr_language if composition in ("scanned", "combined") else None,
                            "is_visual": composition in ("scanned", "combined", "interactive"),
                            "ocr_regions":ocr_regions,
                            **({"ocr_candidates":independent_page} if independent_page is not None else {}),
                            **({"pdf_independent_ocr_render":independent_render} if independent_render is not None else {}),
                            "text_layer_evidence":_text_layer_evidence(text,native,method),
                            **({"native_font_mapping_evidence":font_mapping} if font_mapping is not None else {}),
                            **({"pdf_widget_source_fields":widgets} if widgets else {}),
                            **({"pdf_widget_source_budget_hold":widget_skipped} if widget_skipped else {}),
                            **({"pdf_markup_source_fields":markup} if markup else {}),
                            **({"pdf_markup_source_budget_hold":markup_skipped} if markup_skipped else {}),
                            **({"native_annotation_hold":{"types":sorted(set(annotation_types)),
                                "count":len(annotation_types),"status":"SOURCE_REVIEW_REQUIRED"}} if annotation_types else {}),
                            **({"native_vector_evidence": vector} if vector is not None else {}),
                            **({"pdfium_raw_vector_manifest": raw_vector_manifest} if raw_vector_manifest is not None else {}),
                            **({"pdfium_raw_text_manifest":raw_text_manifest} if raw_text_manifest is not None else {}),
                            **({"pdf_authored_text_operand_manifest":authored_text_manifest} if authored_text_manifest is not None else {}),
                            **({"pdf_authored_table_source":table_source} if i==0 and table_source is not None else {}),
                            **({"pdf_authored_optional_content":ocg_source} if i==0 and ocg_source is not None else {}),


                            **({"pdf_outlined_dimension_review": outlined_review} if outlined_review is not None else {}),
                            **({"pdf_drawing_markers": drawing_markers} if drawing_markers is not None else {}),
                            **({"pdf_viewport_evidence": viewports} if viewports is not None else {}),
                            **({"pdf_written_anchor_evidence": written_anchors} if written_anchors is not None else {})
                        })
                    },
                    "provenance": {"page": i + 1, "method": method, "composition": composition}
                })
                if self._page_backend == "pdfium":
                    p_fitz.close()
                if page_progress:page_progress(i+1,i+1,len(reader.pages),"PAGE_VISITED")
                
            # Keep native vector ordinal/count unchanged; assign unique 3D ordinals after it.
            for ordinal,record in enumerate(embedded_3d_records,raw_vector_ordinal):
                record["data"]["ordinal"]=ordinal
                records.append(record)

            # 2. Classify Document
            doc_type = self._classify_document(file_path, full_text)
            
            # Create Document Classification Record
            records.append({
                "type": "doc_classification",
                "data": {
                    "doc_type": doc_type,
                    "confidence": 0.8, # Heuristic
                    "keywords_found": self._get_keywords(full_text)
                },
                "provenance": {"source": "heuristic_classification"}
            })
            
            # 3. Extract Semantic Blocks for RAG (NEW)
            update_stage("CHUNKING", "Building semantic blocks")
            doc_id = (context or {}).get("doc_id", "unknown")
            blocks = self._extract_semantic_blocks(full_text, doc_id, page_texts)
            
            for block in blocks:
                quality = page_quality[block["page_index"]]
                if quality in ("OCR_REQUIRED", "OCR_UNVERIFIED"):
                    block["source_type"] = "pdf_ocr_pending" if quality == "OCR_REQUIRED" else "pdf_ocr_unverified"
                elif quality == "NATIVE_FONT_MAPPING_UNVERIFIED":
                    block["source_type"] = "pdf_native_mapping_unverified"
                elif quality == "NATIVE_RENDER_MODE_UNVERIFIED":
                    block["source_type"] = "pdf_native_render_unverified"
            records.append({
                "type": "doc_blocks",
                "data": {"doc_id": doc_id, "blocks": blocks},
                "provenance": {"method": "semantic_chunking"}
            })
            diagnostics.append(f"Extracted {len(blocks)} semantic blocks for RAG")
            
            # 4. Compile Metrics
            metadata = {
                "page_count": len(reader.pages),
                "pdf_page_count": len(reader.pages),
                "char_count": len(full_text),
                "block_count": len(blocks),
                "image_count": image_count,
                "page_composition_counts": page_composition_counts,
                "partial": bool(ocr_holds or vector_holds or annotation_holds or font_mapping_holds or outlined_dimension_holds or vector_text_holds or native_text_holds or authored_text_holds or authored_clip_holds or table_holds or ocg_holds or viewport_source_holds),
                "coverage_holds": [f"PDF page {h['page']}: unsupported native annotation content ({', '.join(h['types'])})"
                                   for h in annotation_holds]+[f"PDF page {h['page']}: native font mapping conflict; verify visible source before use" for h in font_mapping_holds]+[f"PDF page {h['page']}: {h['reason']}" for h in outlined_dimension_holds]+[f"PDF page {h['page']}: {h['reason']}" for h in vector_text_holds]+[f"PDF page {h['page']}: native text evidence HOLD ({h['reason']})" for h in native_text_holds]+[f"PDF page {h['page']}: authored text operand evidence HOLD ({h['reason']})" for h in authored_text_holds]+[f"PDF page {h['page']}: authored clip source HOLD ({h['reason']})" for h in authored_clip_holds]+[f"PDF page {h['page']}: authored table source HOLD ({h['reason']})" for h in table_holds]+[f"PDF page {h['page']}: authored optional content HOLD ({h['reason']})" for h in ocg_holds]+[f"PDF page {h['page']}: {h['reason']}" for h in viewport_source_holds],
                "pdf_authored_viewport_holds":viewport_source_holds,
                "pdf_outlined_dimension_holds":outlined_dimension_holds,
                "pdf_vector_text_review_holds":vector_text_holds,
                "pdf_native_font_mapping_holds":font_mapping_holds,
                "pdf_annotation_holds": annotation_holds,
                "pdf_widget_source_fields_observed":widget_total,
                "pdf_widget_source_fields_captured":widget_captured,
                "pdf_markup_source_fields_observed":markup_observed,
                "pdf_markup_source_fields_captured":markup_captured,
                "pdf_markup_source_fields_encoded_bytes":markup_bytes,
                "pdf_embedded_3d_receipts": embedded_3d_receipts,
                "ocr_holds": ocr_holds,
                "ocr_languages": ocr_language,
                "ocr_unverified_pages": [i + 1 for i,q in page_quality.items() if q == "OCR_UNVERIFIED"],
            }
            if source_sha is not None and sha256_file(file_path) != source_sha:
                raise RuntimeError("PDF source changed during extraction")
            if self._page_backend == "pdfium":
                metadata.update({"pdfium_raw_vector_chunks": raw_vector_count,
                                 "pdfium_raw_text_chunks":raw_text_count,"pdfium_native_text_holds":native_text_holds,
                                 "pdf_authored_text_operand_chunks":authored_text_count,"pdf_authored_text_operand_holds":authored_text_holds,"pdf_authored_clip_holds":authored_clip_holds,
                                 "pdf_authored_table_source_status":table_source["status"],
                                 "pdf_authored_table_source_rows":len(table_source.get("records",[])),
                                 "pdf_authored_table_holds":table_holds,
                                 "pdf_authored_optional_content_status":ocg_source["status"],
                                 "pdf_authored_optional_content_holds":ocg_holds,

                                 "pdfium_raw_vector_holds": vector_holds,
                                 "pdfium_raw_vector_use": "SOURCE_REVIEW_ONLY",
                                 "pdfium_raw_vector_storage_mode":"BOUNDED_DISK_STAGING" if spool is not None else "BOUNDED_MEMORY"})
            metadata.update(pdf_document_metadata)
            metadata["pdf_page_backend"] = self._page_backend
            

            return ExtractionResult(records=records, diagnostics=diagnostics, metadata=metadata, success=True)
            
        except Exception as e:
            logger.error(f"PDF Extraction failed: {e}")
            return ExtractionResult(success=False, diagnostics=[str(e)])
        finally:
            if callable(getattr(doc, "close", None)):
                doc.close()

    def _extract_document_metadata(self, reader, doc) -> Dict[str, Any]:
        """
        Extract normalized PDF document metadata using the already-open pypdf
        reader and PyMuPDF document.

        This is metadata capture only. It does not change page routing, OCR,
        VLM behavior, or deterministic extraction records.
        """
        raw_metadata: Dict[str, Any] = {}

        pypdf_meta = getattr(reader, "metadata", None) or {}
        try:
            for key, value in pypdf_meta.items():
                if value not in (None, ""):
                    raw_metadata[str(key)] = str(value)
        except Exception:
            raw_metadata = {}

        fitz_meta: Dict[str, Any] = {}
        try:
            fitz_raw = getattr(doc, "metadata", None) or {}
            fitz_meta = {str(k): str(v) for k, v in fitz_raw.items() if v not in (None, "")}
        except Exception:
            fitz_meta = {}

        def first(*keys: str) -> Optional[str]:
            for key in keys:
                if key in raw_metadata and raw_metadata[key] not in (None, ""):
                    return str(raw_metadata[key])
                if key in fitz_meta and fitz_meta[key] not in (None, ""):
                    return str(fitz_meta[key])
            return None

        return {
            "pdf_producer": first("/Producer", "producer"),
            "pdf_creator": first("/Creator", "creator"),
            "pdf_author": first("/Author", "author"),
            "pdf_title": first("/Title", "title"),
            "pdf_subject": first("/Subject", "subject"),
            "pdf_creation_date": first("/CreationDate", "creationDate", "creation_date"),
            "pdf_modified_date": first("/ModDate", "modDate", "mod_date"),
            "pdf_raw_metadata": {
                "pypdf": raw_metadata,
                self._page_backend: fitz_meta,
            },
        }

    def _classify_document(self, file_path: str, text: str) -> str:
        text_lower = text.lower()[:2000] # Check first 2000 chars
        path_lower = file_path.lower()
        
        if "draw" in path_lower or "drawing" in text_lower:
            return "DRAWING"
        if "spec" in path_lower or "specification" in text_lower:
            return "SPECIFICATION"
        if "scope" in path_lower or "scope of work" in text_lower:
            return "SCOPE"
        if "contract" in path_lower or "agreement" in text_lower:
            return "CONTRACT"
        if "sched" in path_lower or "schedule" in text_lower:
            return "SCHEDULE_PDF"
        if "rfi" in path_lower:
            return "RFI"
            
        return "GENERAL_DOC"

    # ------------------------------------------------------------------
    # Phase 1.1 Structural PDF Metadata Router Handlers
    # ------------------------------------------------------------------

    def _sniff_composition(self, pypdf_page, fitz_page) -> str:
        """Categorize page based on text-to-graphics ratio."""
        text = pypdf_page.extract_text() or ""
        text_len = len(text.strip())
        # A single displayed image can contain an entire scanned schedule.
        # Include inline/placed images reported by the renderer as well as
        # pypdf image resources. Native text length cannot establish coverage.
        img_count = max(len(pypdf_page.images), len(fitz_page.get_image_info()))
        
        # 1. EMPTY?
        if text_len == 0 and img_count == 0:
            return "scanned" if fitz_page.get_drawings() else "empty"
        
        if img_count:
            return "combined" if text_len else "scanned"

        return "vector"

    def _extract_native(self, pypdf_page) -> str:
        """Handler: Native PDF text extraction."""
        return (pypdf_page.extract_text() or "").strip()

    def _extract_ocr(self, fitz_page, lang=None, with_regions=False):
        """Handler: Tesseract OCR for scanned pages."""
        # Render fitz page to Pixmap then PIL
        pix = guarded_pixmap(fitz_page,dpi=150)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        lang=lang or local_ocr.requested_languages()
        if with_regions:
            enabled=independent_ocr.source_candidate_enabled()
            from src.engine.extractors.numeric_glyph_table_review import numeric_source_enabled
            try:
                recovery=getattr(self,"_primary_ocr_recovery",None)
                text,coverage=(recovery.recognize(self._primary_ocr_page,img,lang,local_ocr.recognize_evidence)
                               if recovery is not None else local_ocr.recognize_evidence(img,lang))
                coverage=dict(coverage)
            except Exception as exc:
                if not enabled and not numeric_source_enabled():raise
                # A primary OCR failure does not erase an already-rendered
                # source review candidate. It still leaves primary text held.
                text="";coverage={"status":"REGIONS_UNAVAILABLE","reason":str(exc),"words":[],"primary_ocr_failed":True}
            coverage.update({"render_dpi":150,"pdf_page_rect_points":list(fitz_page.rect),"page_rotation":fitz_page.rotation})
            sparse=_sparse_pdf_review(fitz_page,lang,img.size)
            if sparse is not None:
                coverage["_sparse_candidate"]=sparse
                coverage.setdefault("width",img.width);coverage.setdefault("height",img.height)
            if (sparse is None or not sparse.get("localized_line_review")) and _dominant_raster_page(fitz_page):
                # A low-density scan, or a held sparse pass, can still expose
                # localized labels on the existing exact primary render.
                from src.engine.extractors.localized_ocr import needs_review,review
                rgb=img.convert("RGB")
                if needs_review(rgb,coverage):
                    coverage["_localized_scan_candidate"]=review(rgb,lang,budget_seconds=25)
                    coverage.setdefault("width",img.width);coverage.setdefault("height",img.height)
            if sparse is None:
                from src.engine.extractors.numeric_glyph_table_review import source_numeric_glyph_candidate
                numeric=source_numeric_glyph_candidate(img.convert("RGB"))
                if numeric is not None:
                    coverage["_numeric_glyph_candidate"]=numeric
                    coverage.setdefault("width",img.width);coverage.setdefault("height",img.height)
            rgb=img.convert("RGB")
            pixel_hash=hashlib.sha256(rgb.tobytes()).hexdigest()
            coverage.setdefault("width",rgb.width);coverage.setdefault("height",rgb.height)
            coverage["_independent_render"]={"schema":"pdf-visual-render/v1","render_dpi":150,
                    "page_rect_points":list(fitz_page.rect),"page_rotation_degrees":fitz_page.rotation,
                    "coordinate_space":"rendered_page_pixels_top_left","width":rgb.width,"height":rgb.height,
                    "rgb_pixel_sha256":pixel_hash,"render_device_origin_px":[int(getattr(pix,"x",0)),int(getattr(pix,"y",0))],
                    "presentation_points_per_pixel":72/150,"mapping_limit":"Presentation canvas only; raster edges rounded by renderer. Not unrotated PDF user points or measured design units."}
            if enabled:
                try:
                    candidate=independent_ocr.independent_image_candidate(rgb)
                    if candidate is not None and candidate.get("status") in ("UNVERIFIED","NO_WORDS"):
                        if candidate.get("rgb_pixel_sha256")!=pixel_hash or candidate.get("width")!=rgb.width or candidate.get("height")!=rgb.height:
                            raise ValueError("Independent candidate render identity mismatch")
                except Exception as exc:
                    candidate={"strategy":"INDEPENDENT_RAPIDOCR","status":"UNAVAILABLE","authority":"OCR_REVIEW_ONLY","reason":str(exc)[:180],"words":[],"lines":[]}
                if candidate is not None:
                    coverage["_independent_candidate"]=candidate
            return text,coverage
        return local_ocr.recognize(img,lang)

    def _extract_vlm(self, fitz_page, context: Dict[str, Any]) -> str:
        """Handler: VLM OCR for highly complex pages (mixed layouts)."""
        from src.infra.adapters.llm_service import LLMService
        
        pix = guarded_pixmap(fitz_page,dpi=150)
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            pix.save(tmp.name)
            tmp_path = tmp.name
        
        try:
            llm = (context or {}).get("llm_service")
            if not llm:
                llm = LLMService()
            
            prompt = (
                "Extract all text from this building document page accurately. "
                "Include IDs, tables, and numeric notes. Output RAW TEXT ONLY."
            )
            return llm.analyze_image(image_path=tmp_path, prompt=prompt)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def _get_keywords(self, text: str) -> List[str]:
        # Simple extraction of capitalized terms or specific codes could go here
        return []
    
    def _extract_semantic_blocks(self, full_text: str, doc_id: str, page_texts: Dict[int, str]) -> List[Dict[str, Any]]:
        """
        Extract semantic blocks from PDF text using TextChunker.
        Creates block records compatible with DatabaseManager.insert_doc_blocks().
        """
        from src.domain.intelligence.text_chunker import TextChunker
        import hashlib
        
        # Never span page boundaries in a block carrying one page reference.
        # page_texts is authoritative; full_text has lost the page boundaries.
        raw_blocks = [
            (page_index, block)
            for page_index, page_text in sorted(page_texts.items())
            for block in TextChunker.chunk_text(page_text or "", source_type="pdf")
        ]

        formatted_blocks = []
        for page_index, block in raw_blocks:
            content = block.get("content", "").strip()
            if not content:  # Retain short clauses and identifiers for search.
                continue
            
            # Page identity comes from the page that was chunked, not a text search.
            # Detect if this is a heading (simple heuristic)
            heading_title = None
            heading_number = None
            level = 0
            
            lines = content.split('\n')
            if lines:
                first_line = lines[0].strip()
                # Check if first line looks like a heading (short, possibly numbered)
                if len(first_line) < 100 and (first_line.isupper() or re.match(r'^[\d\.\s]+', first_line)):
                    heading_title = first_line
                    # Extract heading number if present
                    num_match = re.match(r'^([\d\.]+)\s+(.+)$', first_line)
                    if num_match:
                        heading_number = num_match.group(1)
                        heading_title = num_match.group(2)
                    level = len(re.findall(r'\.', heading_number or '')) + 1
            
            # Create unique block_id
            block_hash = hashlib.md5(content[:200].encode('utf-8')).hexdigest()[:12]
            block_id = f"{doc_id}_p{page_index}_blk_{block.get('block_index', 0)}_{block_hash}"
            
            formatted_blocks.append({
                "block_id": block_id,
                "page_index": page_index,
                "heading_title": heading_title,
                "heading_number": heading_number,
                "level": level,
                "text": content
            })
        
        return formatted_blocks
    
    def _find_page_for_text(self, text_fragment: str, page_texts: Dict[int, str]) -> int:
        """Find which page a text fragment most likely came from."""
        # Simple heuristic: check if fragment appears in page text
        search_snippet = text_fragment[:100]  # First 100 chars
        for page_idx, page_text in page_texts.items():
            if search_snippet in page_text:
                return page_idx
        return 0  # Default to first page if not found

