import os
from pathlib import Path
import uuid
from typing import Dict, Any, List
import logging

logger = logging.getLogger(__name__)

class ArtifactService:
    def __init__(self, output_dir: str):
        self.output_dir = output_dir
        os.makedirs(self.output_dir, exist_ok=True)
        
    def _new_output(self, filename: str, extension: str) -> str:
        # Generated work is a separate draft, not a replacement of input.
        name = str(filename)
        if not name or name in (".","..") or "/" in name or "\\" in name or ":" in name:
            raise ValueError("Artifact name must be a simple filename")
        if not name.lower().endswith(extension):
            name += extension
        target = Path(self.output_dir).resolve() / name
        while target.exists() or target.is_symlink():
            target = target.with_name(target.stem + "_" + uuid.uuid4().hex[:8] + extension)
        return str(target)

    def generate_docx_report(self, filename: str, title: str, content: Dict[str, Any]) -> str:
        """
        Generate a DOCX report from structured content.
        content schema:
        {
            "summary": str,
            "evidence": List[Dict] (source, text),
            "compliance": str,
            "thinking": str
        }
        """
        try:
            from docx import Document
            from docx.shared import Pt, Inches
            from docx.enum.text import WD_ALIGN_PARAGRAPH
        except ImportError:
            logger.error("python-docx not installed. Cannot generate DOCX artifact.")
            return ""

        doc = Document()
        
        # Title
        head = doc.add_heading(title, 0)
        head.alignment = WD_ALIGN_PARAGRAPH.CENTER
        
        # Executive Summary
        doc.add_heading('Executive Summary', level=1)
        doc.add_paragraph(content.get('summary', 'No summary provided.'))
        
        # Compliance Status
        if content.get('compliance'):
            doc.add_heading('Compliance Status', level=1)
            doc.add_paragraph(content['compliance'])
            
        # Evidence Table
        if content.get('evidence'):
            doc.add_heading('Evidence & References', level=1)
            table = doc.add_table(rows=1, cols=2)
            table.style = 'Table Grid'
            hdr_cells = table.rows[0].cells
            hdr_cells[0].text = 'Source Document'
            hdr_cells[1].text = 'Excerpt / Fact'
            
            for item in content['evidence']:
                row_cells = table.add_row().cells
                row_cells[0].text = item.get('source', 'Unknown')
                row_cells[1].text = item.get('text', '')

        # Thinking Process (optional / appendix)
        if content.get('thinking'):
            doc.add_page_break()
            doc.add_heading('Appendix A: Reasoning Process', level=1)
            doc.add_paragraph(content['thinking'])

        # Save
        full_path = self._new_output(filename, '.docx')
            
        try:
            doc.save(full_path)
            logger.info(f"Artifact saved to {full_path}")
            return full_path
        except Exception as e:
            logger.error(f"Failed to save DOCX: {e}")
            return ""

    def generate_pdf_report(self, filename: str, title: str, content: Dict[str, Any]) -> str:
        """Generate a clean engineering PDF report."""
        try:
            from fpdf import FPDF
        except ImportError:
            logger.error("fpdf2 not installed.")
            return ""

        pdf = FPDF()
        pdf.add_page()
        
        # AECO Header
        pdf.set_fill_color(30, 30, 30)
        pdf.rect(0, 0, 210, 25, 'F')
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Arial", "B", 20)
        pdf.cell(0, 15, "SERAPEUM AECO INTELLIGENCE", ln=True, align="C")
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Arial", "", 8)
        pdf.cell(0, 5, "Generated Professional Engineering Deliverable", ln=True, align="C")
        pdf.ln(10)

        pdf.set_font("Arial", "B", 16)
        pdf.cell(0, 10, title, ln=True, align="L")
        pdf.ln(5)

        pdf.set_font("Arial", "B", 12)
        pdf.cell(0, 10, "Executive Summary", ln=True)
        pdf.set_font("Arial", "", 10)
        pdf.multi_cell(0, 5, content.get("summary", "No summary provided."))
        pdf.ln(5)

        if content.get("evidence"):
            pdf.set_font("Arial", "B", 12)
            pdf.cell(0, 10, "Evidence & References", ln=True)
            pdf.set_font("Arial", "", 9)
            for item in content["evidence"]:
                pdf.multi_cell(0, 5, f"[{item.get('source')}]: {item.get('text')}")
                pdf.ln(2)

        full_path = self._new_output(filename, ".pdf")
        
        try:
            pdf.output(full_path)
            return full_path
        except Exception as e:
            logger.error(f"Failed to save PDF: {e}")
            return ""

    def generate_excel_boq(self, filename: str, data: List[Dict[str, Any]]) -> str:
        """Export material quantities/BOQ to Excel."""
        try:
            import pandas as pd
        except ImportError:
            logger.error("pandas not installed.")
            return ""

        full_path = self._new_output(filename, ".xlsx")

        try:
            df = pd.DataFrame(data)
            df.to_excel(full_path, index=False)
            return full_path
        except Exception as e:
            logger.error(f"Failed to save Excel: {e}")
            return ""


class ReviewOfficeArtifacts:
    """Deterministic Word/Excel projections of an already-authorized dossier.

    No model, source lookup, approval, or network access. The dossier remains
    the governing input; the Office files are editable review copies.
    """
    _SECTIONS = (
        ("Overview", ("status","journey","run_id","project_id","can_govern_truth")),
        ("Engineering context", ("context","method","geometry_basis","procedure_bindings","output_classification")),
        ("Results", ("result",)),
        ("Source evidence", ("sources",)),
        ("References", ("references",)),
        ("Checks and holds", ("checks","holds")),
        ("Source disagreements", ("project_source_review",)),
        ("Review and lineage", ("review","revision_of","continuation_of")),
        ("Clarification draft", ("clarification",)),
        ("Email draft", ("email_draft",)),
        ("Site draft", ("site_draft",)),
    )
    _MAX_ROWS=10000
    _MAX_CHARS=2_000_000

    @staticmethod
    def _text(value):
        import json,re
        raw=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,allow_nan=False)
        # Explicit escape for characters XML cannot represent, never silent loss.
        return re.sub(r"[\x00-\x08\x0b\x0d\x0e-\x1f\ud800-\udfff\ufffe\uffff]",
                      lambda m:f"\\u{ord(m[0]):04x}",raw)

    @classmethod
    def _sections(cls,packet):
        groups=[];count=chars=0
        def leaves(key,value):
            if isinstance(value,dict):
                for k,v in value.items():
                    yield from leaves(f"{key}.{k}",v)
            elif isinstance(value,list):
                for i,v in enumerate(value,1):
                    yield from leaves(f"{key}[{i}]",v)
            else:
                yield cls._text(key),cls._text(value)
        for title,fields in cls._SECTIONS:
            rows=[]
            for field in fields:
                if field not in packet or packet[field] in (None,[],{}):
                    continue
                for key,raw in leaves(field,packet[field]):
                    # Long source quotations are kept as ordered chunks rather
                    # than truncated by the spreadsheet cell limit.
                    chunks=[raw[i:i+1000] for i in range(0,len(raw),1000)] or [""]
                    for i,chunk in enumerate(chunks,1):
                        count+=1;chars+=len(key)+len(chunk)
                        if count>cls._MAX_ROWS or chars>cls._MAX_CHARS:
                            raise ValueError("Office review exceeds bounded export size; narrow the saved request.")
                        rows.append((key+(f" (part {i}/{len(chunks)})" if len(chunks)>1 else ""),chunk))
            if rows:
                groups.append((title,rows))
        return groups

    @staticmethod
    def _zip_normalize(raw):
        """Stable package bytes across Working, internal and Deliverables."""
        from io import BytesIO
        from zipfile import ZipFile,ZipInfo,ZIP_DEFLATED
        import re
        b=BytesIO()
        with ZipFile(BytesIO(raw)) as src,ZipFile(b,"w",compression=ZIP_DEFLATED,compresslevel=6) as dst:
            for name in sorted(src.namelist()):
                data=src.read(name)
                if name=="docProps/core.xml":
                    data=re.sub(rb'(<dcterms:(?:created|modified)[^>]*>)[^<]*(</dcterms:(?:created|modified)>)',
                                rb"\g<1>1980-01-01T00:00:00Z\g<2>",data)
                i=ZipInfo(name,(1980,1,1,0,0,0));i.compress_type=ZIP_DEFLATED
                dst.writestr(i,data)
        return b.getvalue()

    @classmethod
    def render(cls,packet):
        """Generate and independently read back the projected text/tables."""
        from io import BytesIO
        from docx import Document
        from docx.shared import Inches,Pt,RGBColor
        from openpyxl import Workbook,load_workbook
        from openpyxl.styles import Font,PatternFill,Alignment
        title="Engineering review record — not certified"
        warning="LOCAL REVIEW COPY • NOT A CONSTRUCTION OR CONTRACTUAL APPROVAL • NOT ISSUED"
        groups=cls._sections(packet)
        doc=Document()
        style=doc.styles["Normal"];style.font.name="Calibri";style.font.size=Pt(10)
        section=doc.sections[0];section.top_margin=section.bottom_margin=Inches(.65)
        section.left_margin=section.right_margin=Inches(.7)
        doc.add_heading(title,0)
        p=doc.add_paragraph(warning);p.runs[0].bold=True
        p.runs[0].font.color.rgb=RGBColor.from_string("9C3A15")
        doc.core_properties.title=title;doc.core_properties.author="SerapeumAI"
        tables=[]
        for heading,rows in groups:
            doc.add_heading(heading,level=1)
            table=doc.add_table(rows=1,cols=2);table.style="Light Shading Accent 1"
            table.autofit=False;table.columns[0].width=Inches(2.1);table.columns[1].width=Inches(4.9)
            for cell,text in zip(table.rows[0].cells,("Field","Recorded value")):cell.text=text
            from docx.oxml import OxmlElement
            table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
            for key,value in rows:
                cells=table.add_row().cells
                cells[0].width=Inches(2.1);cells[1].width=Inches(4.9)
                cells[0].text=key;cells[1].text=value
            tables.append([("Field","Recorded value")]+rows)
        out=BytesIO();doc.save(out);word=cls._zip_normalize(out.getvalue())
        check=Document(BytesIO(word))
        if [p.text for p in check.paragraphs][:2]!=[title,warning]:
            raise ValueError("Word review authority label changed.")
        if [[tuple(c.text for c in row.cells) for row in table.rows] for table in check.tables]!=tables:
            raise ValueError("Word review read-back differs from saved evidence.")

        book=Workbook();book.remove(book.active)
        expected={}
        for heading,rows in groups:
            ws=book.create_sheet(heading)
            data=[("Field","Recorded value")]+rows
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s"
                    cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:
                        cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=20 if i==1 else min(180,max(22,14*(len(row[1])//85+1)))
            ws.column_dimensions["A"].width=40;ws.column_dimensions["B"].width=100
            ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions
            expected[heading]=data
        # Preserve a practical row-per-element quantity schedule in the same
        # verified workbook. Exact decimal strings avoid Excel precision loss.
        if (packet.get("result") or {}).get("formula_id")=="ifc_authored_quantity_sum":
            heading="IFC Quantity Schedule"
            data=[("IFC GlobalId","Product STEP","Set STEP","Quantity STEP","Authored value",
                   "Source unit","Normalized value (exact text)","Unit","Source version SHA-256")]
            for item in packet["sources"]:
                q=item["quantity_evidence"]
                data.append(tuple(cls._text(v) for v in (item["field"],q["product_step"],q["set_step"],
                    q["quantity_step"],item["source_value"],item["source_unit"],item["normalized_value"],
                    item["normalized_unit"],item["source_sha256"])))
            ws=book.create_sheet(heading)
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s"
                    if i==1:
                        cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                    cell.alignment=Alignment(vertical="top",wrap_text=True)
                ws.row_dimensions[i].height=30 if i==1 else 36
            from openpyxl.utils import get_column_letter
            for j,width in enumerate((27,13,13,16,24,48,30,12,70),1):
                ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions
            expected[heading]=data
        if (packet.get("result") or {}).get("formula_id")=="ifc_rectangular_solid_volume_sum":
            heading="IFC Solid Volume Schedule"
            data=[("IFC GlobalId","Product STEP","Profile STEP","Solid STEP","X (m)","Y (m)","Depth (m)",
                   "Calculated volume (m³ exact text)","Source version SHA-256")]
            for item in packet["sources"]:
                q=item["geometry_evidence"]
                data.append(tuple(cls._text(v) for v in (item["field"],q["product_step"],q["profile_step"],
                    q["solid_step"],*q["dimensions_m"],q["solid_volume_m3"],item["source_sha256"])))
            ws=book.create_sheet(heading)
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s"
                    if i==1:
                        cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                    cell.alignment=Alignment(vertical="top",wrap_text=True)
                ws.row_dimensions[i].height=36 if i==1 else 30
            from openpyxl.utils import get_column_letter
            for j,width in enumerate((27,13,13,13,24,24,24,36,70),1):
                ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions
            expected[heading]=data
        book.properties.creator="SerapeumAI";book.properties.title=title
        stream=BytesIO();book.save(stream);book.close()
        excel=cls._zip_normalize(stream.getvalue())
        check=load_workbook(BytesIO(excel),read_only=True,data_only=False)
        try:
            if check.sheetnames!=list(expected):
                raise ValueError("Excel review sheet inventory changed.")
            for heading,rows in expected.items():
                actual=[]
                for row in check[heading].iter_rows():
                    if any(c.data_type=="f" for c in row):raise ValueError("Unexpected formula in review workbook.")
                    actual.append(tuple(str(c.value) if c.value is not None else "" for c in row))
                if actual!=rows:
                    raise ValueError("Excel review read-back differs from saved evidence.")
        finally:check.close()
        results={"review.docx":word,"review.xlsx":excel}
        for draft_field,draft_filename in (("clarification","clarification.docx"),("email_draft","email_draft.docx"),("site_draft",packet.get("site_draft_filename","site_draft")+".docx")):
            if not packet.get(draft_field):
                continue
            # The correspondence is a separate, editable unissued draft;
            # user can complete recipient/date/number without editing evidence.
            draft=Document()
            draft.styles["Normal"].font.name="Calibri"
            draft.styles["Normal"].font.size=Pt(10.5)
            draft.styles["Normal"].paragraph_format.space_after=Pt(4)
            draft.sections[0].top_margin=draft.sections[0].bottom_margin=Inches(.65)
            draft.sections[0].left_margin=draft.sections[0].right_margin=Inches(.7)
            lines=cls._text(packet[draft_field]).splitlines()
            for i,line in enumerate(lines):
                if i==0:
                    draft.add_heading(line,0)
                elif line in ("Observed source statements:","Clarification requested:"):
                    draft.add_heading(line,level=1)
                else:
                    draft.add_paragraph(line)
            draft.core_properties.title=("Draft technical clarification — not issued" if draft_field=="clarification" else "Email draft — not sent" if draft_field=="email_draft" else lines[0])
            draft.core_properties.author="SerapeumAI"
            output=BytesIO();draft.save(output)
            data=cls._zip_normalize(output.getvalue())
            if [p.text for p in Document(BytesIO(data)).paragraphs]!=lines:
                raise ValueError("Clarification Word draft differs from saved evidence.")
            results[draft_filename]=data
        return results
