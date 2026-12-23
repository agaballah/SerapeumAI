# -*- coding: utf-8 -*-
"""Native PPTX text and table extraction; no model or Office process needed."""
import logging
import os
from src.engine.extractors.base import BaseExtractor, ExtractionResult
logger = logging.getLogger(__name__)

class PPTXExtractor(BaseExtractor):
    maturity = "VERIFIED"

    @property
    def id(self):
        return "pptx-extractor-v1"

    @property
    def version(self):
        return "1.1.1"

    @property
    def supported_extensions(self):
        return [".pptx"]

    def extract(self, file_path, context=None):
        path=os.path.abspath(file_path)
        meta={"doc_id":(context or {}).get("doc_id","unknown"),"source_path":path,
              "file_name":os.path.basename(path),"file_size":os.path.getsize(path) if os.path.isfile(path) else 0,
              "page_count":0,"char_count":0}
        try:
            from src.engine.extractors.document_preflight import validate_office_package, external_content_holds
            meta["external_relationship_counts"]=validate_office_package(path)
            from pptx import Presentation
            from pptx.enum.shapes import MSO_SHAPE_TYPE
            presentation=Presentation(path)
            records, holds=[], external_content_holds(meta["external_relationship_counts"])
            def collect(shapes, parts, slide, locations):
                for shape in shapes:
                    if shape.shape_type==MSO_SHAPE_TYPE.GROUP:
                        collect(shape.shapes,parts,slide,locations)
                    elif shape.has_table:
                        for row_index,row in enumerate(shape.table.rows,1):
                            parts.append(f"Table row {row_index}: "+" | ".join(cell.text for cell in row.cells))
                            locations.append({"kind":"table_row","shape_id":shape.shape_id,"row":row_index,"cells":[cell.text for cell in row.cells]})
                    elif shape.has_text_frame and shape.text.strip():
                        parts.append(shape.text)
                        locations.append({"kind":"text","shape_id":shape.shape_id,"text":shape.text})
                    elif shape.shape_type in (MSO_SHAPE_TYPE.PICTURE,MSO_SHAPE_TYPE.CHART,MSO_SHAPE_TYPE.MEDIA) or not shape.has_text_frame:
                        holds.append(f"Slide {slide}: visual content not read, shape {shape.shape_id}")
            for n,slide in enumerate(presentation.slides,1):
                parts=[]
                locations=[]
                collect(slide.shapes,parts,n,locations)
                if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                    note=slide.notes_slide.notes_text_frame.text.strip()
                    if note:
                        parts.append("[Speaker notes] "+note)
                        locations.append({"kind":"speaker_notes","text":note})
                text="\n".join(parts)
                records.append({"type":"pdf_page","data":{"page_no":n,"text_content":text,
                    "metadata":{"source_type":"pptx","location_kind":"slide","location":f"Slide {n}",
                                "evidence_quality":"NATIVE_LOGICAL","logical_regions":locations}},
                    "provenance":{"page":n,"source":"pptx_extractor"}})
            meta.update({"page_count":len(records),"char_count":sum(len(r["data"]["text_content"]) for r in records),
                         "partial":bool(holds),"coverage_holds":holds})
            return ExtractionResult(records=records,metadata=meta,diagnostics=[f"PPTXExtractor processed {len(records)} slides"])
        except Exception as exc:
            logger.exception("PPTX extraction failed")
            return ExtractionResult(success=False,metadata=meta,diagnostics=[str(exc)])
