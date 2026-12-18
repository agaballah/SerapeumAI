# -*- coding: utf-8 -*-
"""Native DOCX extraction with logical locations, not fabricated page numbers."""
import logging
import os
from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)

class WordExtractor(BaseExtractor):
    maturity = "VERIFIED"

    @property
    def id(self):
        return "word-extractor-v1"

    @property
    def version(self):
        return "1.1.0"

    @property
    def supported_extensions(self):
        return [".doc", ".docx"]

    def extract(self, file_path, context=None):
        path = os.path.abspath(file_path)
        meta = {"doc_id": (context or {}).get("doc_id", "unknown"),
                "source_path": path, "file_name": os.path.basename(path),
                "file_size": os.path.getsize(path) if os.path.isfile(path) else 0,
                "page_count": 0, "char_count": 0}
        try:
            if not os.path.isfile(path):
                raise FileNotFoundError(path)
            if not path.lower().endswith(".docx"):
                raise ValueError("Legacy DOC needs a separately qualified local converter")
            from docx import Document
            from docx.text.paragraph import Paragraph
            from docx.table import Table
            from docx.oxml.ns import qn
            doc = Document(path)
            records, holds = [], []
            def emit(text, label, kind):
                n = len(records) + 1
                records.append({"type":"pdf_page","data":{"page_no":n,"text_content":text,
                    "metadata":{"source_type":"docx","location_kind":kind,"location":label,
                                "evidence_quality":"NATIVE_LOGICAL"}},
                    "provenance":{"source":"word_extractor","location":label}})
            para_no, table_no = 0, 0
            def blocks(container):
                for child in container.iterchildren():
                    if child.tag in (qn("w:sdt"),qn("w:sdtContent"),qn("w:customXml")):
                        yield from blocks(child)
                    else:
                        yield child
            for child in blocks(doc.element.body):
                if child.tag == qn("w:p"):
                    para_no += 1
                    paragraph = Paragraph(child, doc)
                    if paragraph.text.strip():
                        emit(paragraph.text, f"Paragraph {para_no}", "paragraph")
                    if child.xpath(".//w:drawing | .//w:pict"):
                        holds.append(f"Paragraph {para_no}: visual content not read")
                elif child.tag == qn("w:tbl"):
                    table_no += 1
                    table = Table(child, doc)
                    for row_index, row in enumerate(table.rows, 1):
                        # Read XML cells directly, including text in wrapped
                        # paragraphs/hyperlinks; do not duplicate merged cells.
                        cells=[]
                        for col,tc in enumerate(row._tr.tc_lst,1):
                            paragraphs=["".join((node.text or "") if node.tag==qn("w:t") else ("\t" if node.tag==qn("w:tab") else "\n")
                                                for node in para.xpath(".//w:t | .//w:tab | .//w:br"))
                                        for para in tc.xpath(".//w:p")]
                            cells.append(f"Cell {col}: "+ "\n".join(paragraphs))
                        text="\n".join(cells)
                        emit(text, f"Table {table_no}, row {row_index}", "table_row")
                    if child.xpath(".//w:drawing | .//w:pict"):
                        holds.append(f"Table {table_no}: visual content not read")
            # Headers/footers, tracked changes and embedded objects are not silently certified.
            if any("header" in rel.reltype or "footer" in rel.reltype for rel in doc.part.rels.values()):
                holds.append("Header/footer content needs separate review")
            if doc.element.body.xpath(".//w:ins | .//w:del | .//w:object"):
                holds.append("Tracked changes or embedded objects need separate review")
            meta.update({"logical_record_count":len(records), "physical_page_count":None,
                         "char_count":sum(len(r["data"]["text_content"]) for r in records),
                         "partial":bool(holds), "coverage_holds":holds})
            return ExtractionResult(records=records,metadata=meta,diagnostics=[f"WordExtractor processed {len(records)} logical records"])
        except Exception as exc:
            logger.exception("DOCX extraction failed")
            return ExtractionResult(success=False,metadata=meta,diagnostics=[str(exc)])
