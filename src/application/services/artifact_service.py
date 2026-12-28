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
        if content.get("review_only"):
            # Existing FPDF generator; source-bound records, no model-created
            # evidence or private reasoning. Deterministic recorded date.
            from datetime import datetime,timezone
            from fpdf.enums import XPos,YPos,MethodReturnValue
            pdf.core_fonts_encoding="cp1252"
            pdf.set_title(title)
            pdf.set_author("SerapeumAI")
            pdf.set_creation_date(datetime.fromtimestamp(content["recorded_at"],timezone.utc))
            pdf.set_auto_page_break(True,margin=16)
            pdf.set_margins(14,14,14)
            def start_page():
                pdf.add_page()
                pdf.set_font("Helvetica","B",8)
                pdf.cell(0,5,f"SERAPEUMAI | DRAFT REVIEW ONLY | Page {pdf.page_no()}",new_x=XPos.LMARGIN,new_y=YPos.NEXT)
                pdf.ln(2)
            start_page()
            def write(value,size=10,bold=False):
                text=str(value)
                # Explicitly refuse unsupported glyphs, not ASCII replacement.
                text.encode("cp1252",errors="strict")
                pdf.set_font("Helvetica","B" if bold else "",size)
                pdf.multi_cell(0,5,text,new_x=XPos.LMARGIN,new_y=YPos.NEXT)
            write("SERAPEUMAI | ENGINEERING REVIEW",14,True)
            write(title,14,True)
            write("DRAFT - ENGINEER REVIEW ONLY - NOT PAYMENT OR CONSTRUCTION APPROVAL",10,True)
            write(content["summary"])
            def height(value,size=9,bold=False):
                pdf.set_font("Helvetica","B" if bold else "",size)
                return pdf.multi_cell(0,5,str(value),new_x=XPos.LMARGIN,new_y=YPos.NEXT,dry_run=True,output=MethodReturnValue.HEIGHT)
            for section in content["sections"]:
                first=section["rows"][0] if section["rows"] else ""
                if pdf.will_page_break(4+height(section["heading"],12,True)+height(first)):start_page()
                pdf.ln(3)
                write(section["heading"],12,True)
                for row in section["rows"]:
                    if pdf.will_page_break(height(row)+1):start_page()
                    write(row,9)
                    pdf.ln(1)
            full_path=self._new_output(filename,".pdf")
            pdf.output(full_path)
            return full_path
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
        ("Engineering context", ("context","method","geometry_basis","procedure_bindings","method_execution_basis","output_classification")),
        ("Drawing scenario and sheet", ("drawing_scenario",)),
        ("Approved payment scenario", ("payment_scenario",)),
        ("Approved estimate scenario", ("estimate_scenario","estimate_presentation")),
        ("Executable procedure", ("executable_procedure",)),
        ("Approved BOQ issue scenario", ("bid_chain_scenario",)),
        ("Approved programme scenario", ("programme_scenario",)),
        ("Approved site scenario", ("site_scenario",)),
        ("Approved door workgroup", ("door_workgroup_scenario",)),
        ("Approved tender schedule", ("tender_schedule_scenario",)),
        ("Engineer selected originals", ("engineer_selected_sources",)),
        ("Inspector source selection", ("inspector_selection",)),
        ("Results", ("result",)),
        ("Source evidence", ("sources",)),
        ("References", ("references",)),
        ("Governing and method roles", ("reference_roles",)),
        ("Programme source presence", ("programme_controls_presentation",)),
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
                    if key=="inspector_selection" and k=="drawing_inputs":
                        yield cls._text(f"{key}.{k}"),cls._text("Exact selected original drawing input retained in complete JSON dossier and existing engineering evidence register.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="ROADWAY_TENDER_BOQ_STATION_RECONCILIATION_V1" and k in ("row_register","segments","source_tables","ungraded_binder_totals","project_clause_receipts","project_edition_receipts","issuer_scope_links","source_fact_ids","table_fact_ids","native_quote_region","selection"):
                        yield cls._text(f"{key}.{k}"),cls._text("Complete exact original source receipts and calculations preserved in JSON dossier; disposition and station takeoff worksheets in Excel.")
                    elif key=="result" and k=="native_revision_source_register":
                        yield cls._text(f"{key}.{k}"),cls._text("Complete exact native XER source field differences and row receipts in the dedicated Excel register and JSON dossier; no computed CPM.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="IFC_COMPLETE_SPACE_PROFILE_TAKEOFF_V1" and k in ("row_register","unmatched_cobie_rows"):
                        yield cls._text(f"{key}.{k}"),cls._text("Complete editable space footprint and separate authored observations in Excel and exact JSON dossier.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="XER_AUTHORED_SOURCE_INVENTORY_V1" and k in ("source_tables","source_manifest"):
                        yield cls._text(f"{key}.{k}"),"Exact native XER header/schema/end, source byte locators, complete table values and long/control/encoding-held byte chunks are retained in editable Excel and exact JSON/CSV dossier. Review only."
                    elif (packet.get("result") or {}).get("comparison_scope")=="IFC_MATERIAL_ASSIGNMENT_SOURCE_REGISTER_V1" and k in ("row_register","source_categories","material_definitions"):
                        yield cls._text(f"{key}.{k}"),cls._text("Complete authored material assignment, occurrence/type and unit records in dedicated editable Excel source registers and exact JSON dossier; no effective material or QTO inferred.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="IFC_DISTRIBUTION_AUTHORED_REGISTER_V1" and k in ("row_register","source_categories"):
                        yield cls._text(f"{key}.{k}"),cls._text("Complete authored distribution occurrences and source relationships retained in dedicated Excel source registers and exact JSON dossier.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="PARTIAL_TENDER_TABLE_RECONCILIATION_V1" and k in ("rows","unbound_physical_rows","unmatched_candidate_rows","duplicate_candidate_rows","native_quote_region"):
                        yield cls._text(f"{key}.{k}"),cls._text("Exact row and raw source receipt retained in JSON; complete issuer and separate drawing candidate register in Excel. Review only.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="NATIVE_TENDER_SCHEDULE_RECONCILIATION" and k in ("native_quote_region","rows","amendments","issuer_scope_links","issuer_date_holds","source_fact_ids"):
                        yield cls._text(f"{key}.{k}"),cls._text("Complete exact source evidence retained in JSON dossier; item and amendment registers in Excel.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="SELECTED_LINKED_EVIDENCE_REVIEW_V1" and k in ("source_receipt","source_observation_receipt","native_quote","original_native_span"):
                        yield cls._text(f"{key}.{k}"),cls._text("Exact original receipt retained in JSON dossier.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="SELECTED_LINKED_EVIDENCE_REVIEW_V1" and k in ("source_register","groups","arithmetic_checks","comparisons","candidate_relationships"):
                        yield cls._text(f"{key}.{k}"),cls._text(f"{len(v)} rows — see dedicated evidence review worksheets and JSON dossier")
                    elif (packet.get("result") or {}).get("comparison_scope")=="SELECTED_NATIVE_DRAWING_SCHEDULE_REVIEW_V1" and k in ("row_register","other_enclosed_labels"):
                        yield cls._text(f"{key}.{k}"),cls._text(f"{len(v)} rows — see Schedule register / Other labels and JSON dossier")
                    elif (packet.get("result") or {}).get("comparison_scope")=="NATIVE_DRAWING_VIEW_CHAIN_REVIEW_V1" and k in ("row_register","view_source_notes","chain_checks","held_chains"):
                        yield cls._text(f"{key}.{k}"),cls._text(f"{len(v)} rows — see dedicated view Excel worksheets and complete JSON dossier")
                    elif (packet.get("result") or {}).get("comparison_scope")=="CURRENT_MPP_NATIVE_AND_CONVERTED_SEPARATE" and k in ("native_task_register","native_dependency_register","native_calendar_register"):
                        yield cls._text(f"{key}.{k}"),cls._text(f"{len(v)} rows — see dedicated Excel register and complete JSON dossier")
                    elif (packet.get("result") or {}).get("comparison_scope")=="PRINTED_NATIVE_PROGRAMME_LABEL_REVIEW" and k in ("printed_rows","issues"):
                        yield cls._text(f"{key}.{k}"),cls._text(f"{len(v)} rows — see Printed programme Excel register and complete JSON dossier")
                    elif (packet.get("result") or {}).get("comparison_scope")=="PRINTED_NATIVE_PROGRAMME_LABEL_REVIEW" and k=="timeline_review":
                        yield cls._text(f"{key}.{k}"),cls._text("Optional visual week-band review — see dedicated Week-band review and Week anchors sheets and full JSON dossier.")
                    elif (packet.get("result") or {}).get("comparison_scope") in ("cobie_space_exact_identity_review_v1","cobie_door_exact_identity_review_v1","COBIE_COMPONENT_DIRECT_TYPE_REVIEW_V1","IFC_WORKBOOK_QUANTITY_REGISTER_REVIEW_V1") and k in ("row_register","issues","unlisted_model_ids"):
                        yield cls._text(f"{key}.{k}"),cls._text(f"{len(v)} rows — see dedicated COBie Excel register and exact JSON dossier")
                    elif (packet.get("result") or {}).get("comparison_scope")=="TXDOT_RECORDED_ENGINEER_ESTIMATE_V1" and k=="row_register":
                        yield cls._text(f"{key}.{k}"),cls._text("Complete editable line-item estimate register in dedicated Estimate worksheet and exact JSON dossier.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="EXPLICIT_STRUCTURED_KEY_REVIEW_V1" and k in ("row_register","empty_rows","held_rows","right_only_column_values","date_checks"):
                        yield cls._text(f"{key}.{k}"),cls._text("Complete register in dedicated Excel worksheets and JSON dossier.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="CURRENT_NATIVE_RELATION_PRESENCE" and k in ("native_relation_presence","issues"):
                        yield cls._text(f"{key}.{k}"),cls._text("Exact dependency/field register retained in dedicated Excel sheets and JSON dossier.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="SELECTED_EXTERIOR_DOOR_NOMINAL_WORKGROUP_V1" and k in ("row_register","elevation_view_captions"):
                        yield cls._text(f"{key}.{k}"),cls._text("Complete source-linked workgroup register in dedicated Excel and JSON dossier.")
                    elif (packet.get("result") or {}).get("comparison_scope")=="CURRENT_NATIVE_LOGIC_REVIEW" and isinstance(v,list) and k in ("task_register","link_register","issues","recorded_time_rows","calendar_days","calendar_intervals","task_controls","relationship_controls","project_controls","schedule_options","calendar_headers"):
                        yield cls._text(f"{key}.{k}"),cls._text(f"{len(v)} rows — see dedicated Schedule logic Excel registers and full JSON dossier")
                    else:yield from leaves(f"{key}.{k}",v)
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
        from pathlib import Path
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
        revision=packet.get("result") or {}
        scope_doc=None
        if revision.get("comparison_scope")=="ROADWAY_TENDER_BOQ_STATION_RECONCILIATION_V1":
            from openpyxl.utils import get_column_letter
            data=[("Item","Issued description","Issued quantity","Unit","Revised drawing quantity","Current disposition","Explicit C.02 source sum","Printed total","Written design takeoff SY","Delta vs issued","Source location / SHA","Actual payment")]
            for r in revision["row_register"]:
                c=r["column_comparison"] or {};d=r["design_takeoff"] or {};b=r["issuer_source"]
                data.append((r["item"],r["description"],r["issuer_quantity"],r["issuer_unit"],r["revised_drawing_quantity"],r["status"],c.get("explicit_cell_sum","HELD"),c.get("printed_total","HELD"),d.get("display_area_sy","HELD"),c.get("delta_vs_issued","HELD"),Path(b["source_path"]).name+" | "+b["location"]+" | SHA256 "+b["source_sha256"],"HELD — NOT ACCEPTED"))
            seg=[("Station range","Start ft","End ft","Length ft","Width ft","Plan area exact SY","Plan area rounded SY","Source grid row")]
            for r in revision["segments"]:seg.append((r["station"],r["start_ft"],r["end_ft"],r["length_ft"],r["width_ft"],r["plan_area_sy"],r["display_area_sy"],str(r["row"])))
            for heading,records in (("Current BOQ disposition",data),("Written station takeoff",seg)):
                ws=book.create_sheet(heading);records=[tuple(cls._text(x) for x in row) for row in records]
                for i,row in enumerate(records,1):
                    for j,value in enumerate(row,1):
                        c=ws.cell(i,j,value);c.data_type="s";c.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:c.fill=PatternFill("solid",fgColor="214761");c.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=32 if i==1 else 54
                for j in range(1,len(records[0])+1):ws.column_dimensions[get_column_letter(j)].width=45 if j in (2,6,11) else 22
                ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=records
        if revision.get("comparison_scope")=="PARTIAL_TENDER_TABLE_RECONCILIATION_V1":
            from openpyxl.utils import get_column_letter
            data=[("Item","Disposition","Issuer description","Issuer quantity","Issuer unit","Drawing item candidate","Drawing specification candidate","Drawing description candidate","Drawing unit candidate","Drawing quantity candidate","Drawing as-built candidate","Same unit-only candidate delta","Issuer page / original SHA256","Drawing page / original SHA256 / raw receipt","Physical drawing row / cell crop hashes","Payable quantity")]
            for row in revision["rows"]:
                issuer=row["issuer"];cells=row.get("drawing_cell_roles") or {};d=row["drawing_source"];i=issuer["source"];phys=row.get("drawing") or {}
                def literal(key):
                    c=cells.get(key);return c["literal"] if c and c["literal"] is not None else "HOLD — NO QUALIFIED CANDIDATE"
                data.append((row["item"],row["status"],issuer["description"],issuer["quantity_literal"],issuer["unit"],*[literal(k) for k in ("item","specification","description","unit","quantity","as_built")],row["candidate_delta_same_written_unit"] if row["candidate_delta_same_written_unit"] is not None else "HELD",Path(i["source_path"]).name+" | "+i["location"]+" | "+i["source_sha256"],Path(d["source_path"]).name+" | "+d["location"]+" | "+d["source_sha256"]+" | "+row["drawing_source_receipt_id"],str(phys.get("physical_row"))+" | "+"; ".join(f"{k}:{v.get('source_crop_sha256') or v.get('source_char_indices')}" for k,v in cells.items()),"HELD — NOT MEASURED"))
            notes=[("Exact project source role","Source / location / hash","Exact source wording")]
            for r in [revision["project_identity"],*revision["project_measurement_clauses"]]:notes.append((r["field"],Path(r["source_path"]).name+" | "+r["location"]+" | "+r["source_sha256"],r["quote"]))
            for heading,records in (("Partial tender item review",data),("Project measurement basis",notes)):
                ws=book.create_sheet(heading);records=[tuple(cls._text(x) for x in row) for row in records]
                for i,row in enumerate(records,1):
                    for j,value in enumerate(row,1):
                        c=ws.cell(i,j,value);c.data_type="s";c.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:c.fill=PatternFill("solid",fgColor="214761");c.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=32 if i==1 else 70
                for j in range(1,len(records[0])+1):ws.column_dimensions[get_column_letter(j)].width=48 if j in (2,3,8,13,14,15) else 23
                ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=records
        if revision.get("comparison_scope")=="NATIVE_TENDER_SCHEDULE_RECONCILIATION":
            from openpyxl.utils import get_column_letter
            roles=("original_drawing","revised_drawing","manual_proposal","issued_proposal")
            data=[("Item","Status","Quantity/unit match","Historical description changed",*(f"{role} {f}" for role in roles for f in ("description","quantity","unit","source")),"Payable quantity")]
            for row in revision["rows"]:
                values=[]
                for role in roles:
                    x=row[role];r=x["source"]
                    values.extend((x["description"],x["quantity_literal"],x["unit"],Path(r["source_path"]).name+" | "+r["location"]+" | SHA256 "+r["source_sha256"]))
                data.append((row["item"],row["status"],str(row["quantity_unit_match"]),str(row["historical_description_changed"]),*values,"HELD — NOT MEASURED"))
            notes=[("Items","Type","Exact issuer statement","Source / location / hash")]
            for v in revision["issuer_scope_links"]:
                r=v["statement"];notes.append((", ".join(v["items"]),v["kind"],r["quote"],Path(r["source_path"]).name+" | "+r["location"]+" | "+r["source_sha256"]))
            for v in revision["issuer_date_holds"]:
                r=v["acknowledgment_source"];notes.append(("Issue "+v["issue"],"DATE_DISAGREEMENT_HOLD",v["header_date"]+" vs "+v["acknowledgment_date"],Path(r["source_path"]).name+" | "+r["location"]+" | "+r["source_sha256"]))
            for heading,records in (("Tender item comparison",data),("Issuer scope changes",notes)):
                ws=book.create_sheet(heading);records=[tuple(cls._text(x) for x in row) for row in records]
                for i,row in enumerate(records,1):
                    for j,value in enumerate(row,1):
                        c=ws.cell(i,j,value);c.data_type="s";c.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:c.fill=PatternFill("solid",fgColor="214761");c.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=32 if i==1 else 64
                for j in range(1,len(records[0])+1):ws.column_dimensions[get_column_letter(j)].width=55 if heading=="Tender item comparison" else (90 if j==3 else 45)
                ws.freeze_panes="E2" if heading=="Tender item comparison" else "B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=records
        if revision.get("comparison_scope")=="AUTHORED_SCOPE_SECTION_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            # The engineer gets the exact authored scope in a readable review
            # note and a filterable register, rather than a metadata table.
            def display(text):return cls._text(text.replace("\r\n","\n").replace("\r","\n"))
            data=[("Source","Exact location","Source SHA-256","Scope status","Exact authored wording","Boundary")]
            for r in packet["sources"]:
                data.append((Path(r["source_path"].replace("\\","/")).name,r["location"],r["source_sha256"],r["classification"],display(r["quote"]),r["section_boundary"]))
            coverage=[("Source","Registered version SHA-256","Intake status","Scope evidence")]+[
                tuple(c[k] for k in ("source","source_sha256","intake_status","scope_evidence")) for c in revision["coverage"]]
            for heading,rows,widths in (("Scope register",data,(32,42,74,36,100,38)),
                                        ("Scope coverage",coverage,(35,74,31,34))):
                ws=book.create_sheet(heading)
                for i,row in enumerate(rows,1):
                    for j,value in enumerate(row,1):
                        cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=32 if i==1 else (min(409,max(40,16*(len(row[4])//90+row[4].count("\n")+1))) if heading=="Scope register" else 34)
                for j,width in enumerate(widths,1):ws.column_dimensions[get_column_letter(j)].width=width
                ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=rows
            small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.55);sec.left_margin=sec.right_margin=Inches(.65)
            small.styles["Normal"].font.name="Calibri";small.styles["Normal"].font.size=Pt(10)
            small.add_heading("Preliminary project scope — review only",0)
            small.add_paragraph(revision["summary"])
            quotes=[]
            for r in packet["sources"]:
                small.add_heading(Path(r["source_path"].replace("\\","/")).name+" | "+r["location"],level=2)
                small.add_paragraph(r["classification"]+" | SHA-256 "+r["source_sha256"])
                quote=" ".join(display(r["quote"]).split());quotes.append(quote);small.add_paragraph(quote)
            small.add_heading("Registered file coverage",level=2)
            for c in revision["coverage"]:small.add_paragraph(c["source"]+" | "+c["intake_status"]+" | "+c["scope_evidence"])
            for h in revision.get("source_holds",[]):small.add_paragraph("HOLD: "+cls._text(h))
            small.add_paragraph("Verify other files, scope exclusions, conflicting statements and governing revisions; no instruction to proceed or contractual approval.")
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);scope_doc=cls._zip_normalize(stream.getvalue())
            actual=[p.text for p in Document(BytesIO(scope_doc)).paragraphs]
            if any(q not in actual for q in quotes):raise ValueError("Scope note lost exact authored wording.")
        if revision.get("comparison_scope")=="EXPLICIT_PRIOR_CURRENT_NATIVE_TEXT_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            heading="Revision changes";ws=book.create_sheet(heading)
            prior,current=packet["sources"]
            data=[("Issue","Alignment","Change type","Prior file / exact native location","Prior exact text","Current file / exact native location","Current exact text","Engineer disposition")]
            for issue in revision["issues"]:
                def loc(source,rows):return Path(source["source_path"].replace("\\","/")).name+" | "+("; ".join(x["location"] for x in rows) if rows else "No corresponding text")
                data.append((str(issue["issue_id"]),issue["change"],issue["comparison_kind"],loc(prior,issue["prior"]),
                    cls._text("\n".join(x["text"] for x in issue["prior"])),loc(current,issue["current"]),
                    cls._text("\n".join(x["text"] for x in issue["current"])),issue["decision"]))
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=32 if i==1 else min(180,max(36,16*(max(len(row[4]),len(row[6]))//70+1)))
            for j,width in enumerate((10,15,22,48,85,48,85,24),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="D2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
        logic=(packet.get("result") or {}).get("selected_method_screening") or {}
        if logic.get("skill_id")=="GAO_16_89G_BP2_LOGIC_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            obs=logic["observations"]
            controls=packet["result"].get("programme_controls") or {}
            control_sheets=tuple((title,controls.get(k,[])) for title,k in (("Programme project controls","project_controls"),("Programme schedule options","schedule_options"),("Programme task controls","task_controls"),("Programme relationship controls","relationship_controls"),("Programme calendar headers","calendar_headers"),("Programme calendar days","calendar_days"),("Programme calendar intervals","calendar_intervals")))
            for heading,records in (("Schedule logic tasks",obs["task_register"]),("Schedule logic links",obs["link_register"]),("Schedule source issues",packet["result"]["issues"]),("Schedule recorded dates",(packet["result"].get("recorded_time_register") or {}).get("recorded_time_rows",[])))+control_sheets:
                if not records:continue
                cols=tuple(records[0]);present=bool(packet.get("programme_controls_presentation")) and heading.startswith("Programme ")
                data=[cols+(('Source value presence',) if present else ())]
                for r in records:
                    values=tuple(cls._text(r[k]) for k in cols)
                    if present:
                        from src.application.services.programme_controls import MS_TASK,XER_TASK
                        if heading in ("Programme project controls","Programme schedule options"): fields={r["field"]:r["value"]}
                        elif heading=="Programme task controls":fields={k:r[k] for k in (*MS_TASK,*XER_TASK) if k in r}
                        elif heading=="Programme calendar headers":fields=r["calendar_fields"]
                        elif heading=="Programme calendar days":fields={k:r[k] for k in ("day_code","raw_date_code","from_date","to_date","day_working")}
                        elif heading=="Programme calendar intervals":fields={k:r[k] for k in ("start","finish")}
                        else:fields={k:r[k] for k in ("successor_uid","predecessor_uid","lag_raw","lag_format","relationship_type","calendar_basis")}
                        values+=(cls._text({k:"ABSENT" if v is None else "PRESENT_EMPTY" if v=="" else "PRESENT_VALUE" for k,v in fields.items()}),)
                    data.append(values)
                ws=book.create_sheet(heading)
                for i,row in enumerate(data,1):
                    for j,value in enumerate(row,1):
                        cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=32 if i==1 else 38
                for j,k in enumerate(cols,1):
                    ws.column_dimensions[get_column_letter(j)].width=42 if k in ("name","location","source_location","flags") else 29
                if present:ws.column_dimensions[get_column_letter(len(cols)+1)].width=70
                ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
        door=(packet.get("result") or {})
        if door.get("comparison_scope")=="SELECTED_EXTERIOR_DOOR_NOMINAL_WORKGROUP_V1":
            from openpyxl.utils import get_column_letter
            heading="Door workgroup quantities";ws=book.create_sheet(heading)
            cols=("id","type","size_literal","count","width_mm","height_mm","nominal_face_area_m2","status","hold","geometry")
            data=[cols]+[tuple(cls._text(r[k]) for k in cols) for r in door["row_register"]]
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=34 if i==1 else 90
            for j,k in enumerate(cols,1):ws.column_dimensions[get_column_letter(j)].width=65 if k in ("geometry","hold") else 27
            ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
        if door.get("type_schedule_register"):
            from openpyxl.utils import get_column_letter
            heading="Door type count reconciliation";ws=book.create_sheet(heading)
            cols=("type_code","size_code","authored_count","width_mm","height_mm","plan visible tags","elevation visible tags","qualified_count","selected_count","nominal_area_per_occurrence_m2","status")
            data=[cols]+[tuple(cls._text(x) for x in (r["type_code"],r["size_code"],r["authored_count"],r["width_mm"],r["height_mm"],len(r["plan_tag_locations"]),len(r["elevation_tag_locations"]),r["qualified_count"],r["selected_count"],r["nominal_area_per_occurrence_m2"],r["status"])) for r in door["type_schedule_register"]]
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=34 if i==1 else 62
            for j,k in enumerate(cols,1):ws.column_dimensions[get_column_letter(j)].width=55 if k=="status" else 25
            ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
        site_conditions=(packet.get("result") or {}).get("conditional_requirement_register") or []
        if site_conditions:
            from openpyxl.utils import get_column_letter
            heading="Conditional requirements";ws=book.create_sheet(heading)
            cols=tuple(site_conditions[0]);data=[cols]+[tuple(cls._text(row[k]) for k in cols) for row in site_conditions]
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=34 if i==1 else 80
            for j,k in enumerate(cols,1):ws.column_dimensions[get_column_letter(j)].width=64 if k in ("exact_sentence","prohibited_work_literal","until_condition_literal") else 26
            ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
        limit=packet.get("result") or {}
        if limit.get("comparison_scope")=="EXPLICIT_WRITTEN_LIMIT_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            ws=book.create_sheet("Written limit");source=packet["sources"][0];governing=packet["references"][0]
            heading=("Criterion","Project source / location","Exact project wording","Project value","Selected reference / locator","Exact reference wording","Selected bound","Base unit","Project normalized","Reference normalized","Difference","Numerical relation","Engineer review")
            row=(limit["criterion"],Path(source["source_path"]).name+" | "+source["location"],limit["project_quote"],limit["project_literal"],
                governing["code"]+" | "+governing["edition"]+" | "+governing["locator"],limit["reference_quote"],limit["reference_direction"]+" "+limit["reference_literal"],
                limit["base_unit"],limit["project_base"],limit["reference_base"],limit["project_minus_reference"],limit["relation"],
                "Written values only. Confirm applicability, physical basis, exceptions and original evidence; no compliance determination.")
            data=[heading,row]
            for i,values in enumerate(data,1):
                for j,value in enumerate(values,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=34 if i==1 else 86
            for j,width in enumerate((20,38,48,17,43,55,25,12,18,18,18,35,55),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected["Written limit"]=data
        # Shared selected-workbook skills: one row per checked result and one
        # per exact source cell. All values kept as literal strings, never formulas.
        if packet.get("workbook_evidence"):
            from openpyxl.utils import get_column_letter
            result_rows=(packet.get("result") or {}).get("rows") or []
            cell_receipts=list(packet["workbook_evidence"]["cells"].values())
            for heading,records in (("Checked quantities",result_rows),("Source cells",cell_receipts)):
                if not records:continue
                cols=tuple(records[0])
                if any(set(r)!=set(cols) for r in records):raise ValueError("Inconsistent tabular evidence fields.")
                data=[cols]+[tuple(cls._text(r[k]) for k in cols) for r in records]
                ws=book.create_sheet(heading)
                for i,row in enumerate(data,1):
                    for j,value in enumerate(row,1):
                        cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=30 if i==1 else 36
                for i,column in enumerate(cols,1):ws.column_dimensions[get_column_letter(i)].width=58 if column in ("formula","register_row_id","source_cells","value") else 23
                ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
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
        bid=(packet.get("result") or {})
        bid_rows=bid.get("items") if bid.get("activity_id_variants") else None
        concise=None
        if bid_rows:
            from pathlib import Path
            def source_tag(obs):
                source=obs["source"];name=Path(source["source_path"].replace("\\","/")).name
                return f"{name} p.{source['page_no']}"
            is_chain=bool(bid.get("issue_chain"))
            data=[("Item","Original description","Original quantity / unit","Revised description","Revised quantity / unit",
                   ("Current information-only attachment" if is_chain else "Instruction quantity / unit"),"Drawing schedule","Delta (same unit only)","Action / source references")]
            for r in bid_rows:
                a,b,c=r["prior"],r["revised"],r["instruction"]
                val=lambda v:v["quantity"]+" "+v["unit"]
                drawing="; ".join(val(x)+" ("+source_tag(x)+")" for x in r["drawing_schedule_observations"])
                action=("HOLD — clarify payment unit/quantity. " if r["current_unit_quantity_conflict"] else "Review change. ")
                if r["issuer_predecessor_description_differs"]:action+="Issuer predecessor wording differs. "
                if r["same_printed_amount"]:action+="Same printed "+b["amount_literal"]+"; not repricing. "
                if is_chain:
                    action+="History: "+"; ".join(f"Issue {x['issue']} {val(x['proposal'])}, price {x['proposal']['price_literal']} ({source_tag(x['proposal'])})" for x in r["revision_history"])+". "
                    if r.get("printed_price_terms_changed"):action+=f"Latest printed price {b['price_literal']}, amount {b['amount_literal']}; not adopted. "
                action+=source_tag(a)+"; "+source_tag(b)+"; "+source_tag(c)
                data.append(tuple(cls._text(x) for x in (r["item"],a["description"],val(a),b["description"],val(b),val(c),
                    drawing, str(r["same_unit_delta"])+" "+b["unit"] if r["same_unit_delta"] is not None else "Not comparable",action)))
            heading="Bid Impact"
            ws=book.create_sheet(heading)
            from openpyxl.utils import get_column_letter
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=30 if i==1 else (108 if is_chain else 72)
            for j,width in enumerate((9,36,18,36,18,18,33,20,60),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions
            expected[heading]=data
            # Compact engineer-facing note, separate from the complete source register.
            if len(bid_rows)<=6:
                small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.45)
                sec.left_margin=sec.right_margin=Inches(.55)
                normal=small.styles["Normal"];normal.font.name="Calibri";normal.font.size=Pt(9)
                normal.paragraph_format.space_after=Pt(3)
                small.add_heading("Tender addendum impact — review copy",level=1)
                small.add_paragraph("NOT ISSUED • Engineer confirmation required before pricing. Full evidence: review.xlsx / dossier.json.")
                table=small.add_table(rows=1,cols=4);table.style="Light Shading Accent 1"
                compact=[("Item","Original → revised","Impact / current drawing","Clarification / sources")]
                for entry,r in zip(data[1:],bid_rows):
                    compact.append((entry[0],entry[1]+" "+entry[2]+" → "+entry[3]+" "+entry[4],
                        entry[7]+(" | Drawing: "+entry[6] if entry[6] else ""),
                        (("Information-only attachment: " if is_chain else "Instruction: ")+entry[5]+". ")+entry[8]))
                for i,entry in enumerate(compact):
                    cells=table.rows[0].cells if i==0 else table.add_row().cells
                    for cell,value in zip(cells,entry):cell.text=value
                if is_chain:
                    for hold in bid.get("holds",[]):
                        if hold.startswith("Item "):small.add_paragraph("HOLD — "+hold)
                payment=bid.get("payment_scope_candidates",[])
                if payment:
                    page_tags=sorted({Path(x["source_path"].replace("\\","/")).name+" p."+str(x["page_no"]) for x in payment})
                    small.add_paragraph("Payment notes to review for applicability: "+"; ".join(page_tags)+". No separate quantities or costs inferred.")
                    # Show complete, source-authored payment statements when
                    # bounded. Never substitute a model's allocation.
                    seen=set()
                    for note in payment:
                        source_key=(note["source_sha256"],note["page_no"])
                        if source_key in seen or len(seen)>=2:continue
                        lines=note["quote"].splitlines()
                        start=next((i for i,line in enumerate(lines) if "PAID AS" in line.upper() or "PAID FOR AS" in line.upper()),None)
                        if start is None:continue
                        selected=[]
                        for line in lines[start:]:
                            selected.append(line)
                            if ("LUMP SUM" in " ".join(selected).upper() or "INCIDENTAL" in " ".join(selected).upper()) and line.rstrip().endswith("."):break
                        exact=" ".join(selected)
                        if len(exact)>450 or not exact.endswith("."):continue
                        small.add_paragraph("p."+str(note["page_no"])+" — "+exact)
                        seen.add(source_key)
                small.add_paragraph("Resolve conflicts and confirm payment scope against the original drawings and issued documents. No automatic contractual approval.")
                small.core_properties.title="Tender addendum impact";small.core_properties.author="SerapeumAI"
                stream=BytesIO();small.save(stream);concise=cls._zip_normalize(stream.getvalue())
                if [tuple(c.text for c in rr.cells) for rr in Document(BytesIO(concise)).tables[0].rows]!=compact:
                    raise ValueError("Bid impact note read-back mismatch.")
        dimension=(packet.get("result") or {})
        dimension_doc=None
        if dimension.get("segment_literals") and "overall_literal" in dimension and dimension.get("scale_applied") is False:
            from pathlib import Path
            from openpyxl.utils import get_column_letter
            data=[("Role","Written number","Exact source","Original pixels","Crop SHA-256","OCR observations (unverified)")]
            for source in packet["sources"]:
                receipt=source["region_receipt"]
                readings="; ".join(r["pass"]+": "+r["text"] for r in receipt["ocr_readings"] if r["text"]) or "No reading"
                data.append(tuple(cls._text(x) for x in (source["field"],source["quote"],source["source_path"]+" | frame "+str(receipt["page_no"]),
                    receipt["bbox_px"],receipt["crop_rgb_sha256"],readings)))
            heading="Dimension Chain"
            ws=book.create_sheet(heading)
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=30 if i==1 else 42
            for j,width in enumerate((23,18,40,28,70,65),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
            small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.55);sec.left_margin=sec.right_margin=Inches(.6)
            small.styles["Normal"].font.name="Calibri";small.styles["Normal"].font.size=Pt(9)
            small.add_heading("Written dimension chain check",level=1)
            small.add_paragraph("REVIEW ONLY — engineer-selected written labels; no physical units or quantities certified.")
            small.add_paragraph("Axis: "+dimension["axis"]+" | Overall: "+dimension["overall_literal"]+" | Segment sum: "+dimension["segment_sum"]+" | Difference: "+dimension["difference"])
            small.add_paragraph("Arithmetic matches." if dimension["arithmetic_matches"] else "DISCREPANCY: clarify selected source dimensions; do not infer replacement.")
            small.add_paragraph("Source: "+Path(packet["sources"][0]["source_path"].replace("\\","/")).name+" | frame "+str(packet["sources"][0]["region_receipt"]["page_no"])+" | Full exact pixel receipts in review.xlsx / dossier.json.")
            tbl=small.add_table(rows=1,cols=3);tbl.style="Light Shading Accent 1"
            compact=[("Role","Written number","Original source pixels")]+[(r[0],r[1],r[3]) for r in data[1:]]
            for i,row in enumerate(compact):
                cells=tbl.rows[0].cells if i==0 else tbl.add_row().cells
                for c,value in zip(cells,row):c.text=value
            small.add_paragraph("Verify each visible source label, chain extent and drawing unit before using this check. No scale applied.")
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);dimension_doc=cls._zip_normalize(stream.getvalue())
            if [tuple(c.text for c in rr.cells) for rr in Document(BytesIO(dimension_doc)).tables[0].rows]!=compact:
                raise ValueError("Dimension review note read-back mismatch.")
        if dimension.get("comparison_scope")=="NATIVE_DRAWING_VIEW_CHAIN_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            dim_columns=("literal","unit","value","kind","status","span","bbox","normalized_mm","shaft_points","shaft_occurrence","extensions")
            dim_rows=[dim_columns]+[tuple(cls._text(q.get(k,"")) for k in dim_columns) for q in dimension["row_register"]]
            note_columns=("literal","source_char_range","bbox_user_points")
            note_rows=[note_columns]+[tuple(cls._text(q.get(k,"")) for k in note_columns) for q in dimension["view_source_notes"]]
            chain_columns=("overall_literal","segment_literals","overall_mm","sum_mm","difference_mm","arithmetic_matches","overall_span","segment_spans","status")
            chain_rows=[chain_columns]+[tuple(cls._text(q.get(k,"")) for k in chain_columns) for q in dimension["chain_checks"]+dimension["held_chains"]]
            for heading,rows,widths in (("View dimensions",dim_rows,(24,12,14,24,34,20,55,18,54,20,44)),
                    ("View text",note_rows,(85,22,60)),("Written chains",chain_rows,(22,60,18,18,18,18,18,55,42))):
                ws=book.create_sheet(heading)
                for i,row in enumerate(rows,1):
                    for j,value in enumerate(row,1):
                        cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=30 if i==1 else 38
                for j,width in enumerate(widths,1):ws.column_dimensions[get_column_letter(j)].width=width
                ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=rows
            small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.55);sec.left_margin=sec.right_margin=Inches(.65)
            small.styles["Normal"].font.name="Calibri";small.styles["Normal"].font.size=Pt(10)
            small.add_heading("Selected drawing view — written chain check",level=1)
            small.add_paragraph("REVIEW ONLY • No construction approval, physical measurement or drawing scale used.")
            small.add_paragraph(dimension["summary"])
            source=packet["sources"][0]
            small.add_paragraph(Path(source["source_path"]).name+" | "+source["location"].split("|")[0]+" | SHA-256 "+source["source_sha256"])
            tbl=small.add_table(rows=1,cols=5);tbl.style="Light Shading Accent 1"
            compact=[("Overall as written","Selected segments","Overall (mm)","Sum (mm)","Difference (mm)")]
            compact.extend((c["overall_literal"]," + ".join(c["segment_literals"]),c["overall_mm"],c["sum_mm"],c["difference_mm"]) for c in dimension["chain_checks"])
            for i,row in enumerate(compact):
                cells=tbl.rows[0].cells if i==0 else tbl.add_row().cells
                for c,value in zip(cells,row):c.text=value
            small.add_heading("Review the remaining evidence",level=2)
            for q in dimension["holds"]:small.add_paragraph(q)
            small.add_paragraph("Filter View dimensions, View text and Written chains in review.xlsx. Open the original selected rectangle and verify the same physical extent before use.")
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);dimension_doc=cls._zip_normalize(stream.getvalue())
            if [tuple(c.text for c in rr.cells) for rr in Document(BytesIO(dimension_doc)).tables[0].rows]!=compact:
                raise ValueError("Native written chain summary read-back mismatch.")
        schedule_doc=None
        if dimension.get("comparison_scope")=="SELECTED_NATIVE_DRAWING_SCHEDULE_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            data=[("ID","Review status",*tuple(h or f"Column {i}" for i,h in enumerate(dimension["column_headers"],1)),"Cell source spans","Tag source spans and enclosures")]
            data.extend((q["id"],q["status"],*q["cells"],cls._text(q["source_cell_char_ranges"]),cls._text(q["tag_locations"])) for q in dimension["row_register"])
            other=[("Other enclosed literal","Native char range","Original position")]+[(q["literal"],cls._text(q["source_char_range"]),cls._text(q["bbox_user_points"])) for q in dimension["other_enclosed_labels"]]
            for heading,rows in (("Schedule register",data),("Other labels",other)):
                ws=book.create_sheet(heading)
                for i,row in enumerate(rows,1):
                    for j,value in enumerate(row,1):
                        cell=ws.cell(i,j,value or "");cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=30 if i==1 else 42
                for j in range(1,len(rows[0])+1):ws.column_dimensions[get_column_letter(j)].width=45 if j in (2,len(rows[0]),len(rows[0])-1) else 23
                ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions
                # openpyxl roundtrips empty text cells as None.
                expected[heading]=[tuple(v if v else "" for v in row) for row in rows]
            small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.55)
            small.add_heading("Drawing schedule and plan tag review",level=1)
            small.add_paragraph(dimension["summary"])
            small.add_paragraph("Review only. Source: "+Path(packet["sources"][0]["source_path"]).name+" | "+packet["sources"][0]["location"].split("|")[0])
            tbl=small.add_table(rows=1,cols=3);tbl.style="Light Shading Accent 1"
            compact=[("Schedule ID","Disposition","Exact plan literal occurrences")]+[(q["id"],q["status"],str(len(q["tag_locations"]))) for q in dimension["row_register"]]
            for i,row in enumerate(compact):
                cells=tbl.rows[0].cells if i==0 else tbl.add_row().cells
                for c,v in zip(cells,row):c.text=v
            for h in dimension["holds"]:small.add_paragraph(h)
            small.add_paragraph("Inspect Schedule register, Other labels and full JSON dossier for original source locations. No physical quantity approved.")
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);schedule_doc=cls._zip_normalize(stream.getvalue())
            if [tuple(c.text for c in rr.cells) for rr in Document(BytesIO(schedule_doc)).tables[0].rows]!=compact:raise ValueError("Drawing schedule note read-back mismatch.")
        programme=packet.get("result") or {}
        programme_doc=None
        if programme.get("comparison_scope")=="EXPLICIT_STRUCTURED_KEY_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            data=[("Source key","Disposition","Left original row / values","Right original row / values","Literal same-name field checks")]
            data.extend(tuple(cls._text(r[k]) for k in ("key","status","left","right","literal_checks")) for r in programme["row_register"])
            loc=[("Source","Disposition","Logical row","Physical start","Physical end")]
            for kind in ("empty_rows","held_rows"):
                for side,entries in programme[kind].items():
                    loc.extend((side,kind,*(str(v) for v in entry)) for entry in entries)
            values=[("Right-only column","Authored value","Occurrences")]
            for col,counts in programme["right_only_column_values"].items():
                values.extend((col,v or "[empty]",str(n)) for v,n in sorted(counts.items()))
            sheets=[("Key comparisons",data,(45,28,90,90,60)),("Unkeyed source rows",loc,(16,18,16,16,16)),("Right-only authored values",values,(30,60,16))]
            if programme.get("calendar_date_review"):
                fields=("key","left_field","right_field","left_row","right_row","left_literal","right_literal","calendar_days","status")
                dates=[fields]+[tuple(cls._text(r[k]) for k in fields) for r in programme["calendar_date_review"]["date_checks"]]
                sheets.append(("Written date checks",dates,(50,24,24,15,15,20,20,18,35)))
            for name,rows,widths in sheets:
                ws=book.create_sheet(name)
                for i,row in enumerate(rows,1):
                    for j,v in enumerate(row,1):
                        if len(v)>32767:raise ValueError("Source value exceeds Excel cell budget; narrow the register.")
                        c=ws.cell(i,j,v);c.data_type="s";c.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:c.fill=PatternFill("solid",fgColor="214761");c.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=24 if i==1 else 50
                for j,width in enumerate(widths,1):ws.column_dimensions[get_column_letter(j)].width=width
                ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[name]=rows
        if programme.get("comparison_scope")=="CURRENT_NATIVE_RELATION_PRESENCE":
            from openpyxl.utils import get_column_letter
            native=programme["native_relation_presence"]
            specifications=[
                ("Dependency presence",("uid","name","location","summary_raw","milestone_raw","predecessor_presence","successor_presence","incoming_occurrences","outgoing_occurrences","held_incoming","held_outgoing"),native["task_register"],(12,55,32,18,18,39,39,24,24,24,24)),
                ("Authored relationships",("occurrence","source_location","predecessor_uid","successor_uid","type_code","lag_raw","lag_format_code","cross_project","state"),native["link_register"],(14,52,20,20,16,16,18,18,40)),
                ("Separate field issues",("kind","location","before","after","classification"),programme["issues"],(32,32,45,45,32))]
            for name,cols,items,widths in specifications:
                ws=book.create_sheet(name)
                data=[tuple(cols)]+[tuple(cls._text(r.get(k,"")) for k in cols) for r in items]
                for i,row in enumerate(data,1):
                    for j,v in enumerate(row,1):
                        c=ws.cell(i,j,v);c.data_type="s";c.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:c.fill=PatternFill("solid",fgColor="214761");c.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=24 if i==1 else 42
                for j,width in enumerate(widths,1):ws.column_dimensions[get_column_letter(j)].width=width
                ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[name]=data
            small=Document();small.styles["Normal"].font.name="Calibri"
            small.add_heading("Programme dependency presence — source review only",0)
            counts=native["counts"]
            small.add_paragraph(f"{native['task_count']} authored activities; {native['relationship_count']} authored dependencies.")
            small.add_paragraph(f"{counts['predecessor_presence'].get('NO_RECORDED_LOCAL_LINK',0)} activities have no recorded local predecessor; {counts['successor_presence'].get('NO_RECORDED_LOCAL_LINK',0)} have no recorded local successor.")
            small.add_paragraph("Professional method not established. Select applicable professional standard and review exceptions before considering these defects.")
            for r in native["task_register"][:8]:small.add_paragraph(f"UID {r['uid']} | {r['name']} | {r['predecessor_presence']} | {r['successor_presence']}")
            for e in packet["sources"]:small.add_paragraph(f"{Path(e['source_path']).name} | {e['source_sha256']}")
            small.add_paragraph("Complete exact source register and separate field issues are in the companion Word/Excel/JSON review.")
            for h in native["scope_limits"]:small.add_paragraph(h)
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);programme_doc=cls._zip_normalize(stream.getvalue())
            if "Professional method not established." not in " ".join(p.text for p in Document(BytesIO(programme_doc)).paragraphs):raise ValueError("Source-only programme note read-back mismatch.")

        if programme.get("comparison_scope")=="cobie_space_exact_identity_review_v1":
            from openpyxl.utils import get_column_letter
            heading="COBie spaces";ws=book.create_sheet(heading)
            data=[("Space row","COBie name","COBie floor","COBie description","External GUID","IFC STEP","IFC name","IFC long name","IFC parent storey","Identity status","Field comparison","Exact source cells / Floor row","Native relation STEP")]
            for r in programme["row_register"]:
                v=r["values"];n=r["native"] or {};p=n.get("parents",[])
                data.append((str(r["row"]),v["Name"],v["FloorName"],v["Description"],v["ExtIdentifier"],str(n.get("step_id","")),str(n.get("name") or ""),str(n.get("long_name") or ""),", ".join(str(t.get("parent_name") or "") for t in p),r["state"],cls._text(r["field_checks"]),cls._text({"Space":{k:c["cell"] for k,c in r["cells"].items()},"Floor":[x["row"] for x in r["floor_rows"]]}),", ".join(str(t["relationship_step"]) for t in p)))
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=32 if i==1 else 48
            for j,width in enumerate((12,21,24,42,29,15,21,42,24,31,53,65,24),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
            small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.55);sec.left_margin=sec.right_margin=Inches(.65)
            small.styles["Normal"].font.name="Calibri";small.styles["Normal"].font.size=Pt(10)
            small.add_heading("COBie / IFC space handover review",level=1)
            small.add_paragraph("REVIEW ONLY • Source agreement is not verified as-built identity or operating acceptance.")
            small.add_paragraph(programme["summary"])
            for source in packet["sources"]:
                small.add_paragraph(Path(source["source_path"].replace("\\","/")).name+" | SHA-256 "+source["source_sha256"])
            tbl=small.add_table(rows=1,cols=3);tbl.style="Light Shading Accent 1"
            counts=programme["counts"]["field_checks"]
            compact=[("Authored field","Agree","Differ / Hold")]+[(k.title(),str(v["AGREES"]),str(v["DIFFERS"])+" / "+str(v["HOLD"])) for k,v in counts.items()]
            for i,row in enumerate(compact):
                cells=tbl.rows[0].cells if i==0 else tbl.add_row().cells
                for c,value in zip(cells,row):c.text=value
            small.add_paragraph("See COBie spaces worksheet for every registered row, exact external GUID, IFC STEP, literal named/parent fields and missing identity or differing source values. Review both archived source documents before asset handover; no silent name substitution.")
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);cobie_doc=cls._zip_normalize(stream.getvalue())
            if [tuple(c.text for c in rr.cells) for rr in Document(BytesIO(cobie_doc)).tables[0].rows]!=compact:raise ValueError("COBie summary read-back mismatch.")
        elif programme.get("comparison_scope")=="cobie_door_exact_identity_review_v1":
            from openpyxl.utils import get_column_letter
            heading="COBie doors";ws=book.create_sheet(heading)
            data=[("Component row","COBie name","COBie type","COBie spaces","COBie description","External GUID","IFC STEP","IFC name","IFC type GUIDs","IFC room-boundary GUIDs","Identity status","Field comparison","Exact source cells / Type / Space rows","Native relation STEP")]
            for r in programme["row_register"]:
                v=r["values"];n=r["native"] or {}
                data.append((str(r["row"]),v["Name"],v["TypeName"],v["Space"],v["Description"],v["ExtIdentifier"],str(n.get("step_id","")),str(n.get("name") or ""),", ".join(str(x["target_guid"] or "") for x in n.get("type",[])),", ".join(str(x["target_guid"] or "") for x in n.get("boundary",[])),r["state"],cls._text(r["field_checks"]),cls._text({"Component":{k:c["cell"] for k,c in r["cells"].items()},"Type":[x["row"] for x in r["type_rows"]],"Space":[[x["row"] for x in group] for group in r["space_rows"]]}),cls._text({k:[x["relationship_step"] for x in n.get(k,[])] for k in ("type","container","boundary")})))
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=32 if i==1 else 55
            for j,width in enumerate((14,23,21,25,40,29,16,40,30,38,31,45,65,32),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
            small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.55);sec.left_margin=sec.right_margin=Inches(.65)
            small.styles["Normal"].font.name="Calibri";small.styles["Normal"].font.size=Pt(10)
            small.add_heading("COBie / IFC door handover review",level=1)
            small.add_paragraph("REVIEW ONLY • Source agreement is not as-built or operating acceptance.")
            small.add_paragraph(programme["summary"])
            for source in packet["sources"]:
                small.add_paragraph(Path(source["source_path"].replace("\\","/")).name+" | SHA-256 "+source["source_sha256"])
            tbl=small.add_table(rows=1,cols=3);tbl.style="Light Shading Accent 1"
            compact=[("Authored field","Agree","Differ / Hold")]+[(k.title(),str(v["AGREES"]),str(v["DIFFERS"])+" / "+str(v["HOLD"])) for k,v in programme["counts"]["field_checks"].items()]
            for i,row in enumerate(compact):
                cells=tbl.rows[0].cells if i==0 else tbl.add_row().cells
                for c,value in zip(cells,row):c.text=value
            small.add_paragraph("See COBie doors worksheet for each declared door, exact source cells, direct native type and boundary relations. Storey containment never proves room location. Different naming conventions are not themselves a defect; review original evidence.")
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);cobie_doc=cls._zip_normalize(stream.getvalue())
            if [tuple(c.text for c in rr.cells) for rr in Document(BytesIO(cobie_doc)).tables[0].rows]!=compact:raise ValueError("COBie door summary read-back mismatch.")
        elif programme.get("comparison_scope")=="IFC_COMPLETE_SPACE_PROFILE_TAKEOFF_V1":
            from openpyxl.utils import get_column_letter
            from decimal import Decimal, ROUND_HALF_UP
            heading="Space profile takeoff";ws=book.create_sheet(heading)
            cols=("IFC GUID","Room","IFC STEP space","Profile STEP","Profile type","Geometry status","Outer m²","Void m²","Measured profile m²","GSA authored literal (m² if verified)","COBie GUID state","COBie row","COBie room","COBie floor","COBie GrossArea literal","COBie NetArea literal","COBie declared unit","Profile minus GSA m² (diagnostic)","Profile minus COBie gross m² (diagnostic)","Profile minus COBie net m² (diagnostic)","Basis hold","IFC quantity / COBie cell refs")
            data=[cols]
            for row in programme["row_register"]:
                measure=[float(Decimal(row[k]).quantize(Decimal("0.001"),rounding=ROUND_HALF_UP)) if row.get(k) is not None else "" for k in ("outer_m2","voids_m2","profile_area_m2")]
                data.append((row["guid"],str(row["room"]),str(row["space_step"]),str(row.get("profile_step","")),row.get("profile_type",""),row["status"],*measure,cls._text(row["gsa_source_quantities"]),row["cobie_state"],str(row["cobie_source_row"] or ""),str(row["cobie_room"] or ""),str(row["cobie_floor"] or ""),"" if row["cobie_gross_literal"] is None else cls._text(row["cobie_gross_literal"]),"" if row["cobie_net_literal"] is None else cls._text(row["cobie_net_literal"]),str(row.get("cobie_unit") or ""),str(row.get("geometric_minus_gsa_m2") or ""),str(row.get("geometric_minus_cobie_gross_m2") or ""),str(row.get("geometric_minus_cobie_net_m2") or ""),row["area_basis_comparison"],cls._text([row["gsa_source_quantities"],[x["cells"] for x in row["cobie_rows"]]])))
            check=[]
            for i,row in enumerate(data,1):
                expected_row=[]
                for j,v in enumerate(row,1):
                    numeric=i>1 and j in (7,8,9) and v!=""
                    cell=ws.cell(i,j,v if numeric else str(v))
                    if numeric:cell.number_format="0.000"
                    else:cell.data_type="s"
                    expected_row.append(str(v) if not numeric or v!=int(v) else str(int(v)))
                    cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                check.append(tuple(expected_row))
            for j in range(1,len(cols)+1):ws.column_dimensions[get_column_letter(j)].width=25 if j<=16 else 48
            ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=check
            missing=book.create_sheet("Unmatched COBie")
            data=[("Row","GUID","Room","GrossArea literal","NetArea literal","Source cells")]+[(str(r["row"]),str(r["values"]["ExtIdentifier"]),str(r["values"]["Name"]),cls._text(r["values"]["GrossArea"]),cls._text(r["values"]["NetArea"]),cls._text(r["cells"])) for r in programme["unmatched_cobie_rows"]]
            for i,row in enumerate(data,1):
                for j,v in enumerate(row,1):
                    cell=missing.cell(i,j,v);cell.data_type="s"
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
            expected["Unmatched COBie"]=data
            small=Document();small.add_heading("Complete IFC space profile takeoff — review only",level=1)
            small.add_paragraph(programme["summary"])
            small.add_paragraph("Editable areas are rounded to 0.001 m² for presentation; exact analytic values and source links retained in the JSON dossier. GSA and COBie source literals are not interchangeable area definitions.")
            for source in packet["sources"]:small.add_paragraph(Path(source["source_path"].replace("\\","/")).name+" | SHA-256 "+source["source_sha256"])
            small.add_paragraph("COBie Facility authored area basis: "+cls._text(programme["cobie_facility_area_basis"]))
            for hold in programme["holds"]:small.add_paragraph(hold)
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);cobie_doc=cls._zip_normalize(stream.getvalue())
        elif programme.get("comparison_scope")=="XER_AUTHORED_SOURCE_INVENTORY_V1":
            cobie_doc=None
            from openpyxl.utils import get_column_letter
            from src.application.services.xer_source_inventory import literal_bytes
            def xer_sheet(title,data):
                ws=book.create_sheet(title)
                for i,row in enumerate(data,1):
                    for j,value in enumerate(row,1):
                        if not isinstance(value,str) or len(value)>32000:raise ValueError("XER editable source cell budget exceeded.")
                        cell=ws.cell(i,j,value);cell.data_type="s"
                        if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                for j in range(1,len(data[0])+1):ws.column_dimensions[get_column_letter(j)].width=22 if j<=4 else 30
                ws.freeze_panes="E2";ws.auto_filter.ref=ws.dimensions;expected[title]=data
            manifest=programme["source_manifest"]
            xer_sheet("XER source framing",[("Line","Marker","Byte start","Byte end exclusive","Line SHA256","Exact original framing fields hex")]+[(str(r["line"]),r["marker"],str(r["byte_span"][0]),str(r["byte_span"][1]),r["raw_line_sha256"],cls._text(r["source_fields_hex"])) for r in manifest["framing"]])
            chunks=[("Table","Source line","Field index zero based","Field name","Chunk index","Chunk count","Byte start","Byte end exclusive","Disposition","Exact bytes hex")]
            for table,t in programme["source_tables"].items():
                data=[("Source line","Byte start","Byte end exclusive","Line SHA256",*t["fields"])]
                for r in t["rows"]:
                    v=[];pos=r["byte_span"][0]+3
                    for i,value in enumerate(r["values"]):
                        b=literal_bytes(value)
                        if isinstance(value,dict) or len(b)>30000:
                            state=value["status"] if isinstance(value,dict) else "LONG_LITERAL_SOURCE_BYTES"
                            v.append("[Exact bytes in XER byte chunks]")
                            pieces=[b[k:k+15000] for k in range(0,len(b),15000)]
                            for j,piece in enumerate(pieces):
                                a=pos+j*15000;chunks.append((table,str(r["line"]),str(i),t["fields"][i],str(j),str(len(pieces)),str(a),str(a+len(piece)),state,piece.hex()))
                        else:v.append(value)
                        pos+=len(b)+1
                    v.extend(["[MISSING TRAILING SOURCE FIELD]"]*(len(t["fields"])-len(v)))
                    data.append((str(r["line"]),str(r["byte_span"][0]),str(r["byte_span"][1]),r["raw_line_sha256"],*v))
                xer_sheet("XER "+table,data)
            xer_sheet("XER byte chunks",chunks)
        elif programme.get("comparison_scope") in ("IFC_DISTRIBUTION_AUTHORED_REGISTER_V1","IFC_MATERIAL_ASSIGNMENT_SOURCE_REGISTER_V1"):
            from openpyxl.utils import get_column_letter
            def sheet(title,data):
                ws=book.create_sheet(title)
                for i,row in enumerate(data,1):
                    for j,value in enumerate(row,1):
                        cell=ws.cell(i,j,value);cell.data_type="s"
                        if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                for j in range(1,len(data[0])+1):ws.column_dimensions[get_column_letter(j)].width=22 if j<=3 else 45
                ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[title]=data
            material=programme.get("comparison_scope")=="IFC_MATERIAL_ASSIGNMENT_SOURCE_REGISTER_V1"
            if material:
                columns=("step","role","guid","class","name","description","tag","direct_source_state","direct_material_links","direct_literal_material_names","type_links","type_attached_material_links","effective_material","source_statement_sha256")
                data=[columns]+[tuple(cls._text(x[k]) for k in columns) for x in programme["row_register"]]
                sheet("Material assignment register",data)
                columns=("step","class","material_definition_scope","source_name","literal_material_names","authored_length_fields","length_unit_source","source_statement_sha256")
                data=[columns]+[tuple(cls._text(x[k]) for k in columns) for x in programme["material_definitions"]]
                sheet("Material definitions",data)
                sheet("Original length unit",[("Source field","Literal value")]+[(k,cls._text(v)) for k,v in programme["source_length_unit"].items()])
            else:
                columns=("step","guid","class","name","description","object_type","tag","type_links","container_links","system_properties","owned_port_links","formal_system_membership","source_statement_sha256")
                data=[columns]+[tuple(cls._text(x[k]) for k in columns) for x in programme["row_register"]]
                sheet("Distribution register",data)
            cobie_doc=None
            for category,rows in programme["source_categories"].items():
                header=("STEP","Authored IFC class","Statement SHA256","Exact original STEP statement","Exact named authored fields and refs") if material else ("STEP","Authored IFC class","Statement SHA256","Exact selected literal fields and refs")
                data=[header]+[tuple(cls._text(v) for v in r) for r in rows]
                if any(len(v)>32000 for row in data for v in row):raise ValueError("IFC source row exceeds editable cell budget.")
                sheet("Src "+category,data)
        elif programme.get("comparison_scope")=="COBIE_COMPONENT_DIRECT_TYPE_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            heading="COBie component types";ws=book.create_sheet(heading)
            data=[("Component row","Component GUID","COBie type name","COBie Type GUID","IFC type GUID","IFC STEP occurrence","IFC STEP type relation","Identity status","Type reference comparison","Exact source cells / Type row")]
            for r in programme["row_register"]:
                v=r["values"];n=r["native"] or {};t=r["type_rows"]
                data.append((str(r["row"]),v["ExtIdentifier"],v["TypeName"],", ".join(x["values"]["ExtIdentifier"] for x in t),", ".join(x["target_guid"] for x in n.get("type",[])),str(n.get("step_id","")),", ".join(str(x["relationship_step"]) for x in n.get("type",[])),r["state"],r["field_checks"]["type"],cls._text({"Component":{k:c["cell"] for k,c in r["cells"].items()},"Type":[{"row":x["row"],"cells":{k:c["cell"] for k,c in x["cells"].items()}} for x in t]})))
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=32 if i==1 else 48
            for j,width in enumerate((15,29,24,30,30,19,22,28,29,65),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
            small=Document();small.add_heading("COBie / IFC component type review",level=1)
            small.add_paragraph("REVIEW ONLY. No governing source selected, no room or asset operating acceptance.")
            small.add_paragraph(programme["summary"])
            for source in packet["sources"]:small.add_paragraph(Path(source["source_path"].replace("\\","/")).name+" | SHA-256 "+source["source_sha256"])
            small.add_paragraph("Review every source-linked type reference in the COBie component types worksheet. The source SHA and exact STEP/worksheet positions remain in the JSON dossier.")
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);cobie_doc=cls._zip_normalize(stream.getvalue())
            if "REVIEW ONLY" not in " ".join(p.text for p in Document(BytesIO(cobie_doc)).paragraphs):raise ValueError("Component type summary read-back mismatch.")
        elif programme.get("comparison_scope")=="IFC_WORKBOOK_QUANTITY_REGISTER_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            heading="Quantity register";ws=book.create_sheet(heading)
            data=[("Source row","Element GUID","Workbook literal","Workbook SI","IFC authored SI","Delta SI","SI unit","Disposition","Exact cells","IFC STEP product / quantity")]
            for r in programme["row_register"]:
                n=r["native"] or {}
                data.append((str(r["row"]),str(r["guid"] if r["guid"] is not None else ""),str(r["quantity"] if r["quantity"] is not None else ""),str(r["workbook_si"] or ""),str(n.get("normalized_value") or ""),str(r["difference_si"] or ""),programme["unit"],r["state"],r["id_cell"]+" / "+r["quantity_cell"]+" / "+programme["unit_location"],str(r["model_step"] or "")+" / "+str(n.get("quantity_step") or "")))
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=30
            for j,width in enumerate((14,29,20,22,24,24,14,38,40,26),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
            small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.55);sec.left_margin=sec.right_margin=Inches(.65)
            small.add_heading("IFC / workbook authored quantity reconciliation",level=1)
            small.add_paragraph("REVIEW ONLY — not physical measurement or approved contractual BOQ.")
            small.add_paragraph(programme["summary"])
            small.add_paragraph("Selected source relation: "+cls._text(programme["selection"]))
            small.add_paragraph("Unit: "+programme["literal_unit"]+" at "+programme["unit_location"]+" | Tolerance: "+programme["tolerance_si"]+" "+programme["unit"])
            small.add_paragraph("Matched-only totals: "+cls._text(programme["totals"]))
            for source in packet["sources"]:small.add_paragraph(Path(source["source_path"].replace("\\","/")).name+" | SHA-256 "+source["source_sha256"])
            small.add_paragraph("Review unmatched IDs and difference rows. Actual measurement and method equivalence remain unverified.")
            stream=BytesIO();small.save(stream);cobie_doc=cls._zip_normalize(stream.getvalue())
            if not any(programme["summary"]==p.text for p in Document(BytesIO(cobie_doc)).paragraphs):raise ValueError("Quantity note read-back mismatch.")
        else:cobie_doc=None
        if programme.get("native_revision_source_register") is not None:
            from openpyxl.utils import get_column_letter
            reg=programme["native_revision_source_register"]
            tables=[("Native revision rows",("table","native_id","state","prior","current","changed_fields"),reg["rows"]),
                    ("Native field changes",("table","native_id","field","prior_line","current_line","before","after"),reg["changed_fields"])]
            for heading,cols,records in tables:
                data=[cols]+[tuple(cls._text(r.get(k,"")) for k in cols) for r in records]
                if any(len(v)>32000 for row in data for v in row):raise ValueError("Native programme revision row exceeds editable cell bound.")
                ws=book.create_sheet(heading)
                for i,row in enumerate(data,1):
                    for j,v in enumerate(row,1):
                        cell=ws.cell(i,j,v);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                for j in range(1,len(cols)+1):ws.column_dimensions[get_column_letter(j)].width=26 if j<=3 else 45
                ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
        if programme.get("comparison_scope")=="PRINTED_NATIVE_PROGRAMME_LABEL_REVIEW":
            from openpyxl.utils import get_column_letter
            heading="Printed programme";ws=book.create_sheet(heading)
            data=[("Printed row","Exact print label","Disposition","Native UID candidates","XML recorded fields (candidate only)","PDF page / native char range","Exact PDF position")]
            for r in programme["printed_rows"]:
                b=r["label_source"]
                data.append((str(r["row"]),r["printed_label"],r["state"],", ".join(x["uid"] for x in r["candidates"]),cls._text(r["candidates"]),f'{r["page_no"]} / {b["char_start"]}:{b["char_end_exclusive"]}',cls._text(b["native_bbox"])))
            for i,row in enumerate(data,1):
                for j,value in enumerate(row,1):
                    cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=28 if i==1 else 75
            for j,width in enumerate((14,44,29,24,80,27,46),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
            if programme.get("timeline_review",{}).get("status")=="VISUAL_WEEK_BAND_REVIEW_ONLY":
                ev=programme["timeline_review"]["evidence"]
                tabs={"Week-band review":[("Printed row","Exact label","Week-band disposition","Narrowed UID candidates","Visual spans / candidate UIDs","Native UIDs held across omitted weeks","Exact render SHA-256")],
                      "Week anchors":[("Week starting Monday","Authored week label / chars / position","Authored day label / chars / position","Missing week dates retained")]}
                for r in programme["printed_rows"]:
                    t=r.get("timeline_review")
                    if t:tabs["Week-band review"].append((str(r["row"]),r["printed_label"],t["status"],", ".join(t["candidate_uids"]),cls._text(t["spans"]),", ".join(t["uncompared_native_uids"]),ev["render_sha256"]))
                for w in ev["axis"]["weeks"]:
                    tabs["Week anchors"].append((w["week_monday"],cls._text(w["week_label"]),cls._text(w["day_label"]),", ".join(ev["axis"]["omitted_weeks"])))
                for heading,rows in tabs.items():
                    ws=book.create_sheet(heading)
                    for i,row in enumerate(rows,1):
                        for j,value in enumerate(row,1):
                            cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                            if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                        ws.row_dimensions[i].height=32 if i==1 else 85
                    for j,width in enumerate((20,43,45,37,95,32,72)[:len(rows[0])],1):ws.column_dimensions[get_column_letter(j)].width=width
                    ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=rows
            small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.55);sec.left_margin=sec.right_margin=Inches(.65)
            small.styles["Normal"].font.name="Calibri";small.styles["Normal"].font.size=Pt(10)
            small.add_heading("Printed and native programme review",level=1)
            small.add_paragraph("REVIEW ONLY • Name candidates do not establish activity identity, dates, float, critical path or an approved baseline.")
            small.add_paragraph(programme["summary"])
            for source in packet["sources"]:
                small.add_paragraph(Path(source["source_path"].replace("\\","/")).name+" | "+source["location"]+" | SHA-256 "+source["source_sha256"])
            tbl=small.add_table(rows=1,cols=2);tbl.style="Light Shading Accent 1"
            compact=[("Disposition","Printed rows"),("Unique exact name candidates",str(programme["counts"].get("UNIQUE_NAME_CANDIDATE",0))),("Ambiguous names",str(programme["counts"].get("HOLD_AMBIGUOUS_NAME",0))),("Name absent from XML",str(programme["counts"].get("HOLD_NO_EXACT_NAME",0)))]
            if programme.get("timeline_review"):
                compact.extend([("Ambiguous rows narrowed by visible week bands",str(programme["timeline_review"]["narrowed_ambiguous_rows"])),("Ambiguous rows still held",str(programme["timeline_review"]["held_ambiguous_rows"]))])
            for i,row in enumerate(compact):
                cells=tbl.rows[0].cells if i==0 else tbl.add_row().cells
                for c,value in zip(cells,row):c.text=value
            small.add_paragraph("Review the Printed programme worksheet for the full row register, literal labels, candidate native UIDs, recorded dates and exact PDF coordinates. Open both archived originals to establish task identity and reconcile calendar and time-bar evidence. No programme change has been made.")
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);programme_doc=cls._zip_normalize(stream.getvalue())
            if [tuple(c.text for c in rr.cells) for rr in Document(BytesIO(programme_doc)).tables[0].rows]!=compact:raise ValueError("Programme print summary read-back mismatch.")
        if programme.get("comparison_scope")=="CURRENT_MPP_NATIVE_AND_CONVERTED_SEPARATE":
            from openpyxl.utils import get_column_letter
            for key,heading,columns in (
                ("native_task_register","Native Tasks",("uid","native_id","converted_name_review_only","scheduled_start","scheduled_finish","scheduled_duration_tenths_minute","duration_format_code","remaining_duration_tenths_minute","percent_complete_raw","calendar_uid_raw","total_slack_tenths_minute","fixed_data_offset","record_sha256")),
                ("native_dependency_register","Native Dependencies",("uid","predecessor_uid","successor_uid","relation_type_code","lag_raw","lag_unit_code","meta_offset","data_offset","record_sha256")),
                ("native_calendar_register","Native Calendar Links",("uid","base_uid","resource_uid","offset","fixed_meta_offset","record_sha256"))):
                data=[columns]+[tuple(cls._text(row[c]) if row[c] is not None else "NOT CAPTURED" for c in columns) for row in programme[key]]
                ws=book.create_sheet(heading)
                for i,row in enumerate(data,1):
                    for j,value in enumerate(row,1):
                        cell=ws.cell(i,j,value);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=32 if i==1 else 28
                for i,column in enumerate(columns,1):ws.column_dimensions[get_column_letter(i)].width=70 if column=="record_sha256" else 44 if column=="converted_name_review_only" else 24
                ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[heading]=data
            small=Document();sec=small.sections[0];sec.top_margin=sec.bottom_margin=Inches(.55);sec.left_margin=sec.right_margin=Inches(.65)
            small.styles["Normal"].font.name="Calibri";small.styles["Normal"].font.size=Pt(10)
            small.add_heading("Programme source review — current MPP",level=1)
            small.add_paragraph("REVIEW ONLY • No independently calculated float, critical path, delay or approved baseline.")
            small.add_paragraph(programme["summary"])
            small.add_paragraph("Source: "+packet["sources"][0]["source_path"]+" | exact native reader receipt and offsets in Excel and JSON.")
            table=small.add_table(rows=1,cols=3);table.style="Light Shading Accent 1"
            n,d=programme["native_record_counts"],programme["converted_record_counts"]
            items=[("Recorded population","Native source records","Converted review only"),
                   ("Task records (includes summaries)",str(n["task_records"]),str(d["task_records"])),
                   ("Dependency records",str(n["active_dependency_records"]),str(d["dependency_records"])),
                   ("Calendar link / calendar records",str(n["calendar_link_records"]),str(d["calendar_records"])),
                   ("Total slack values",str(programme["total_slack_source_disposition"]["native_literal_count"]),str(d["total_slack_values"]))]
            for i,rr in enumerate(items):
                cells=table.rows[0].cells if i==0 else table.add_row().cells
                for c,value in zip(cells,rr):c.text=value
            small.add_heading("What requires engineer review",level=2)
            s=programme["total_slack_source_disposition"]
            small.add_paragraph("Total slack source: "+s["status"].replace("_"," ").lower()+". Do not treat the converted values as native.")
            small.add_paragraph("Native duration-format values not captured: "+str(programme["native_duration_format_missing_count"])+". No working-day conversion inferred.")
            small.add_paragraph("Converted-only calendar IDs: "+(", ".join(programme["derivative_only_calendar_ids"]) or "None")+". Calendar semantics and applicability remain unverified.")
            for issue in programme["issues"][:8]:
                if issue["kind"] not in ("TOTAL_SLACK_SOURCE_DISPOSITION","CONVERTED_FLOAT_NOT_NATIVE","NATIVE_DURATION_FORMAT_NOT_CAPTURED","CALENDAR_IDENTITY_DIFFERENCE"):
                    small.add_paragraph(issue["kind"].replace("_"," ").title()+": "+issue["location"]+" — review the exact source.")
            if len(programme["issues"])>8:small.add_paragraph("Additional issues in the complete register.")
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);programme_doc=cls._zip_normalize(stream.getvalue())
            if [tuple(c.text for c in rr.cells) for rr in Document(BytesIO(programme_doc)).tables[0].rows]!=items:raise ValueError("Programme summary read-back mismatch")
        linked_doc=None
        linked=packet.get("result") or {}
        if linked.get("comparison_scope")=="SELECTED_LINKED_EVIDENCE_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            specifications=[
                ("Evidence sources",["source_number","status","source_path","location","quote","classification","source_sha256"],linked["source_register"],[12,30,38,32,90,34,68]),
                ("Evidence groups",["topic","review_question","sources","status"],linked["groups"],[32,78,22,44]),
                ("Written arithmetic",["title","status","operation","operands","expected","computed","unit","difference","basis"],linked["arithmetic_checks"],[38,43,18,70,56,16,12,16,65]),
                ("Literal differences",["title","status","left","right","authority_statement","basis"],linked["comparisons"],[36,40,55,55,55,60]),
                ("Candidate relationships",["type","status","left","right","authority","link_id"],linked["candidate_relationships"],[45,24,60,60,60,65]),
                ("Review holds",["hold"],[{"hold":x} for x in linked["holds"]],[100])]
            for name,columns,items,widths in specifications:
                ws=book.create_sheet(name);rows=[tuple(columns)]+[tuple(cls._text(x.get(k,"")) for k in columns) for x in items]
                for i,row in enumerate(rows,1):
                    for j,v in enumerate(row,1):
                        c=ws.cell(i,j,v);c.data_type="s";c.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:c.fill=PatternFill("solid",fgColor="214761");c.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=24 if i==1 else 65
                for j,width in enumerate(widths,1):ws.column_dimensions[get_column_letter(j)].width=width
                ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[name]=rows
            small=Document();small.styles["Normal"].font.name="Calibri"
            small.add_heading("Linked engineering evidence — review only",0)
            small.add_paragraph(linked["summary"])
            small.add_paragraph("No scope precedence, physical quantity, payment or compliance certification.")
            for e in linked["source_register"]:
                if e["status"]=="HOLD":small.add_paragraph(f"Source {e['source_number']}: HELD — {e['reason']}")
                else:
                    small.add_paragraph(f"Source {e['source_number']}: {Path(e['source_path']).name} | {e['location']}")
                    small.add_paragraph(e["quote"])
            for c in linked["arithmetic_checks"]:
                small.add_paragraph(c["title"]+": "+(c["computed"]+" "+c["unit"]+"; difference "+c["difference"] if c["status"]!="HOLD" else c["reason"]))
            small.add_heading("Engineer review holds",1)
            for h in linked["holds"]:small.add_paragraph(h)
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);linked_doc=cls._zip_normalize(stream.getvalue())
            if linked["summary"] not in [p.text for p in Document(BytesIO(linked_doc)).paragraphs]:raise ValueError("Linked review note read-back mismatch.")
        payment_doc=None
        payment=packet.get("result") or {}
        if payment.get("comparison_scope")=="NATIVE_PROPOSAL_MEASUREMENT_PAYMENT_REVIEW_V1":
            from openpyxl.utils import get_column_letter
            cols=("item","code","section","description","authored_tender_quantity","authored_unit","review_normalized_quantity","review_unit","method_unit","actual_payable_quantity","payment_status")
            records=[tuple(cols)]+[tuple("HELD — NOT MEASURED" if k=="actual_payable_quantity" and r.get(k) is None else cls._text(r.get(k,"")) for k in cols) for r in payment["row_register"]]
            holdrows=[("Method / evidence requirement","Status")]+[(v,"REVIEW REQUIRED") for v in payment["method_steps"]]+[(payment["scope_difference"],"SCOPE HOLD")]+[(h,"MISSING OR UNVERIFIED") for h in payment["holds"]]
            for sheet,rows,widths in (("Payment basis",records,(12,24,14,45,22,18,24,18,18,28,40)),("Payment controls",holdrows,(100,30))):
                ws=book.create_sheet(sheet)
                for i,row in enumerate(rows,1):
                    for j,v in enumerate(row,1):
                        c=ws.cell(i,j,v);c.data_type="s";c.alignment=Alignment(vertical="top",wrap_text=True)
                        if i==1:c.fill=PatternFill("solid",fgColor="214761");c.font=Font(color="FFFFFF",bold=True)
                    ws.row_dimensions[i].height=25 if i==1 else 58
                for j,width in enumerate(widths,1):ws.column_dimensions[get_column_letter(j)].width=width
                ws.freeze_panes="B2";ws.auto_filter.ref=ws.dimensions;expected[sheet]=rows
            small=Document();small.styles["Normal"].font.name="Calibri"
            small.add_heading("Measurement and payment basis — review only",0)
            small.add_paragraph(payment["summary"]);small.add_paragraph(payment["scope_difference"])
            for r in payment["row_register"]:
                small.add_paragraph(f"Issued: {r['authored_tender_quantity']} {r['authored_unit']} | normalized for review: {r['review_normalized_quantity']} {r['review_unit']} | actual payable quantity: HELD.")
            small.add_heading("Exact selected evidence",1)
            for e in packet["sources"]:small.add_paragraph(f"{Path(e['source_path']).name} | {e['location']} | {e['quote']}")
            for ref in packet["references"]:small.add_paragraph(f"{ref['code']} | edition {ref['edition']} | {ref['locator']}")
            small.add_heading("Method and missing evidence",1)
            for h in payment["method_steps"]+payment["holds"]:small.add_paragraph(h)
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);payment_doc=cls._zip_normalize(stream.getvalue())
            if payment["summary"] not in [p.text for p in Document(BytesIO(payment_doc)).paragraphs]:raise ValueError("Payment draft read-back mismatch.")
        estimate_doc=None
        est=packet.get("result") or {}
        if est.get("comparison_scope")=="TXDOT_RECORDED_ENGINEER_ESTIMATE_V1" and packet.get("estimate_presentation"):
            from decimal import Decimal
            from openpyxl.utils import get_column_letter
            cols=("item_sequence","bid_code","description","unit","quantity","rate_per_unit","extension","currency","source_row","source_line_start","source_line_end","rate_basis","commercial_adjustment")
            ws=book.create_sheet("Estimate");records=[cols]+[tuple(r[k] for k in cols) for r in est["row_register"]]
            readback=[]
            for i,row in enumerate(records,1):
                line=[]
                for j,value in enumerate(row,1):
                    numeric=i>1 and cols[j-1] in ("quantity","rate_per_unit","extension")
                    if numeric:
                        d=Decimal(value);candidate=int(d) if d==d.to_integral_value() else float(d)
                        if Decimal(str(candidate))!=d:raise ValueError("Estimate number exceeds exact editable spreadsheet precision.")
                        cell=ws.cell(i,j,candidate);cell.number_format="0.000###" if cols[j-1]=="quantity" else "#,##0.00####"
                        line.append(str(candidate))
                    else:
                        v=cls._text(value);cell=ws.cell(i,j,v);cell.data_type="s";line.append(v)
                    cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                readback.append(tuple(line))
                ws.row_dimensions[i].height=28 if i==1 else 36
            for j,width in enumerate((14,15,46,12,18,18,19,12,13,15,15,32,24),1):ws.column_dimensions[get_column_letter(j)].width=width
            ws.freeze_panes="E2";ws.auto_filter.ref=ws.dimensions;expected["Estimate"]=readback
            controls=[("Field","Value"),("Project ID",est["project_id"]),("Source letting date",est["source_let_date"]),("Currency",est["currency"]),("Checked subtotal",est["subtotal"]),("Recorded sealed estimate",est["recorded_sealed_estimate"]),("Difference",est["difference"]),("Rounding",est["rounding"])]+[("Hold",x) for x in est["holds"]]
            ws=book.create_sheet("Estimate controls")
            for i,row in enumerate(controls,1):
                for j,v in enumerate(row,1):
                    cell=ws.cell(i,j,v);cell.data_type="s";cell.alignment=Alignment(vertical="top",wrap_text=True)
                    if i==1:cell.fill=PatternFill("solid",fgColor="214761");cell.font=Font(color="FFFFFF",bold=True)
                ws.row_dimensions[i].height=40 if i>1 else 25
            ws.column_dimensions["A"].width=28;ws.column_dimensions["B"].width=100;expected["Estimate controls"]=controls
            small=Document();small.styles["Normal"].font.name="Calibri"
            small.add_heading("Recorded engineer estimate — review only",0)
            small.add_paragraph(est["summary"]);small.add_paragraph(est["rounding"])
            small.add_paragraph("Editable Estimate workbook contains every item, quantity, unit, supplied rate, extension and exact source row. JSON preserves original numeric literals.")
            small.add_heading("Selected source and method",1)
            for e in packet["sources"]:small.add_paragraph(f"{Path(e['source_path']).name} | {e['location']} | {e['source_sha256']}")
            for ref in packet["references"]:small.add_paragraph(f"{ref['code']} | edition {ref['edition']} | {ref['locator']}")
            small.add_heading("Engineer review holds",1)
            for h in est["holds"]:small.add_paragraph(h)
            small.core_properties.author="SerapeumAI";stream=BytesIO();small.save(stream);estimate_doc=cls._zip_normalize(stream.getvalue())
            if est["summary"] not in [p.text for p in Document(BytesIO(estimate_doc)).paragraphs]:raise ValueError("Estimate note read-back mismatch.")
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
        if linked_doc is not None:results["linked_evidence_note.docx"]=linked_doc
        if payment_doc is not None:results["payment_basis_note.docx"]=payment_doc
        if estimate_doc is not None:results["estimate_note.docx"]=estimate_doc
        if scope_doc is not None:results["scope_review.docx"]=scope_doc
        if concise is not None:results["bid_impact_note.docx"]=concise
        if dimension_doc is not None:results["dimension_chain_note.docx"]=dimension_doc
        if schedule_doc is not None:results["drawing_schedule_note.docx"]=schedule_doc
        if programme_doc is not None:results["programme_source_review.docx"]=programme_doc
        if cobie_doc is not None:results["quantity_register_review.docx" if programme.get("comparison_scope")=="IFC_WORKBOOK_QUANTITY_REGISTER_REVIEW_V1" else "cobie_space_review.docx"]=cobie_doc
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
