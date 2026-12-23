# -*- coding: utf-8 -*-
"""Local CPU OCR for images. Text remains unverified until reviewed."""
import os
from PIL import Image, ImageSequence
from src.engine.extractors import local_ocr
from src.engine.extractors.base import BaseExtractor, ExtractionResult

class ImageExtractor(BaseExtractor):
    maturity = "PRODUCTION"

    @property
    def id(self):
        return "image-extractor-v1"

    @property
    def version(self):
        return "1.2.0"

    @property
    def supported_extensions(self):
        return [".png",".jpg",".jpeg",".bmp",".tif",".tiff",".webp"]

    def extract(self,file_path,context=None):
        records, holds=[], []
        lang=local_ocr.requested_languages()
        try:
            with Image.open(file_path) as image:
                fmt=image.format
                for n,frame in enumerate(ImageSequence.Iterator(image),1):
                    text=""
                    regions=None
                    try:
                        text,regions=local_ocr.recognize_evidence(frame.convert("RGB"),lang)
                        if regions["status"]=="REGIONS_UNAVAILABLE":
                            holds.append({"page":n,"reason":regions["reason"]})
                        if not text:
                            raise RuntimeError("No OCR text recognized")
                        quality="OCR_UNVERIFIED"
                    except Exception as exc:
                        quality="OCR_REQUIRED"
                        holds.append({"page":n,"reason":str(exc)})
                    candidates=None
                    if regions is not None:
                        try:
                            candidates=local_ocr.recognize_image_candidates(frame.convert("RGB"),lang)
                        except Exception as exc:
                            candidates={"status":"UNAVAILABLE","reason":str(exc)[:200],"passes":[]}
                    records.append({"type":"pdf_page","data":{"page_no":n,"text_content":text,
                        "metadata":{"source_type":"image","location_kind":"image_frame","location":f"Image frame {n}",
                                    "evidence_quality":quality,"ocr_languages":lang,"width":frame.width,"height":frame.height,
                                    "format":fmt,"mode":frame.mode,"ocr_regions":regions,"ocr_candidates":candidates}},
                        "provenance":{"source":"image_extractor","page":n}})
            return ExtractionResult(records=records,metadata={"page_count":len(records),
                "char_count":sum(len(r["data"]["text_content"]) for r in records),"partial":bool(holds),
                "ocr_holds":holds,"ocr_languages":lang,"ocr_unverified_pages":[r["data"]["page_no"] for r in records
                    if r["data"]["metadata"]["evidence_quality"]=="OCR_UNVERIFIED"]})
        except Exception as exc:
            return ExtractionResult(success=False,diagnostics=[str(exc)])
