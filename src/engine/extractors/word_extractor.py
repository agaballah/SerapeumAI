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
        return "1.2.1"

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
            if path.lower().endswith((".docx",".odt")):
                from src.engine.extractors.document_preflight import validate_office_package, external_content_holds
                meta["external_relationship_counts"]=validate_office_package(path)
            if path.lower().endswith(".odt"):
                # LibreOffice's native interchange preserves ODF table cells.
                # Read the converted XML explicitly, with original DOC provenance
                # assigned by ExtractJob. This never certifies a binary conversion.
                import zipfile
                import xml.etree.ElementTree as ET
                ns={"office":"urn:oasis:names:tc:opendocument:xmlns:office:1.0",
                    "text":"urn:oasis:names:tc:opendocument:xmlns:text:1.0",
                    "table":"urn:oasis:names:tc:opendocument:xmlns:table:1.0"}
                def tag(prefix,name): return "{"+ns[prefix]+"}"+name
                with zipfile.ZipFile(path) as archive:
                    tree=ET.fromstring(archive.read("content.xml"))
                body=tree.find(".//office:text",ns)
                if body is None:
                    raise ValueError("Converted ODT has no text body")
                records,holds=[],external_content_holds(meta["external_relationship_counts"])
                dynamic_fields=[]
                def text_of(node):
                    result=node.text or ""
                    for child in node:
                        if child.tag in {tag("text",x) for x in ("date","time","page-number","page-count",
                                "file-name","modification-date","creation-date","print-date")} and child.get(tag("text","fixed"))!="true":
                            # Converter may refresh these fields using the current
                            # clock or pagination. Preserve the observed derivative
                            # separately, never masquerade as original DOC text.
                            dynamic_fields.append({"field":child.tag.split("}")[-1],
                                "converted_display":"".join(child.itertext()),
                                "attributes":dict(child.attrib),"status":"CONVERTED_DYNAMIC_FIELD_UNVERIFIED"})
                        elif child.tag==tag("text","s"):
                            result+=" "*min(1000,int(child.get(tag("text","c"),"1")))
                        elif child.tag==tag("text","tab"):
                            result+="\t"
                        elif child.tag==tag("text","line-break"):
                            result+="\n"
                        else:
                            result+=text_of(child)
                        result+=child.tail or ""
                    return result
                def emit(text,label,kind):
                    fields=list(dynamic_fields)
                    dynamic_fields.clear()
                    if fields:
                        holds.append(f"{label}: {len(fields)} converted dynamic fields excluded from source text; review original")
                    records.append({"type":"pdf_page","data":{"page_no":len(records)+1,"text_content":text,
                        "metadata":{"source_type":"odt","location_kind":kind,"location":label,"evidence_quality":"CONVERTED_UNVERIFIED",
                                    "converted_dynamic_field_observations":fields}},
                        "provenance":{"source":"odt_xml","location":label}})
                para_no=table_no=0
                def walk(parent,prefix=""):
                    nonlocal para_no,table_no
                    for child in parent:
                        if child.tag in (tag("text","p"),tag("text","h")):
                            para_no+=1
                            value=text_of(child)
                            if value.strip() or dynamic_fields:
                                emit(value,prefix+f"Paragraph {para_no}","paragraph")
                        elif child.tag==tag("table","table"):
                            table_no+=1
                            for row_num,row in enumerate(child.findall(".//table:table-row",ns),1):
                                cells=[]
                                for col,cell in enumerate(list(row),1):
                                    if cell.tag==tag("table","table-cell"):
                                        cells.append(f"Cell {col}: "+"\n".join(text_of(para) for para in cell.findall(".//text:p",ns)))
                                    if cell.get(tag("table","number-columns-repeated")) or cell.tag==tag("table","covered-table-cell"):
                                        holds.append(f"Table {table_no} row {row_num}: repeated or covered cell requires review")
                                emit("\n".join(cells),prefix+f"Table {table_no}, row {row_num}","table_row")
                        elif child.tag==tag("text","section"):
                            walk(child,prefix+"Section / ")
                        elif child.tag==tag("text","table-of-content"):
                            index=child.find("text:index-body",ns)
                            if index is not None:
                                walk(index,prefix+"Converted contents index / ")
                                holds.append("Converted contents index retained; page numbers may have changed")
                            else:
                                holds.append("Converted contents index has no rendered index body")
                        elif child.tag==tag("text","index-title"):
                            walk(child,prefix+"Index title / ")
                        else:
                            holds.append("Converted ODT non-paragraph/table content needs review")
                walk(body)
                meta.update({"logical_record_count":len(records),"physical_page_count":None,
                             "char_count":sum(len(r["data"]["text_content"]) for r in records),
                             "partial":True,"coverage_holds":holds})
                return ExtractionResult(records=records,metadata=meta)
            if not path.lower().endswith(".docx"):
                raise ValueError("Legacy DOC needs a separately qualified local converter")
            from docx import Document
            from docx.text.paragraph import Paragraph
            from docx.table import Table
            from docx.oxml.ns import qn
            doc = Document(path)
            records, holds = [], external_content_holds(meta["external_relationship_counts"])
            def numbering(para):
                # Preserve authored numPr controls, never synthesize displayed numbering.
                return [{node.tag.split("}")[-1]:{k.split("}")[-1]:v for k,v in node.attrib.items()}}
                        for n in para.xpath("./w:pPr/w:numPr") for node in n]
            def source_scope(node):
                # No location-level claim for flattened nested objects,
                # embedded/visual and revision content omitted by this reader.
                return {"scope_hold":"UNQUALIFIED_NESTED_VISUAL_OR_REVISION_CONTENT"} if node.xpath(".//w:tbl | .//w:drawing | .//w:pict | .//w:txbxContent | .//w:ins | .//w:del | .//w:object") else {}
            def emit(text, label, kind, native):
                n = len(records) + 1
                records.append({"type":"pdf_page","data":{"page_no":n,"text_content":text,
                    "metadata":{"source_type":"docx","location_kind":kind,"location":label,
                                "evidence_quality":"NATIVE_LOGICAL","word_source_v1":native}},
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
                        emit(paragraph.text, f"Paragraph {para_no}", "paragraph", {"part":"/word/document.xml","paragraph":para_no,"numbering":numbering(child),**source_scope(child)})
                    if child.xpath(".//w:drawing | .//w:pict"):
                        holds.append(f"Paragraph {para_no}: visual content not read")
                elif child.tag == qn("w:tbl"):
                    table_no += 1
                    table = Table(child, doc)
                    for row_index, row in enumerate(table.rows, 1):
                        # Read XML cells directly, including text in wrapped
                        # paragraphs/hyperlinks; do not duplicate merged cells.
                        cells=[];native_cells=[]
                        for col,tc in enumerate(row._tr.tc_lst,1):
                            # Only actual run children are text. Paragraph tab-stop
                            # declarations are formatting, not source characters.
                            # Keep literal no-break hyphens and textual line breaks,
                            # which carry engineering durations and dimensions.
                            def cell_paragraph_text(para):
                                content=[]
                                for run in para.xpath(".//w:r"):
                                    for node in run.iterchildren():
                                        if node.tag==qn("w:t"):
                                            content.append(node.text or "")
                                        elif node.tag==qn("w:tab"):
                                            content.append("\t")
                                        elif node.tag==qn("w:noBreakHyphen"):
                                            content.append("-")
                                        elif node.tag==qn("w:cr") or (node.tag==qn("w:br")
                                                and node.get(qn("w:type"),"textWrapping")=="textWrapping"):
                                            content.append("\n")
                                return "".join(content)
                            para_nodes=tc.xpath(".//w:p")
                            paragraphs=[{"paragraph":i,"literal":cell_paragraph_text(para),"numbering":numbering(para)} for i,para in enumerate(para_nodes,1)]
                            literal="\n".join(q["literal"] for q in paragraphs)
                            native_cells.append({"cell":col,"literal":literal,"paragraphs":paragraphs,**source_scope(tc)})
                            cells.append(f"Cell {col}: "+literal)
                        text="\n".join(cells)
                        emit(text, f"Table {table_no}, row {row_index}", "table_row", {"part":"/word/document.xml","table":table_no,"row":row_index,"cells":native_cells})
                    if child.xpath(".//w:drawing | .//w:pict"):
                        holds.append(f"Table {table_no}: visual content not read")
            # Native header/footer parts have independent logical locations;
            # repeating sections can share one part. Do not invent page numbers.
            emitted_parts=set()
            for rel in doc.part.rels.values():
                if rel.is_external or not any(rel.reltype.endswith("/"+name) for name in ("header","footer")):
                    continue
                part=rel.target_part
                partname=str(part.partname)
                if partname in emitted_parts:
                    continue
                emitted_parts.add(partname)
                kind=rel.reltype.rsplit("/",1)[-1]
                for index,para in enumerate(part.element.xpath(".//w:p"),1):
                    value=Paragraph(para,doc).text
                    if value.strip():
                        emit(value,f"{kind.title()} {partname}, paragraph {index}",kind,{"part":partname,"paragraph":index,"numbering":numbering(para),**source_scope(para)})
                if part.element.xpath(".//w:drawing | .//w:pict | .//w:ins | .//w:del | .//w:object"):
                    holds.append(f"{kind.title()} {partname}: visual, revisions or embedded content needs review")
            for related in ("footnotes","endnotes","comments"):
                if any(rel.reltype.endswith("/"+related) for rel in doc.part.rels.values()):
                    holds.append(f"{related.title()} are preserved in original but not decoded here")
            if doc.element.body.xpath(".//w:tbl//w:tbl | .//w:txbxContent"):
                holds.append("Nested table or textbox positions need visual review")
            # Tracked changes and embedded objects are not silently certified.
            if doc.element.body.xpath(".//w:ins | .//w:del | .//w:object"):
                holds.append("Tracked changes or embedded objects need separate review")
            meta.update({"logical_record_count":len(records), "physical_page_count":None,
                         "char_count":sum(len(r["data"]["text_content"]) for r in records),
                         "partial":bool(holds), "coverage_holds":holds})
            return ExtractionResult(records=records,metadata=meta,diagnostics=[f"WordExtractor processed {len(records)} logical records"])
        except Exception as exc:
            logger.exception("DOCX extraction failed")
            return ExtractionResult(success=False,metadata=meta,diagnostics=[str(exc)])
