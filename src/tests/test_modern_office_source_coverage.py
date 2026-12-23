"""Native Office source-location and coverage fixtures; no proprietary data."""
import json
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from docx import Document
from pptx import Presentation
from pptx.util import Inches
from openpyxl import Workbook
from openpyxl.worksheet.formula import ArrayFormula
from PIL import Image

from src.tests.test_real_legacy_office import run_ingest
from src.infra.persistence.original_archive import sha256_file


def test_native_office_regions_and_stale_dimensions(tmp_path):
    image=tmp_path/"visual.png"
    Image.new("RGB",(50,50),"white").save(image)
    root=tmp_path/"project"
    root.mkdir()

    book=root/"Cost.xlsx"
    wb=Workbook()
    ws=wb.active
    ws.title="BOQ"
    ws["A1"]="Concrete"
    ws["B1"]=2
    ws["C1"]="=B1*3"
    ws["D3"]=ArrayFormula("D3:D4","=B1:B2*2")
    ws["A7"]="OUTSIDE_STALE_DIMENSION"
    hidden=wb.create_sheet("Hidden evidence")
    hidden.sheet_state="hidden"
    hidden["B2"]=500
    from openpyxl.drawing.image import Image as XLImage
    ws.add_image(XLImage(image),"F1")
    wb.save(book)
    # Explicit source cache and deliberately stale dimension are independent
    # XML fixture assertions, not an openpyxl calculation result.
    ns="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    replacement=tmp_path/"repack.xlsx"
    with zipfile.ZipFile(book) as src, zipfile.ZipFile(replacement,"w") as dst:
        for entry in src.infolist():
            data=src.read(entry.filename)
            if entry.filename=="xl/worksheets/sheet1.xml":
                tree=ET.fromstring(data)
                tree.find(ns+"dimension").set("ref","A1:C1")
                for cell in tree.iter(ns+"c"):
                    if cell.get("r")=="C1":
                        cell.find(ns+"v").text="6"
                data=ET.tostring(tree,encoding="utf-8",xml_declaration=True)
            dst.writestr(entry,data)
    replacement.replace(book)

    word=root/"Specification.docx"
    doc=Document()
    doc.add_paragraph("BODY-CONCRETE-COVER")
    doc.sections[0].header.paragraphs[0].text="HEADER-REVISION-C"
    doc.sections[0].footer.paragraphs[0].text="FOOTER-PROJECT-ONLY"
    table=doc.add_table(rows=2,cols=2)
    table.cell(0,0).text="Cover"
    table.cell(0,1).text="40 mm"
    # Publisher documents use native no-break hyphens in engineering durations.
    # A formatting tab-stop declaration must not be emitted as a text tab.
    from docx.oxml import OxmlElement
    paragraph=table.cell(1,0).paragraphs[0]
    paragraph.paragraph_format.tab_stops.add_tab_stop(Inches(1))
    run=paragraph.add_run("6")
    run._r.append(OxmlElement("w:noBreakHyphen"))
    run.add_text("Hour")
    table.cell(1,1).text="Strength"
    doc.add_picture(str(image))
    doc.save(word)

    deck=root/"Sequence.pptx"
    prs=Presentation()
    slide=prs.slides.add_slide(prs.slide_layouts[6])
    tx=slide.shapes.add_textbox(Inches(1),Inches(1),Inches(3),Inches(1))
    tx.text_frame.text="SEQUENCE-ALPHA"
    shape=slide.shapes.add_table(1,2,Inches(1),Inches(2),Inches(4),Inches(1))
    shape.table.cell(0,0).text="Pour"
    shape.table.cell(0,1).text="Monday"
    slide.notes_slide.notes_text_frame.text="NOTE-VERIFY-ACCESS"
    slide.shapes.add_picture(str(image),Inches(1),Inches(4))
    prs.save(deck)
    sources=[book,word,deck]
    original={p:sha256_file(p) for p in sources}
    db=run_ingest(root,sources)
    try:
        def metadata(p):
            row=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=?",(original[p],)).fetchone()
            assert row[0]=="PARTIAL",row
            assert sha256_file(p)==original[p]
            archived=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(original[p],)).fetchone()[0]
            assert sha256_file(Path(db.root_dir)/archived)==original[p]
            return json.loads(row[1])
        rows={(r[0],r[1]):json.loads(r[2]) for r in db.execute("SELECT sheet_name,row_index,raw_data_json FROM register_rows WHERE file_version_id=?",(original[book],)).fetchall()}
        assert rows[("BOQ",1)]["col_3"]=={"formula":"=B1*3","cached_value":6,"status":"CACHE_UNVERIFIED"}
        array=rows[("BOQ",3)]["col_4"]
        assert array["formula"]["kind"]=="ArrayFormula" and array["formula"]["attributes"]["ref"]=="D3:D4"
        assert array["formula"]["attributes"]["text"]=="=B1:B2*2" and array["cached_value"] is None
        assert rows[("BOQ",7)]["col_1"]=="OUTSIDE_STALE_DIMENSION"
        assert rows[("Hidden evidence",2)]["col_2"]==500
        assert any("drawings" in h.lower() for h in metadata(book)["coverage_holds"])
        pages=[(r[0],json.loads(r[1])) for r in db.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?",(original[word],)).fetchall()]
        assert any(t=="HEADER-REVISION-C" and m["location_kind"]=="header" and "header1.xml" in m["location"] for t,m in pages)
        assert any(t=="FOOTER-PROJECT-ONLY" and m["location_kind"]=="footer" for t,m in pages)
        assert any("Cell 2: 40 mm" in t and m["location"]=="Table 1, row 1" for t,m in pages)
        assert any(t=="Cell 1: 6-Hour\nCell 2: Strength" and m["location"]=="Table 1, row 2" for t,m in pages)
        assert any("visual content" in h for h in metadata(word)["coverage_holds"])
        row=db.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?",(original[deck],)).fetchone()
        regions=json.loads(row[1])["logical_regions"]
        assert any(r["kind"]=="text" and r["shape_id"]==tx.shape_id and r["text"]=="SEQUENCE-ALPHA" for r in regions)
        assert any(r["kind"]=="table_row" and r["shape_id"]==shape.shape_id and r["cells"]==["Pour","Monday"] for r in regions)
        assert any(r["kind"]=="speaker_notes" and r["text"]=="NOTE-VERIFY-ACCESS" for r in regions)
        assert any("visual content" in h for h in metadata(deck)["coverage_holds"])
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        print("OFFICE_NATIVE_SOURCE_REGIONS",len(rows),len(pages),len(regions),"with exact formula caches and explicit visual holds")
    finally:
        db.close_all_connections()
