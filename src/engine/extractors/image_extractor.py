# -*- coding: utf-8 -*-
"""Local CPU OCR for images. Text remains unverified until reviewed."""
import os
import hashlib
import time
from PIL import Image, ImageSequence
from src.engine.extractors import local_ocr, image_source_evidence
from src.engine.extractors.base import BaseExtractor, ExtractionResult

def _ocr_canvas(frame):
    """Preserve visible ink on transparent drawings, never overwrite source."""
    if "A" in frame.getbands() or "transparency" in frame.info:
        rgba=frame.convert("RGBA");alpha=rgba.getchannel("A")
        if alpha.getextrema()[0]<255:
            canvas=Image.alpha_composite(Image.new("RGBA",rgba.size,(255,255,255,255)),rgba).convert("RGB")
            return canvas,{"mode":"ALPHA_COMPOSITED_ON_WHITE_SOURCE_REVIEW_CANVAS",
                           "source_alpha_sha256":hashlib.sha256(alpha.tobytes()).hexdigest(),
                           "background_rgb":[255,255,255],"rgb_pixel_sha256":hashlib.sha256(canvas.tobytes()).hexdigest(),
                           "source_original_unchanged":True}
    return frame.convert("RGB"),None


class ImageExtractor(BaseExtractor):
    maturity = "PRODUCTION"

    @property
    def id(self):
        return "image-extractor-v1"

    @property
    def version(self):
        return "1.4.0"

    @property
    def supported_extensions(self):
        return [".png",".jpg",".jpeg",".bmp",".tif",".tiff",".webp"]

    def extract(self,file_path,context=None):
        records, holds=[], []
        lang=local_ocr.requested_languages()
        # The protected reader has a 180-second hard stop. Preserve decoded
        # source and primary readings before spending remaining time on review.
        deadline=time.monotonic()+135
        def remaining():return max(0,deadline-time.monotonic())
        try:
            with Image.open(file_path) as image:
                fmt=image.format
                frame_count=max(1,int(getattr(image,"n_frames",1)))
                container=image_source_evidence.container_metadata(file_path,fmt)
                for n,frame in enumerate(ImageSequence.Iterator(image),1):
                    text=""
                    rgb=None
                    regions=None
                    canvas_receipt=None
                    source_receipt=None
                    try:
                        source_receipt=image_source_evidence.before_decode(frame,fmt,n,container)
                        frame=image_source_evidence.source_pixels(frame,source_receipt)
                        rgb,canvas_receipt=_ocr_canvas(frame)
                        if remaining()<70:
                            regions={"status":"REGIONS_UNAVAILABLE","reason":"SOURCE_DOCUMENT_OCR_TIME_BUDGET",
                                     "width":rgb.width,"height":rgb.height,
                                     "coordinate_space":"rendered_image_pixels_top_left","words":[]}
                        else:
                            text,regions=local_ocr.recognize_evidence(rgb,lang)
                        if regions["status"]=="REGIONS_UNAVAILABLE":
                            holds.append({"page":n,"reason":regions["reason"]})
                        if not text:
                            raise RuntimeError("No OCR text recognized")
                        quality="OCR_UNVERIFIED"
                    except Exception as exc:
                        quality="OCR_REQUIRED"
                        holds.append({"page":n,"reason":str(exc)})
                        if source_receipt is None or source_receipt.get("status") != "DECODED_SOURCE_COORDINATE_RECEIPT":
                            source_receipt=source_receipt or {"schema":"serapeum.raster.source/v1","frame":n,"format":fmt}
                            source_receipt.update(status="SOURCE_DECODE_HOLD",reason=str(exc)[:200])
                    candidates=None
                    # More original frames take precedence over supplementary
                    # review of the current frame, including multipage TIFF.
                    def review_remaining():
                        return max(0,remaining()-70*max(0,frame_count-n))
                    if regions is not None:
                        try:
                            budget=min(30,max(0,review_remaining()-15))
                            if budget>=3:
                                candidates=local_ocr.recognize_image_candidates(rgb,lang,budget)
                            else:
                                candidates={"status":"NOT_RUN","reason":"SOURCE_DOCUMENT_REVIEW_TIME_BUDGET","passes":[]}
                        except Exception as exc:
                            candidates={"status":"UNAVAILABLE","reason":str(exc)[:200],"passes":[]}
                    # Sparse/difficult source drawings receive a separate,
                    # language-preserving localized review lane. Preserve the
                    # primary and incumbent multi-angle candidates unchanged.
                    from src.engine.extractors.localized_ocr import needs_review,review
                    budget=min(15,max(0,review_remaining()-12))
                    try:
                        localized = review(rgb,lang,budget_seconds=budget) if rgb is not None and budget>=3 and needs_review(rgb,regions) else None
                    except Exception as exc:
                        localized={"strategy":"SOURCE_LOCALIZED_LINES","status":"UNAVAILABLE","reason":str(exc)[:180],"words":[]}
                    if localized is not None:
                        if not isinstance(candidates,dict) or candidates.get("status")!="OCR_CANDIDATES_UNVERIFIED":
                            candidates={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"original_image_pixels_top_left",
                                        "baseline_unchanged":True,"width":frame.width,"height":frame.height,"passes":[]}
                        candidates["passes"].append(localized)
                    # Source-only independent OCR is a separate review pass. Never
                    # replace configured-language text, geometric source, or facts.
                    from src.engine.extractors.independent_ocr import independent_image_candidate
                    budget=min(20,max(0,review_remaining()-8))
                    # Existing source-only independent review cannot consume the
                    # entire source-reader budget. Frozen production stays off.
                    try:
                        independent = independent_image_candidate(rgb,timeout=budget) if rgb is not None and budget>=3 else None
                    except Exception as exc:
                        independent={"strategy":"INDEPENDENT_RAPIDOCR","status":"UNAVAILABLE","reason":str(exc)[:180],"words":[]}
                    if independent is not None:
                        if not isinstance(candidates, dict) or candidates.get("status") != "OCR_CANDIDATES_UNVERIFIED":
                            incumbent=candidates if isinstance(candidates,dict) else {"status":"NOT_RUN"}
                            candidates={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"original_image_pixels_top_left",
                                        "baseline_unchanged":True,"width":frame.width,"height":frame.height,"passes":[],
                                        "incumbent_candidate_disposition":incumbent}
                        candidates["passes"].append(independent)
                    from src.engine.extractors.numeric_glyph_table_review import source_numeric_glyph_candidate
                    try:
                        numeric=source_numeric_glyph_candidate(rgb) if rgb is not None and review_remaining()>=20 else None
                    except Exception as exc:
                        numeric={"strategy":"SOURCE_NUMERIC_GLYPH_TABLE","status":"UNAVAILABLE","reason":str(exc)[:180],"words":[]}
                    if numeric is not None:
                        if not isinstance(candidates,dict) or candidates.get("status")!="OCR_CANDIDATES_UNVERIFIED":
                            candidates={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"original_image_pixels_top_left","baseline_unchanged":True,"width":frame.width,"height":frame.height,"passes":[]}
                        candidates["passes"].append(numeric)
                    records.append({"type":"pdf_page","data":{"page_no":n,"text_content":text,
                        "metadata":{"source_type":"image","location_kind":"image_frame","location":f"Image frame {n}",
                                    "evidence_quality":quality,"ocr_languages":lang,"width":frame.width,"height":frame.height,
                                    "format":fmt,"mode":frame.mode,"ocr_regions":regions,"ocr_candidates":candidates,
                                    "raster_source_receipt":source_receipt,
                                    "ocr_review_budget":{"scope":"BOUNDED_SUPPLEMENTAL_REVIEW","complete":False,"document_budget_seconds":135},
                                    **({"ocr_canvas_receipt":canvas_receipt} if canvas_receipt is not None else {})}},
                        "provenance":{"source":"image_extractor","page":n}})
            return ExtractionResult(records=records,metadata={"page_count":len(records),
                "char_count":sum(len(r["data"]["text_content"]) for r in records),"partial":bool(holds),
                "ocr_holds":holds,"ocr_languages":lang,"ocr_unverified_pages":[r["data"]["page_no"] for r in records
                    if r["data"]["metadata"]["evidence_quality"]=="OCR_UNVERIFIED"]})
        except Image.DecompressionBombError as exc:
            # The ordinary decoder remains guarded. Only a separately verified
            # finite, uncompressed bilevel TIFF may use bounded source tiles.
            if os.path.splitext(os.fspath(file_path))[1].lower() not in (".tif",".tiff"):
                return ExtractionResult(success=False,diagnostics=[str(exc)])
            try:
                from src.engine.extractors.bounded_tiff import extract_review
                info,receipt,text,words=extract_review(file_path,lang)
            except Exception as failure:
                return ExtractionResult(success=False,diagnostics=[str(exc),str(failure)])
            w,h=info["width"],info["height"]
            quality="OCR_UNVERIFIED" if words else "OCR_REQUIRED"
            hold={"page":1,"reason":"Oversized raw bilevel TIFF tiled OCR is partial review; tile boundaries, unrecognized and unprocessed areas require review."}
            return ExtractionResult(records=[{"type":"pdf_page","data":{"page_no":1,"text_content":text,
                "metadata":{"source_type":"image","location_kind":"image_frame","location":"Image frame 1",
                            "evidence_quality":quality,"ocr_languages":lang,"width":w,"height":h,"format":"TIFF","mode":"1",
                            "ocr_regions":{"coordinate_space":"original_image_pixels_top_left","width":w,"height":h,
                                           "status":"OCR_UNVERIFIED","table_structure":"NOT_INFERRED","words":words},
                            "bounded_tiff_source":info,"bounded_tiff_receipt":receipt,
                            "raster_source_receipt":{"schema":"serapeum.raster.source/v1","frame":1,"format":"TIFF",
                                "status":"BOUNDED_RAW_TIFF_SOURCE_TILES","authored_size_px":[w,h],
                                "authored_orientation":info["authored_orientation"],
                                "authored_selected_tags":info["authored_resolution"],
                                "source_sha256":receipt["source_sha256"],
                                "source_pixel_coverage":receipt["source_pixel_coverage"],
                                "coordinate_space":"original_image_pixels_top_left",
                                "physical_drawing_scale":"NOT_INFERRED","source_original_unchanged":True}}},
                "provenance":{"source":"image_extractor","page":1}}],
                metadata={"page_count":1,"char_count":len(text),"partial":True,"ocr_holds":[hold],"ocr_languages":lang,
                          "ocr_unverified_pages":[1] if words else []})
        except Exception as exc:
            return ExtractionResult(success=False,diagnostics=[str(exc)])
