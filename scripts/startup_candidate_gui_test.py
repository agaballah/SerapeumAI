"""Automated UI interaction on the hosted Windows runner; not a clean-user VM."""
import json
import atexit
import hashlib
import os
import re
from pathlib import Path
import sqlite3
from contextlib import closing
import shutil
import subprocess
import sys
import time
import traceback

from PIL import Image, ImageGrab
from pywinauto import Desktop
from pywinauto.keyboard import send_keys
from pywinauto.mouse import click
from rapidocr_onnxruntime import RapidOCR
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.delivery_gui_source_contract import verify_written_scope,verify_schedule_source_candidates,expected_fixed_jobs,verify_fixed_job_population

root = Path(sys.argv[1]).resolve()
evidence = Path(sys.argv[2]).resolve()
evidence.mkdir(parents=True, exist_ok=True)
managed_gui=os.environ.get("SERAPEUM_MANAGED_RUNTIME_GUI")=="1"
installed_model_held_gui=os.environ.get("SERAPEUM_HOSTED_MODEL_NOT_RUN")=="1"
assert not (managed_gui and installed_model_held_gui), "Live model and explicitly held hosted lane are mutually exclusive"
if installed_model_held_gui:
    assert (root/"managed-runtime.required").is_file(), "Exact installed managed payload required"
    assert not os.environ.get("SERAPEUM_PACKAGED_MODEL_ENDPOINT"), "No external endpoint in hosted build-only lane"
installed_ifc_gui=(os.environ.get("SERAPEUM_EXACT_INSPECTOR_GUI")=="1" and bool(os.environ.get("SERAPEUM_PUBLIC_IFC_GUI")) and (root/"managed-runtime.required").is_file())
assert not installed_ifc_gui or (not managed_gui and os.environ.get("SERAPEUM_EXACT_INSPECTOR_GUI")=="1" and os.environ.get("SERAPEUM_PUBLIC_IFC_GUI"))
# Installed IFC fixture uses app-local OCR, but holds the model outside the app
# for its independent persistence/recovery proof, just like the no-model lane.
installed_native_gui=(bool(os.environ.get("SERAPEUM_NATIVE_GUI_FIXTURES") or os.environ.get("SERAPEUM_MPP_GUI_FIXTURES")) and (root/"managed-runtime.required").is_file())
assert not installed_native_gui or not managed_gui
installed_png_ocr=managed_gui or installed_ifc_gui or installed_native_gui or installed_model_held_gui
if installed_png_ocr:
    # The final kit uses the selected pinned profile; historical kits retain
    # their exact legacy model. Never silently test a different asset.
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from src.infra.services.managed_runtime import verify_payload
    _,managed_model=verify_payload(root/"managed_runtime")
    expected_model=os.environ.get("SERAPEUM_EXPECT_MANAGED_MODEL")
    if expected_model and managed_model.name!=expected_model:
        raise AssertionError("Installed model profile differs from the required candidate")
    managed_held_model=root.parent/("serapeum-ci-held-model-"+root.name+".gguf")
    assert (root/"managed-runtime.required").is_file() and managed_model.is_file() and not managed_held_model.exists()
    managed_model.rename(managed_held_model)
    @atexit.register
    def restore_held_model_on_early_test_exit():
        # The temporary asset must never enter the uploaded evidence directory.
        if managed_held_model.exists() and not managed_model.exists():
            managed_held_model.rename(managed_model)

project = evidence.parent / "Synthetic_Project"
project.mkdir(exist_ok=True)
workspace_gui = os.environ.get("SERAPEUM_VERIFY_WORKSPACE")=="1"
if workspace_gui:
    (project/"Working").mkdir(exist_ok=True)
    (project/"Working"/"ExistingDraft.txt").write_text("DRAFT_SENTINEL",encoding="utf-8")
original = project / "fixture.txt"
private_gui=os.environ.get("SERAPEUM_PRIVATE_REUSE_GUI")=="1"
document_workflow_gui=os.environ.get("SERAPEUM_DOCUMENT_WORKFLOW_GUI")=="1"
public_reference_gui=os.environ.get("SERAPEUM_PUBLIC_REFERENCE_GUI")=="1"
public_reference_sentence="Door openings shall provide a clear width of 32 inches (815 mm) minimum."
assert not public_reference_gui or document_workflow_gui
boq_workflow_gui=os.environ.get("SERAPEUM_BOQ_WORKFLOW_GUI")=="1"
public_dxf_gui=os.environ.get("SERAPEUM_PUBLIC_INCH_DXF_GUI")
assert not public_dxf_gui or boq_workflow_gui
schedule_workflow_gui=os.environ.get("SERAPEUM_SCHEDULE_WORKFLOW_GUI")=="1"
public_xer_gui=os.environ.get("SERAPEUM_PUBLIC_XER_GUI")=="1"
assert not public_xer_gui or schedule_workflow_gui
document_receipts={}
quantity_hold_receipt={}
quantity_hold_gui=os.environ.get("SERAPEUM_QUANTITY_HOLD_GUI")=="1"
dossier_receipts={}
revision_receipts={}
revision_gui=os.environ.get("SERAPEUM_REVISION_GUI")=="1"
dossier_gui=os.environ.get("SERAPEUM_DOSSIER_GUI")=="1"
project_output_gui=os.environ.get("SERAPEUM_PROJECT_OUTPUT_GUI")=="1"
assert not project_output_gui or dossier_gui
quote_first="Synthetic quote. Ceramic tiles grade A, supply only, Riyadh, SAR 50 per m2. Vendor Alpha, 2024-01-01.\n"
quote_second="Synthetic quote. Ceramic tiles grade A, supply only, Riyadh, SAR 100 per m2. Vendor Beta, 2025-01-01.\n"
original.write_text(quote_first if private_gui else (("Door openings: D01 scheduled clear width 800 mm.\n" if public_reference_gui else "ZONEMARKER concrete strength requirement 25 MPa. Synthetic fixture.\n") if document_workflow_gui else "Synthetic fixture. No project or customer data.\n"), encoding="utf-8")
private_first_receipt=None
initial_bytes = original.read_bytes()
if quantity_hold_gui:
    (project/"plant_room.txt").write_text("Plant room length: 4 m. width: 3000 mm. height: 2.5 m.",encoding="utf-8")
sync_test = '--sync' in sys.argv
rich_office_ocr = os.environ.get('SERAPEUM_RICH_OFFICE_OCR')=='1'
rich_mixed_pdf = os.environ.get('SERAPEUM_PDF_MIXED_OCR')=='1'
assert not rich_mixed_pdf or rich_office_ocr
mixed_expected_backend = os.environ.get("SERAPEUM_EXPECT_PDF_BACKEND", "pdfium")
assert not rich_mixed_pdf or mixed_expected_backend in {"pymupdf", "pdfium"}
exact_inspector_gui = os.environ.get('SERAPEUM_EXACT_INSPECTOR_GUI')=='1'
reference_gui = os.environ.get('SERAPEUM_REFERENCE_GUI')=='1'
procedure_gui = os.environ.get('SERAPEUM_PROCEDURE_GUI')=='1'
discovery_gui = os.environ.get('SERAPEUM_DISCOVERY_GUI')=='1'
discovery_receipt=None
inspector_sources={}
inspector_job_count=None
public_ifc_source=os.environ.get('SERAPEUM_PUBLIC_IFC_GUI')
public_pdf_source=os.environ.get('SERAPEUM_PUBLIC_PDF_GUI')
if public_pdf_source and not exact_inspector_gui:
    raise AssertionError('Public PDF GUI lane requires the exact inspector')
public_ifc_expected={}
if public_ifc_source and not exact_inspector_gui:
    raise AssertionError('Public IFC GUI lane requires the exact inspector')
native_fixtures = Path(os.environ['SERAPEUM_NATIVE_GUI_FIXTURES']).resolve() if os.environ.get('SERAPEUM_NATIVE_GUI_FIXTURES') else None
dgn_fixtures = Path(os.environ['SERAPEUM_DGN_GUI_FIXTURES']).resolve() if os.environ.get('SERAPEUM_DGN_GUI_FIXTURES') else None
schedule_fixtures = Path(os.environ['SERAPEUM_MPP_GUI_FIXTURES']).resolve() if os.environ.get('SERAPEUM_MPP_GUI_FIXTURES') else None
schedule_names={'plan-source.mpp':'task-links.mpp','plan-source.xml':'task-links.xml'}
schedule_first_receipts=None
native_names={'native-geometry.dwg':'sample-bracket.dwg','native-model.rvt':'2024_Core_Interior.rvt','native-family.rfa':'Column_Sqaure.rfa'}
pdf_source = project / 'Technical-Scope.pdf'
if sync_test:
    import fitz
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72,72), 'Scope includes generator room. Area is 45 square meters approx.', fontsize=11)
        page.insert_text((72,100), 'Contractor shall consider approved vendor requirements as per Vendor Manual.', fontsize=10)
        pdf.save(pdf_source)
    pdf_digest = hashlib.sha256(pdf_source.read_bytes()).hexdigest()
    from docx import Document
    from pptx import Presentation
    from pptx.util import Inches
    from openpyxl import Workbook
    from PIL import Image, ImageDraw
    doc=Document()
    doc.add_paragraph("Offline limestone specification")
    if rich_office_ocr:
        doc.sections[0].header.paragraphs[0].text="GUI HEADER REVISION C"
        doc.sections[0].footer.paragraphs[0].text="GUI FOOTER SOURCE"
    doc.save(project/"fixture.docx")
    deck=Presentation()
    slide=deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.add_textbox(Inches(1), Inches(1), Inches(7), Inches(1)).text="Offline handover inspection"
    if rich_office_ocr:
        table_shape=slide.shapes.add_table(1,2,Inches(1),Inches(2),Inches(4),Inches(1))
        table_shape.table.cell(0,0).text="Pour"
        table_shape.table.cell(0,1).text="Monday"
        slide.notes_slide.notes_text_frame.text="GUI NOTE VERIFY ACCESS"
    deck.save(project/"fixture.pptx")
    wb=Workbook()
    wb.active.title="BOQ"
    wb.active.append(["Cement",12,3,"=B1*C1"])
    if rich_office_ocr:
        hidden=wb.create_sheet("Private fixture")
        hidden.sheet_state="hidden"
        hidden["B2"]=500
        wb.active["A7"]="EXTENT-VALID"
    wb.save(project/"fixture.xlsx")
    if rich_office_ocr:
        import arabic_reshaper
        from bidi.algorithm import get_display
        from PIL import ImageFont
        scan=Image.new("RGB",(1600,520),"white")
        font=ImageFont.truetype(str(Path(os.environ["WINDIR"])/"Fonts"/"arial.ttf"),84,layout_engine=ImageFont.Layout.BASIC)
        draw=ImageDraw.Draw(scan)
        draw.text((80,50),"CLAUSE 7.2  AREA 875",font=font,fill="black")
        if rich_mixed_pdf:
            draw.text((80,142),"875 square meters",font=font,fill="black")
        draw.text((80,250),get_display(arabic_reshaper.reshape("المساحة")),font=font,fill="black")
    elif installed_png_ocr:
        # The full setup guarantees app-local OCR; use a legible exact control
        # instead of the portable missing-tool fixture. No numeric fact should
        # be generated from this image even when extraction succeeds.
        from PIL import ImageFont
        scan=Image.new("RGB",(1200,300),"white")
        font=ImageFont.truetype(str(Path(os.environ["WINDIR"])/"Fonts"/"arial.ttf"),84)
        ImageDraw.Draw(scan).text((80,80),"SCAN ONLY",font=font,fill="black")
    else:
        scan=Image.new("RGB",(800,300),"white")
        ImageDraw.Draw(scan).text((40,40),"SCAN ONLY",fill="black")
    scan.save(project/"fixture.png")
    if rich_mixed_pdf:
        mixed_source=project/"Native-and-raster.pdf"
        with fitz.open() as mixed:
            page=mixed.new_page(width=650,height=440)
            page.insert_text((38,60),"NATIVE MIXED SOURCE MARKER",fontsize=16)
            page.insert_image(fitz.Rect(36,112,612,299.2),filename=str(project/"fixture.png"))
            mixed.save(mixed_source)
        mixed_digest=hashlib.sha256(mixed_source.read_bytes()).hexdigest()
    format_digests={p.suffix:hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in project.glob("fixture.*")}
if schedule_workflow_gui:
    programme=project/"Programme.xer"
    programme_old=("%T\tPROJECT\n%F\tproj_id\tproj_short_name\n%R\tP1\tDemo\n"
        "%T\tPROJWBS\n%F\twbs_id\tproj_id\tparent_wbs_id\twbs_short_name\twbs_name\n%R\tW1\tP1\t\tWBS\tMain WBS\n"
        "%T\tTASK\n%F\ttask_id\tproj_id\twbs_id\ttask_code\ttask_name\ttarget_start_date\ttarget_end_date\tstatus_code\ttotal_float_hr_cnt\n"
        "%R\tA1\tP1\tW1\tA-001\tPredecessor\t2026-01-01\t2026-01-05\tTK_Complete\t0\n"
        "%R\tA2\tP1\tW1\tA-002\tSuccessor\t2026-01-06\t2026-01-10\tTK_Active\t8\n"
        "%T\tTASKPRED\n%F\tproj_id\ttask_id\tpred_task_id\tpred_type\tlag\n%R\tP1\tA2\tA1\tFS\t0\n")
    programme_new=programme_old.replace("2026-01-10","2026-01-20").replace("TK_Active\t8","TK_Active\t")
    if public_xer_gui:
        paths=[Path(os.environ["SERAPEUM_P6_PUBLIC_"+key]) for key in ("BEFORE","AFTER")]
        original_xer=[p.read_bytes() for p in paths]
        expected_git_blobs=["c5e982483752413f70960077a88d1cf89fe42220","cee1d350703c6b825aebf2bee976b32a40adb24a"]
        assert [hashlib.sha1(b"blob "+str(len(v)).encode()+b"\0"+v).hexdigest() for v in original_xer]==expected_git_blobs
        programme_old,programme_new=(v.decode("latin-1") for v in original_xer)
    programme.write_bytes(programme_old.encode("latin-1"))
    programme_hashes=[hashlib.sha256(v.encode("latin-1")).hexdigest() for v in (programme_old,programme_new)]
if boq_workflow_gui:
    import ezdxf
    from openpyxl import Workbook
    plan=project/"BOQ-Plan.dxf"
    if public_dxf_gui:
        external=Path(public_dxf_gui).read_bytes()
        assert hashlib.sha1(b"blob "+str(len(external)).encode()+b"\0"+external).hexdigest()=="a7bc04c63c92a8a4b237dcb07f636f32389e028a"
        plan.write_bytes(external)
        boq_handle,boq_item,boq_desc,boq_unit,boq_amount="BA","A-SITE-PAVE","Concept paving outline","ft2",30
        boq_expected=("2.9000008459996112","2.7870912","0.1129096459996112")
    else:
        drawing=ezdxf.new("R2010")
        drawing.header["$INSUNITS"]=4
        drawing.layers.new("A1")
        entity=drawing.modelspace().add_lwpolyline([(0,0),(5000,0),(5000,4000),(0,4000)],close=True,dxfattribs={"layer":"A1"})
        boq_handle,boq_item,boq_desc,boq_unit,boq_amount=entity.dxf.handle,"A1","Ceramic tile finish","m2",18
        drawing.saveas(plan)
        boq_expected=("20","18","2")
    wb=Workbook();wb.active.title="BOQ"
    wb.active.append(["Item","Description","Unit","Quantity"])
    wb.active.append([boq_item,boq_desc,boq_unit,boq_amount])
    wb.save(project/"Issued-BOQ.xlsx");wb.close()
    (project/"BOQ-Spec.txt").write_text(f"ITEM {boq_item}: {boq_desc}\n",encoding="utf-8")
    boq_digests={name:hashlib.sha256((project/name).read_bytes()).hexdigest() for name in ("Issued-BOQ.xlsx","BOQ-Spec.txt","BOQ-Plan.dxf")}
if exact_inspector_gui:
    import fitz
    import ezdxf
    import ifcopenshell
    import ifcopenshell.guid
    def write_revision(marker):
        path=project/"Revision.pdf"
        with fitz.open() as doc:
            for n in (1,2):
                page=doc.new_page()
                page.insert_text((72,72),f"{marker} PAGE{n} INSPECTOR",fontsize=30)
                if os.environ.get("SERAPEUM_EXPECT_PDF_VECTOR") == "1" or os.environ.get("SERAPEUM_EXPECT_PDF_BACKEND")=="pdfium":
                    page.draw_line((24,100+n*10),(44 if marker=="ALPHA" else 64,100+n*10))
                    written = "352.78 mm" if marker=="ALPHA" else "705.56 mm"
                    page.insert_text((50,585),written,fontsize=10)
                    page.draw_line((50,590),(70,590))
                    page.draw_line((50,610),(60,610))
                    ratio = "1:50" if marker=="ALPHA" else "1:100"
                    doc.xref_set_key(page.xref, "VP",
                        f"[<< /Type /Viewport /BBox [0 0 250 300] /Name (Plan) /Measure << /Type /Measure /Subtype /RL /R ({ratio}) >> >> "
                        "<< /Type /Viewport /BBox [250 0 500 300] /Name (Detail) /Measure << /Type /Measure /Subtype /RL /R (1:20) >> >> "
                        "<< /Type /Viewport /BBox [510 10 550 50] /Name (Sketch NTS) /Measure << /Type /Measure /Subtype /RL /R (1:25) >> >>]")

            if path.exists():
                path.unlink()
            doc.save(path)
        return hashlib.sha256(path.read_bytes()).hexdigest()
    old_inspector_version=write_revision("ALPHA")
    inspector_sources["old_pdf"]=("Revision.pdf",old_inspector_version)
    if os.environ.get("SERAPEUM_EXPECT_PDF_VECTOR")=="1":
        dense=project/"Dense-Region.pdf"
        with fitz.open() as doc:
            page=doc.new_page()
            for i in range(2100):
                y=105+i*0.08
                page.draw_line((415,y),(535,y))
            page.insert_text((50,585),"352.78 mm",fontsize=10)
            page.draw_line((50,590),(70,590))
            page.draw_line((50,610),(60,610))
            doc.save(dense)
        inspector_sources["dense_pdf"]=(dense.name,hashlib.sha256(dense.read_bytes()).hexdigest())
    drawing=ezdxf.new("R2010")
    drawing.layers.new("WALLS")
    drawing.modelspace().add_line((0,0),(20,10),dxfattribs={"layer":"WALLS"})
    drawing.saveas(project/"Plan.dxf")
    model=ifcopenshell.file(schema="IFC4")
    guid=ifcopenshell.guid.new
    length=model.create_entity("IfcSIUnit",UnitType="LENGTHUNIT",Prefix="MILLI",Name="METRE")
    units=model.create_entity("IfcUnitAssignment",Units=[length])
    prj=model.create_entity("IfcProject",GlobalId=guid(),Name="Inspector model",UnitsInContext=units)
    level=model.create_entity("IfcBuildingStorey",GlobalId=guid(),Name="Level 1")
    model.create_entity("IfcRelAggregates",GlobalId=guid(),RelatingObject=prj,RelatedObjects=[level])
    wall=model.create_entity("IfcWall",GlobalId=guid(),Name="TESTWALL")
    model.create_entity("IfcRelContainedInSpatialStructure",GlobalId=guid(),RelatingStructure=level,RelatedElements=[wall])
    model.write(str(project/"Model.ifc"))
    (project/"Programme.xer").write_text("""%T\tPROJECT
%F\tproj_id\tproj_short_name
%R\tP1\tDemo
%T\tPROJWBS
%F\twbs_id\tproj_id\tparent_wbs_id\twbs_short_name\twbs_name
%R\tW1\tP1\t\tWBS\tMain WBS
%T\tTASK
%F\ttask_id\tproj_id\twbs_id\ttask_code\ttask_name\ttarget_start_date\ttarget_end_date\tstatus_code\ttotal_float_hr_cnt
%R\tA1\tP1\tW1\tA-001\tPredecessor\t2026-01-01\t2026-01-05\tTK_Complete\t0
%R\tA2\tP1\tW1\tA-002\tSuccessor\t2026-01-06\t2026-01-10\tTK_Active\t8
%T\tTASKPRED
%F\tproj_id\ttask_id\tpred_task_id\tpred_type\tlag
%R\tP1\tA2\tA1\tFS\t0
%R\tP1\tA2\tA1\tSS\t16
""",encoding="latin-1")
    (project/"Unsupported.dgn").write_bytes(b"Synthetic unsupported document; no invented geometry")
    for tag,name in (("dxf","Plan.dxf"),("ifc","Model.ifc"),("xer","Programme.xer"),("hold","Unsupported.dgn")):
        inspector_sources[tag]=(name,hashlib.sha256((project/name).read_bytes()).hexdigest())
    inspector_sources["xlsx"]=("fixture.xlsx",format_digests[".xlsx"])
    if public_pdf_source:
        sample=Path(public_pdf_source).read_bytes()
        digest=hashlib.sha256(sample).hexdigest()
        assert digest=="262a6b5d6a69b1b2fc0357dadd5b4178bab69b793c27e1001bd23bb10cf4dd2e"
        name="FHWA6015.pdf"
        (project/name).write_bytes(sample)
        inspector_sources["public_pdf"]=(name,digest)
    if public_ifc_source:
        sample=Path(public_ifc_source).read_bytes()
        digest=hashlib.sha256(sample).hexdigest()
        assert digest=="b347a2c8aa8fff6db896a4417a9c50c22ac0ccd7c5cfc22b99b8d29336c606ed"
        name="Public-Duplex.ifc"
        (project/name).write_bytes(sample)
        inspector_sources["public_ifc"]=(name,digest)
    if dgn_fixtures:
        for tag, name in (("dgn_v7", "smalltest.dgn"), ("dgn_v8", "test_dgnv8.dgn")):
            src=dgn_fixtures/name
            digest=hashlib.sha256(src.read_bytes()).hexdigest()
            shutil.copy2(src,project/name)
            inspector_sources[tag]=(name,digest)
    if public_ifc_source:
        entities={row:(typ.decode().lower(),guid.decode()) for row,typ,guid in re.findall(
            rb"(?im)^[ \t]*#(\d+)\s*=\s*(IFCDOOR|IFCWINDOW|IFCWALLSTANDARDCASE)\s*\(\s*\x27([^\x27]+)\x27",sample)}
        storeys={row:guid.decode() for row,guid in re.findall(
            rb"(?im)^[ \t]*#(\d+)\s*=\s*IFCBUILDINGSTOREY\s*\(\s*\x27([^\x27]+)\x27",sample)}
        for children,parent in re.findall(
            rb"(?ims)^[ \t]*#\d+\s*=\s*IFCRELCONTAINEDINSPATIALSTRUCTURE\s*\([^;]*,\s*\(([\s#0-9,]+)\)\s*,\s*#(\d+)\s*\)\s*;",sample):
            if parent not in storeys: continue
            for child in re.findall(rb"#(\d+)",children):
                if child in entities:
                    typ,guid=entities[child]
                    assert guid not in public_ifc_expected
                    public_ifc_expected[guid]=(typ,storeys[parent])
        assert len(public_ifc_expected)==94 and len({x[1] for x in public_ifc_expected.values()})==4
if reference_gui:
    refs_dir=evidence.parent/"Synthetic_Refs"
    refs_dir.mkdir(exist_ok=True)
    ref_sources={}
    reference_versions=(("2010","815 mm"),) if public_reference_gui else (("2024","BLUE-24"),("2026","GREEN-26"),("UNKNOWN","HOLD-UNKNOWN"),("PRIVATE","SECRET-FIXTURE"))
    for edition,marker in reference_versions:
        path=refs_dir/f"reference-{edition}.txt"
        path.write_text(f"Synthetic reference bearing {marker}. المساحة. Not a real standard."+(f" ZONEMARKER concrete strength requirement {35 if edition=='2026' else 20} MPa." if document_workflow_gui else ""),encoding="utf-8")
        if public_reference_gui:
            # Public US DOJ 2010 ADA Standards §404.2.3, opening sentence only.
            # https://www.ada.gov/law-and-regs/design-standards/2010-stds/
            path.write_text("404.2.3 Clear Width\n"+public_reference_sentence+"\n",encoding="utf-8")
        if quantity_hold_gui:
            with path.open("a",encoding="utf-8") as out:out.write("\nPlant room volume = length times width times height. Synthetic procedure only.\n")
        ref_sources[edition]=path
if procedure_gui:
    refs_dir=evidence.parent/"Synthetic_Refs"
    refs_dir.mkdir(exist_ok=True)
    procedure_sources={}
    for typ,code,marker in (("ETHICS","Synthetic ethics","ETHICS-24"),("PRACTICE","Synthetic practice","PRACTICE-24"),("TECHNIQUE","Synthetic method","METHOD-24")):
        path=refs_dir/f"procedure-{typ}.txt"
        path.write_text(f"Synthetic source {marker}. Review evidence and uncertainty. This is a test fixture, not a real professional standard.",encoding="utf-8")
        procedure_sources[typ]=(path,code,marker)
exe = root / "SerapeumAI.exe"
ocr = RapidOCR()
desktop = Desktop(backend="win32")
uia = Desktop(backend="uia")

def wait(predicate, desc, timeout=60):
    until = time.monotonic() + timeout
    last = None
    while time.monotonic() < until:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:
            last = traceback.format_exc(limit=4)
        time.sleep(0.4)
    raise RuntimeError(f"Timed out: {desc}; last error: {last}")

def window(pid, title):
    for w in desktop.windows(process=pid, visible_only=True):
        if title in w.window_text():
            return w
    return None

def record(name, **data):
    print(json.dumps({"gate": name, **data}), flush=True)

def screenshot(w, name):
    r = w.rectangle()
    img = ImageGrab.grab((r.left, r.top, r.right, r.bottom))
    img.save(evidence / f"{name}.png")
    return r, img

def locate_text(w, text, stage_name):
    # Prefer real accessibility names; CTk canvas widgets may have no UIA name.
    try:
        for child in uia.window(handle=w.handle).descendants():
            if child.window_text().strip().casefold() == text.casefold():
                r = child.rectangle()
                if r.width() > 0 and r.height() > 0:
                    return r.mid_point().x, r.mid_point().y
    except Exception:
        pass
    r, img = screenshot(w, stage_name)
    result, _ = ocr(np.array(img))
    for entry in result or []:
        quad, label, score = entry
        # RapidOCR consistently reads capital I in this specific switch as lowercase l.
        normalized = " ".join(label.split()).casefold()
        accepted = {text.casefold()}
        if text == "Auto-Ingest":
            accepted.add("auto-lngest")
        if text == "Open Project Folder":
            accepted.add("openproject folder")
        # Compact layouts can cause OCR to join spaces ("Selectedreferences",
        # "Methods&ethics"). Accept only the entire same glyph sequence,
        # not similar labels or arbitrary substrings.
        compact="".join(normalized.split())
        if (normalized in accepted or compact in {"".join(a.split()) for a in accepted}) and score >= 0.75:
            return (r.left + int(sum(p[0] for p in quad) / 4),
                    r.top + int(sum(p[1] for p in quad) / 4))
    return None

def visible_revision_row(label, name, digest):
    """OCR locates the pointer only; the opened archive still needs exact proof."""
    text = str(label).casefold().strip()
    match = re.fullmatch(r"([^\[]+)\s*\[([0-9a-f]{6,8})\]", text)
    if not match:
        return False
    displayed, row_digest, expected = match[1].strip(), match[2].lower(), digest[:8].lower()
    want = name.casefold()
    # OCR may drop one repeated glyph (e.g. smalltest -> smaltest); this is
    # locator-only tolerance, while the opened inspector proves exact identity.
    if displayed != want and not (len(displayed) == len(want)-1 and any(want[:i] + want[i+1:] == displayed for i in range(len(want)))):
        return False
    # At this font size RapidOCR can collapse adjacent identical glyphs,
    # e.g. the actual [6a8dff49] appears as [6a8df49]. Do not accept a
    # different hex glyph, the search box, or another filename.
    canonical = lambda value: re.sub(r"([0-9a-f])\1+", r"\1", value)
    return row_digest == expected or canonical(row_digest) == canonical(expected)


def locate_grouped_text(w, text, stage_name):
    # Adjacent CTk segmented controls are sometimes recognized as one OCR
    # line. Target the matching phrase's center within that visible line.
    single=locate_text(w,text,stage_name)
    if single:
        return single
    r,img=screenshot(w,stage_name+"-group")
    result,_=ocr(np.array(img))
    for quad,label,score in result or []:
        label=str(label)
        index=label.casefold().find(text.casefold())
        end=index+len(text)
        if index<0:
            # Map compact OCR offsets back to the visible original line;
            # e.g. "Find nativequoteevidence" vs "Find native quote".
            offsets=[i for i,char in enumerate(label) if not char.isspace()]
            joined="".join(label[i] for i in offsets).casefold()
            wanted="".join(text.split()).casefold()
            pos=joined.find(wanted)
            if pos<0 or not wanted:continue
            index=offsets[pos];end=offsets[pos+len(wanted)-1]+1
        if score<0.65:continue
        frac=(index+end)/2/max(1,len(label))
        left=(quad[0][0]+quad[3][0])/2
        right=(quad[1][0]+quad[2][0])/2
        return r.left+int(left+(right-left)*frac),r.top+int(sum(p[1] for p in quad)/4)
    return None

def prepare_exact_chat_input(main, query, stage, attach, send):
    """Focus the real composer and prove a fresh, exact clipboard read-back."""
    from pywinauto import clipboard
    import win32clipboard

    def set_clipboard(text):
        # A transient clipboard owner must not turn into a false pass.
        for attempt in range(10):
            try:
                win32clipboard.OpenClipboard()
                break
            except Exception:
                if attempt == 9:
                    raise
                time.sleep(0.05)
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()

    main.set_focus()
    visible = (locate_grouped_text(main,"Ask about the projec",stage+"-composer") or
               locate_grouped_text(main,"Ask about",stage+"-composer-prefix"))
    assert send[0]-attach[0]>100 and abs(send[1]-attach[1])<24,(stage,attach,send)
    midpoint=((attach[0]+send[0])//2, (attach[1]+send[1])//2)
    points=list(dict.fromkeys(v for v in (visible, midpoint) if v is not None))
    for attempt, point in enumerate(points, 1):
        main.set_focus()
        click(coords=point)
        set_clipboard(query)
        send_keys("^a^v")
        time.sleep(0.20)
        # Copy must produce the exact prompt from the widget, not the paste buffer.
        set_clipboard(f"SERAPEUM_COPY_WITNESS_{attempt}")
        send_keys("^a^c")
        for _ in range(15):
            try:
                exact = clipboard.GetData() == query
            except Exception:
                exact = False
            if exact:
                record("exact-composer-readback",stage=stage,attempt=attempt,
                       target=list(point),fresh_copy=True,exact=True)
                screenshot(main,stage+"-exact-input")
                return
            time.sleep(0.1)
        record("composer-focus-attempt-not-confirmed",stage=stage,attempt=attempt,target=list(point))
    screenshot(main,stage+"-copy-failed")
    raise RuntimeError(f"Exact prompt not copied from composer: {stage}; targets={points}")


def choose_folder(proc, title, folder, cycle):
    dlg=wait(lambda:window(proc.pid,title),"folder dialog "+title,25)
    dlg.set_focus()
    send_keys("%d")
    send_keys(str(folder),with_spaces=True,pause=0.01)
    send_keys("{ENTER}")
    time.sleep(1)
    dlg=window(proc.pid,title)
    if dlg:
        u=uia.window(handle=dlg.handle)
        buttons=[b for b in u.descendants(control_type="Button") if b.window_text().strip() in ("Select Folder","OK")]
        if len(buttons)==1:
            buttons[0].click_input()
        else:
            click(coords=wait(lambda:locate_text(dlg,"Select Folder",cycle+"-choose"),"Select Folder",15))
    wait(lambda:not window(proc.pid,title),"folder dialog closed",20)

def accept_dialog(proc,title,button):
    dlg=wait(lambda:window(proc.pid,title),"dialog "+title,35)
    dlg.set_focus()
    u=uia.window(handle=dlg.handle)
    buttons=[b for b in u.descendants(control_type="Button") if b.window_text().strip()==button]
    if len(buttons)==1:
        buttons[0].click_input()
    else:
        click(coords=wait(lambda:locate_text(dlg,button,title+"-button"),button,15))
    wait(lambda:not window(proc.pid,title),"dialog closed "+title,20)

def focus_project_window(main, cycle):
    # Only the disposable hosted distribution runner enables this retry.
    # The CMake/VS build can leave a Windows OpenWith foreground window
    # unrelated to Serapeum. Never click through an unknown foreground window.
    if os.environ.get("SERAPEUM_HOSTED_DISTRIBUTION_FOCUS")!="1":
        main.set_focus()
        return
    import win32gui, win32process, psutil
    for attempt in range(1,5):
        foreground=win32gui.GetForegroundWindow()
        if foreground and foreground!=main.handle:
            _,pid=win32process.GetWindowThreadProcessId(foreground)
            try:
                image=Path(psutil.Process(pid).exe()).resolve()
                system=Path(os.environ["SystemRoot"]).resolve()
                if image.name.casefold()=="openwith.exe" and image.is_relative_to(system):
                    win32gui.PostMessage(foreground,0x0010,0,0)
                    record("external-hosted-openwith-dismissed",cycle=cycle,attempt=attempt)
                    time.sleep(.5)
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                pass
        try:
            main.set_focus()
        except Exception as exc:
            record("hosted-focus-retry",cycle=cycle,attempt=attempt,error=type(exc).__name__)
        if (fg:=win32gui.GetForegroundWindow()) and win32gui.GetAncestor(fg,2)==main.handle:
            return
        # A real mouse click may acquire foreground permission. Only click
        # a point already verified to belong to the target application's root.
        rect=main.rectangle()
        pt=(rect.left+min(160,max(10,rect.width()//2)),rect.top+12)
        if win32gui.GetAncestor(win32gui.WindowFromPoint(pt),2)==main.handle:
            click(coords=pt)
        time.sleep(.5)
        if (fg:=win32gui.GetForegroundWindow()) and win32gui.GetAncestor(fg,2)==main.handle:
            return
    raise RuntimeError("Hosted foreground could not be verified for project window")

def open_project(proc, main, cycle, folder=None):
    folder = folder or project
    focus_project_window(main, cycle)
    # Locate the exact displayed Open Project Folder control; never guess coordinates.
    pos = wait(lambda: locate_text(main, "Open Project Folder", f"{cycle}-main"), 
               "Open Project Folder button", timeout=25)
    click(coords=pos)
    dlg = wait(lambda: window(proc.pid, "Select SerapeumAI Project Folder"), "native folder dialog", 25)
    dlg.set_focus()
    screenshot(dlg, f"{cycle}-folder-dialog")
    # Windows common folder picker: enter folder in address bar and choose it.
    send_keys("%d")
    send_keys(str(folder), with_spaces=True, pause=0.01)
    send_keys("{ENTER}")
    time.sleep(1.0)
    dlg = window(proc.pid, "Select SerapeumAI Project Folder")
    if dlg:
        u = uia.window(handle=dlg.handle)
        buttons = [b for b in u.descendants(control_type="Button")
                   if b.window_text().strip() in ("Select Folder", "OK")]
        if len(buttons) == 1:
            buttons[0].click_input()
        else:
            point = wait(lambda: locate_text(dlg, "Select Folder", f"{cycle}-select"),
                         "Select Folder button", 10)
            click(coords=point)
    wait(lambda: not window(proc.pid, "Select SerapeumAI Project Folder"),
         "folder dialog closed", 20)
    db = wait(lambda: next(iter((folder / ".serapeum").glob("serapeum_*.sqlite3")), None),
              "project-local database created", 45)
    status = f"Project: {folder.name}"
    wait(lambda: locate_text(main, status, f"{cycle}-loaded"), "project-loaded status displayed", 35)
    screenshot(main, f"{cycle}-loaded-confirmed")
    record("project-selected-in-ui", cycle=cycle, database=db.name)
    return db

def check_mixed_pdf_fact_boundary(conn, digest):
    rows = set(conn.execute(
        "SELECT f.fact_type,f.status FROM facts f JOIN fact_inputs i "
        "ON f.fact_id=i.fact_id WHERE i.file_version_id=?", (digest,)
    ))
    # Native file structure is expected to remain visible. OCR can supply
    # candidate display summaries, but never engineering facts from this page.
    structural = {
        ("document.page_count", "VALIDATED"),
        ("document.has_text", "VALIDATED"),
        ("document.profile", "VALIDATED"),
    }
    permitted = structural | {
        ("document.block_count", "CANDIDATE"),
        ("document.headings", "CANDIDATE"),
        ("document.abstract", "CANDIDATE"),
    }
    assert structural <= rows <= permitted, ("Mixed PDF fact boundary", sorted(rows))
    return len(rows)


def inspect_synced(db):
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        jobs = conn.execute("SELECT type_name,status,error_text,payload_json FROM job_queue").fetchall()
        if not jobs or any(r[1] in ('PENDING','RUNNING') for r in jobs):
            return None
        if any(r[1]=='FAILED' for r in jobs):
            raise RuntimeError(f"Sync job failed: {jobs}")
        deferred = [r for r in jobs if r[0]=='ANALYZE_DOC' and r[1]=='DEFERRED']
        expected_deferred={pdf_digest}
        if rich_mixed_pdf:
            expected_deferred.add(mixed_digest)
        if exact_inspector_gui:
            expected_deferred.update(r[0] for r in conn.execute(
                "SELECT file_version_id FROM file_versions WHERE source_path=?",(str(project/"Revision.pdf"),)))
        if public_pdf_source:
            expected_deferred.add(inspector_sources["public_pdf"][1])
        if "dense_pdf" in inspector_sources:
            expected_deferred.add(inspector_sources["dense_pdf"][1])
        actual_deferred=[json.loads(r[3])["file_version_id"] for r in deferred]
        assert len(actual_deferred)==len(expected_deferred) and set(actual_deferred)==expected_deferred, (
            "Deferred PDF evidence mismatch",actual_deferred,sorted(expected_deferred))
        assert all(r[2] and "Awaiting verified local model runtime" in r[2] for r in deferred)
        row=conn.execute("SELECT sha256,archive_relpath,source_path FROM file_versions WHERE sha256=?", (pdf_digest,)).fetchone()
        assert row and row[0]==pdf_digest and Path(row[2]).resolve()==pdf_source.resolve()
        assert hashlib.sha256((db.parent/row[1]).read_bytes()).hexdigest()==pdf_digest
        note_digest=hashlib.sha256(initial_bytes).hexdigest()
        note=conn.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?", (note_digest,)).fetchone()
        assert note and note[0]==initial_bytes.decode("utf-8")
        assert json.loads(note[1])["source_type"]=="text"
        for extension in (".docx",".pptx",".xlsx",".png"):
            digest=format_digests[extension]
            version=conn.execute("SELECT archive_relpath FROM file_versions WHERE sha256=?", (digest,)).fetchone()
            assert version and hashlib.sha256((db.parent/version[0]).read_bytes()).hexdigest()==digest
            status=conn.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(digest,)).fetchone()
            expected_status="PARTIAL" if extension==".pptx" or (extension==".png" and not (rich_office_ocr or installed_png_ocr)) else "SUCCESS"
            assert status and status[0]==expected_status,status
            if extension==".pptx":
                assert any("layout inheritance" in x for x in json.loads(status[1])["coverage_holds"])
            if extension==".png" and not (rich_office_ocr or installed_png_ocr):
                assert json.loads(status[1])["ocr_holds"]
            if extension==".png" and installed_png_ocr and not rich_office_ocr:
                diagnostics=json.loads(status[1])
                assert not diagnostics["ocr_holds"] and diagnostics["ocr_unverified_pages"]==[1],diagnostics
                text,raw_meta=conn.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?",(digest,)).fetchone()
                image_meta=json.loads(raw_meta)
                assert " ".join(text.split())=="SCAN ONLY",text
                assert image_meta["evidence_quality"]=="OCR_UNVERIFIED" and image_meta["ocr_regions"]["table_structure"]=="NOT_INFERRED"
                assert not conn.execute("SELECT 1 FROM fact_inputs WHERE file_version_id=?",(digest,)).fetchone()
                record("installed-image-ocr-exact-review-only",source_sha256=digest,exact_text=True,no_engineering_facts=True)
        for term,kind,location in (("limestone","docx","Paragraph 1"),("handover","pptx","Slide 1"),("Cement","excel","Sheet BOQ, row 1")):
            rows=conn.execute("""SELECT b.source_type,b.heading_title FROM doc_blocks_fts JOIN doc_blocks b
                        ON b.doc_id=doc_blocks_fts.doc_id AND b.block_id=doc_blocks_fts.block_id
                        WHERE doc_blocks_fts MATCH ?""",(term,)).fetchall()
            assert (kind,location) in rows,rows
        raw=conn.execute("SELECT raw_data_json FROM register_rows WHERE file_version_id=?",(format_digests[".xlsx"],)).fetchone()
        assert json.loads(raw[0])["col_4"]=={"formula":"=B1*C1","cached_value":None,"status":"CACHE_UNVERIFIED"}
        if rich_office_ocr:
            locations=[(r[0],json.loads(r[1])) for r in conn.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?",(format_digests[".docx"],))]
            assert any(t=="GUI HEADER REVISION C" and m["location_kind"]=="header" for t,m in locations)
            assert any(t=="GUI FOOTER SOURCE" and m["location_kind"]=="footer" for t,m in locations)
            slide_meta=json.loads(conn.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=?",(format_digests[".pptx"],)).fetchone()[0])
            assert any(r["kind"]=="speaker_notes" and r["text"]=="GUI NOTE VERIFY ACCESS" for r in slide_meta["logical_regions"])
            assert any(r["kind"]=="table_row" and r["cells"]==["Pour","Monday"] for r in slide_meta["logical_regions"])
            extra={(r[0],r[1]):json.loads(r[2]) for r in conn.execute("SELECT sheet_name,row_index,raw_data_json FROM register_rows WHERE file_version_id=?",(format_digests[".xlsx"],))}
            assert extra[("BOQ",7)]["col_1"]=="EXTENT-VALID" and extra[("Private fixture",2)]["col_2"]==500
            text,raw_meta=conn.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?",(format_digests[".png"],)).fetchone()
            meta=json.loads(raw_meta)
            assert "المساحة" in text and "875" in text
            assert meta["evidence_quality"]=="OCR_UNVERIFIED" and meta["ocr_regions"]["table_structure"]=="NOT_INFERRED"
            assert any(w["text"]=="875" and 500<w["bbox_px"][0]<1300 for w in meta["ocr_regions"]["words"])
            assert not conn.execute("SELECT 1 FROM fact_inputs WHERE file_version_id=?",(format_digests[".png"],)).fetchone()
        if rich_mixed_pdf:
            source=conn.execute("SELECT archive_relpath FROM file_versions WHERE sha256=?",(mixed_digest,)).fetchone()
            assert source and hashlib.sha256((db.parent/source[0]).read_bytes()).hexdigest()==mixed_digest
            row=conn.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(mixed_digest,)).fetchone()
            assert row and "NATIVE MIXED SOURCE MARKER" in row[0] and "المساحة" in row[0] and "875" in row[0]
            meta=json.loads(row[1])
            assert meta["pdf_page_backend"]==mixed_expected_backend and meta["composition"]=="combined", meta
            assert meta["method"]=="hybrid_mixed" and meta["evidence_quality"]=="OCR_UNVERIFIED"
            assert meta["ocr_regions"]["coordinate_space"]=="rendered_image_pixels_top_left"
            assert meta["ocr_regions"]["table_structure"]=="NOT_INFERRED"
            assert any(w["text"]=="875" for w in meta["ocr_regions"]["words"])
            assert re.search(r"\b875\s+square\s+meters\b", row[0], re.IGNORECASE), (
                "The numeric OCR control must be present to test non-promotion", row[0]
            )
            fact_count = check_mixed_pdf_fact_boundary(conn, mixed_digest)
            record("packaged-mixed-pdf-bilingual-ocr",reader=mixed_expected_backend,source_sha256=mixed_digest,
                   native_marker=True,arabic_marker=True,english_numeric_marker=True,
                   metadata_or_candidate_rows=fact_count,engineering_facts=0,review_only=True)
        if boq_workflow_gui:
            for name,digest in boq_digests.items():
                row=conn.execute("SELECT archive_relpath FROM file_versions WHERE source_path=? AND sha256=?",(str(project/name),digest)).fetchone()
                if not row:return None
                sr=conn.execute("SELECT status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(digest,)).fetchone()
                if not sr:return None
                assert sr[0]=="SUCCESS", (name,sr)
                assert hashlib.sha256((db.parent/row[0]).read_bytes()).hexdigest()==digest
        pages=conn.execute("SELECT text_content,metadata_json FROM pdf_pages WHERE file_version_id=?",(pdf_digest,)).fetchall()
        assert len(pages)==1 and '45 square meters' in pages[0][0]
        expected_backend=os.environ.get("SERAPEUM_EXPECT_PDF_BACKEND")
        if expected_backend:
            assert json.loads(pages[0][1])["pdf_page_backend"]==expected_backend
            record("packaged-pdf-backend-verified",reader=expected_backend,source_sha256=pdf_digest)
        hits=conn.execute("""SELECT b.text FROM doc_blocks_fts JOIN doc_blocks b
                  ON b.doc_id=doc_blocks_fts.doc_id AND b.block_id=doc_blocks_fts.block_id
                  WHERE doc_blocks_fts MATCH 'generator'""").fetchall()
        assert len(hits)>=1 and any('45 square meters' in x[0] for x in hits)
        verify_written_scope(conn,pdf_digest,json.loads(pages[0][1])["pdf_page_backend"])
        assert hashlib.sha256(pdf_source.read_bytes()).hexdigest()==pdf_digest
        return len(jobs)

def record_mixed_intake_snapshot(db):
    # This harness only opens its own generated synthetic project. Record
    # fixture marker presence rather than copying extracted text or user data.
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        jobs = conn.execute("SELECT type_name,status,error_text,payload_json FROM job_queue").fetchall()
        record("mixed-intake-jobs", jobs=[
            {"job": name, "status": status, "reason": error, "source_id": json.loads(payload or "{}").get("file_version_id")}
            for name, status, error, payload in jobs
        ])
        for fixture, digest in (("native", pdf_digest), ("image", format_digests[".png"]), ("mixed", mixed_digest)):
            versions = conn.execute("SELECT archive_relpath FROM file_versions WHERE sha256=?", (digest,)).fetchall()
            runs = conn.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid", (digest,)).fetchall()
            pages = []
            for number, content, raw in conn.execute("SELECT page_no,text_content,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no", (digest,)):
                meta = json.loads(raw or "{}")
                ocr = meta.get("ocr_regions") or {}
                pages.append({"page": number, "native_marker": "NATIVE MIXED SOURCE MARKER" in (content or ""),
                              "arabic_marker": "المساحة" in (content or ""), "numeric_marker": "875" in (content or ""),
                              "backend": meta.get("pdf_page_backend"), "composition": meta.get("composition"),
                              "method": meta.get("method"), "quality": meta.get("evidence_quality"),
                              "space": ocr.get("coordinate_space"), "table": ocr.get("table_structure")})
            record("mixed-intake-fixture", fixture=fixture, source_sha256=digest, versions=versions,
                   runs=runs, pages=pages, fact_types_and_statuses=conn.execute(
                       "SELECT f.fact_type,f.status FROM facts f JOIN fact_inputs i "
                       "ON f.fact_id=i.fact_id WHERE i.file_version_id=? ORDER BY f.fact_type,f.status", (digest,)
                   ).fetchall())


def inspect_context(db):
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        rows=conn.execute("SELECT revision,role,discipline,stage,substage,reason,policy_version FROM engineering_project_contexts ORDER BY revision").fetchall()
        expected=[(1,"Contractor","Arch","TENDER","Concept estimate","Synthetic GUI test","internal-engineering-conduct-v1")]
        if not rows:
            return None
        assert rows==expected,rows
        return True

def exercise_engineering_context(proc,main,db,cycle):
    main.set_focus()
    point=wait(lambda:locate_text(main,"Project Context",f"{cycle}-context-control"),"Project Context button",25)
    click(coords=point)
    dlg=wait(lambda:window(proc.pid,"Project engineering context"),"Engineering context dialog",25)
    dlg.set_focus()
    if cycle=="first":
        wait(lambda:locate_text(dlg,"No saved context","context-empty"),"explicit unconfigured context",15)
        for name in ("Contractor","Arch","TENDER"):
            point=wait(lambda:locate_text(dlg,name,"context-option-"+name),"context option "+name,15)
            click(coords=point)
            time.sleep(0.7)
        for label,value in (("Enter project substage","Concept estimate"),("Enter context reason","Synthetic GUI test")):
            point=wait(lambda:locate_text(dlg,label,"context-entry"),"context entry "+label,15)
            click(coords=point)
            send_keys(value,with_spaces=True,pause=0.01)
        screenshot(dlg,"context-filled")
        point=wait(lambda:locate_text(dlg,"Save project context","context-save"),"save context revision",15)
        click(coords=point)
        wait(lambda:not window(proc.pid,"Project engineering context"),"context dialog closed after save",20)
        wait(lambda:inspect_context(db),"context exact values committed through GUI",20)
        record("engineering-context-saved-from-gui",cycle=cycle,revision=1,role="Contractor",discipline="Arch",stage="TENDER",substage="Concept estimate")
    else:
        wait(lambda:locate_text(dlg,"Context revision 1",f"{cycle}-context-revision"),"persisted context restored in actual dialog",20)
        assert inspect_context(db)
        screenshot(dlg,f"{cycle}-context-reopened")
        dlg.post_message(0x0010)
        wait(lambda:not window(proc.pid,"Project engineering context"),"context dialog closed",20)
        record("engineering-context-reopened-in-gui",cycle=cycle,revision=1,identity_unchanged=True)
    main.set_focus()
    point=wait(lambda:locate_text(main,"Dashboard",f"{cycle}-dashboard"),"Dashboard control",25)
    click(coords=point)

def exercise_auto_intake(main, db):
    extra = project / "automatic.txt"
    extra.write_text("AUTOMATICFIRST")
    def count():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            return conn.execute("SELECT COUNT(*) FROM file_versions WHERE source_path=?", (str(extra),)).fetchone()[0]
    wait(lambda:count()==1 and inspect_synced(db),"automatic new document",60)
    extra.write_text("AUTOMATICSECOND")
    wait(lambda:count()==2 and inspect_synced(db),"automatic updated document",60)
    record("automatic-new-and-changed-stored", versions=2, manual_sync=False)
    main.set_focus()
    def switch_knob():
        bounds,img=screenshot(main,"automatic-stop-switch")
        labels,_=ocr(np.array(img))
        for quad,label,score in labels or []:
            if str(label).strip().casefold() in ("auto-ingest","auto-lngest") and score>=0.7:
                # Click the actual switch track just before its visible label,
                # not the accessibility/OCR label center.
                return bounds.left+int(min(point[0] for point in quad))-18,bounds.top+int(sum(point[1] for point in quad)/4)
        return None
    point=wait(switch_knob,"Auto-Ingest switch track",25)
    click(coords=point)
    wait(lambda:locate_text(main,"Intake paused","paused-visible"),"visible pause confirmation",15)
    saved=inspect_synced(db)
    extra.write_text("AUTOMATICSTOPPED")
    time.sleep(8)
    assert count()==2 and inspect_synced(db)==saved
    extra.write_text("AUTOMATICSECOND")
    record("automatic-intake-default-on-change-stop", versions=2, original_unchanged_by_app=True)
    if not locate_text(main,"Dashboard","automatic-sidebar-top"):
        from pywinauto.mouse import scroll
        box=main.rectangle();scroll(coords=(box.left+120,box.top+int(box.height()*.65)),wheel_dist=8)
        time.sleep(.4)

def seed_interrupted(db):
    # Synthetic crash checkpoint: persist a running INGEST_FILE for the
    # already archived source; the application must hold, not replay it.
    with closing(sqlite3.connect(db)) as conn:
        old=conn.execute("SELECT project_id,type_name,priority,payload_json,created_at,updated_at FROM job_queue WHERE type_name='INGEST_FILE' LIMIT 1").fetchone()
        payload=json.loads(old[3])
        payload["job_id"]="synthetic-interrupted"
        conn.execute("INSERT INTO job_queue(job_id,project_id,type_name,priority,status,payload_json,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                     ("synthetic-interrupted",old[0],old[1],old[2],"RUNNING",json.dumps(payload),old[4],old[5]))
        conn.commit()

def verify_interrupted_visible(proc,main,db,cycle):
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        row=conn.execute("SELECT status,error_text FROM job_queue WHERE job_id='synthetic-interrupted'").fetchone()
        assert row and row[0]=="CANCELLED" and "Interrupted" in row[1],row
    click(coords=wait(lambda:locate_text(main,"Work Status",cycle+"-work-status"),"Work Status",25))
    dlg=wait(lambda:window(proc.pid,"Project intake details"),"work status dialog",20)
    text=" ".join(c.window_text() for c in uia.window(handle=dlg.handle).descendants())
    if "Interrupted" not in text or "CANCELLED" not in text:
        _,img=screenshot(dlg,cycle+"-work-status-details")
        labels,_=ocr(np.array(img))
        text+=" "+" ".join(str(row[1]) for row in (labels or []))
    assert "Interrupted" in text and "CANCELLED" in text, text
    record("interrupted-job-visible-held",cycle=cycle,status="CANCELLED",no_replay=True)
    accept_dialog(proc,"Project intake details","OK")

def inspect_native_gui_db(db):
    receipts={}
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        for name,fixture in native_names.items():
            path=project/name
            row=conn.execute("""SELECT fv.file_version_id,fv.sha256,fv.archive_relpath,er.status,er.diagnostics_json
                  FROM file_versions fv JOIN extraction_runs er ON fv.file_version_id=er.file_version_id
                  WHERE fv.source_path=? ORDER BY er.rowid DESC LIMIT 1""",(str(path),)).fetchone()
            if not row or row[3]!="PARTIAL":
                return None
            info=json.loads(row[4])
            assert info["native_reader_status"]=="DERIVATIVE_REVIEW_ONLY",info
            if installed_native_gui:
                assert (info.get("reader_diagnostics") or {}).get("process_isolation")=="WINDOWS_APPCONTAINER",info
            expected=hashlib.sha256((native_fixtures/fixture).read_bytes()).hexdigest()
            assert expected==row[1]==hashlib.sha256(path.read_bytes()).hexdigest()
            assert hashlib.sha256((db.parent/row[2]).read_bytes()).hexdigest()==expected
            assert hashlib.sha256((db.parent/info["derivative_archive_relpath"]).read_bytes()).hexdigest()==info["derivative_sha256"]
            count=conn.execute("SELECT COUNT(*) FROM native_reader_records WHERE file_version_id=?",(row[0],)).fetchone()[0]
            assert count==info["raw_record_count"] and count>0
            assert conn.execute("SELECT COUNT(*) FROM cad_entities").fetchone()[0]==0
            assert conn.execute("SELECT COUNT(*) FROM ifc_elements").fetchone()[0]==0
            receipts[name]={"source":expected,"derivative":info["derivative_sha256"],"count":count,"version":row[0]}
    return receipts

def locate_prefix(w,prefix,stage,version_prefix=None,exact_only=False):
    r,img=screenshot(w,stage)
    labels,_=ocr(np.array(img))
    for quad,label,score in labels or []:
        acceptable={prefix.casefold()}
        if prefix=="native-family.rfa":
            acceptable.add("native-family.fa") # observed OCR's omitted r
        if prefix=="native-model.rvt":
            acceptable.add("native-model.vt") # observed OCR's omitted r
        normalized=str(label).strip().casefold()
        # Version marker is shown on this exact native row. It uniquely
        # identifies the source even if OCR drops a letter in the extension.
        version_match=bool(version_prefix and version_prefix.casefold() in normalized)
        if (version_match or (not exact_only and any(normalized.startswith(value) for value in acceptable))) and score>=0.7:
            return r.left+int(sum(p[0] for p in quad)/4),r.top+int(sum(p[1] for p in quad)/4)
    return None

def exercise_native_gui(proc,main,db,cycle):
    if cycle=="first":
        # Copy into the already open folder; no manual sync/import.
        for name,fixture in native_names.items():
            shutil.copy2(native_fixtures/fixture,project/name)
    receipts=wait(lambda:inspect_native_gui_db(db),"two real native source derivatives",150)
    wait(lambda:inspect_synced(db),"native worker queue settled",60)
    click(coords=wait(lambda:locate_text(main,"Documents",cycle+"-native-docs"),"Documents tab",25))
    for name in native_names:
        click(coords=wait(lambda:locate_prefix(main,name,cycle+"-native-file",receipts[name]["version"][:8]),"native exact row "+name,30))
        dlg=wait(lambda:window(proc.pid,"File Inspector"),"native file inspector",25)
        dlg.set_focus()
        time.sleep(0.8)
        def visible_review():
            _,img=screenshot(dlg,cycle+"-"+name+"-review")
            labels,_=ocr(np.array(img))
            controls=" ".join(c.window_text() for c in uia.window(handle=dlg.handle).descendants())
            labeltext=(controls+" "+" ".join(str(row[1]) for row in labels or [])).lower().replace("-"," ")
            assert "review only" in labeltext and "derivative" in labeltext, labeltext
            return True
        wait(visible_review,"visible native review-only inspector "+name,20)
        dlg.post_message(0x0010)
        wait(lambda:not window(proc.pid,"File Inspector"),"close native inspector",20)
        record("native-file-inspector-review-only",cycle=cycle,filename=name,**receipts[name])
    click(coords=wait(lambda:locate_text(main,"Dashboard",cycle+"-native-dashboard"),"Dashboard",25))
    return receipts

def inspect_schedule_gui_db(db):
    receipts={}
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        for name,fixture in schedule_names.items():
            path=project/name
            row=conn.execute("""SELECT fv.file_version_id,fv.sha256,fv.archive_relpath,er.status,er.diagnostics_json
                FROM file_versions fv JOIN extraction_runs er ON fv.file_version_id=er.file_version_id
                WHERE fv.source_path=? ORDER BY er.rowid DESC LIMIT 1""",(str(path),)).fetchone()
            if not row or row[3]!="PARTIAL":
                return None
            info=json.loads(row[4])
            assert info["schedule_status"]=="REVIEW_ONLY",info
            expected=hashlib.sha256((schedule_fixtures/fixture).read_bytes()).hexdigest()
            assert expected==row[1]==hashlib.sha256(path.read_bytes()).hexdigest()
            assert hashlib.sha256((db.parent/row[2]).read_bytes()).hexdigest()==expected
            if name.endswith(".mpp"):
                assert info["source_kind"]=="MPP_DERIVATIVE"
                if installed_native_gui:
                    assert info.get("process_isolation")=="WINDOWS_APPCONTAINER",info
                assert hashlib.sha256((db.parent/info["derivative_archive_relpath"]).read_bytes()).hexdigest()==info["derivative_sha256"]
            else:
                assert info["source_kind"]=="MSPDI_SOURCE"
                assert not info.get("derivative_sha256")
            all_rows=conn.execute("SELECT record_kind,source_uid,raw_json FROM mspdi_records WHERE file_version_id=? ORDER BY ordinal",(row[0],)).fetchall()
            assert all_rows and info["critical_path_status"]=="NOT_COMPUTED"
            tasks=[json.loads(r[2]) for r in all_rows if r[0]=="task" and r[1]!="0"]
            relations=[json.loads(r[2]) for r in all_rows if r[0]=="relation"]
            assert len(tasks)==16 and len(relations)==8
            assert conn.execute("SELECT COUNT(*) FROM p6_activities").fetchone()[0]==0
            candidate_count=verify_schedule_source_candidates(conn,row[0],info["source_kind"],all_rows)
            receipts[name]={"source":expected,"derivative":info.get("derivative_sha256"),"count":len(all_rows),"candidate_count":candidate_count,"version":row[0],
                "record_sha":hashlib.sha256(json.dumps(all_rows).encode()).hexdigest()}
    return receipts

def exercise_schedule_gui(proc,main,db,cycle):
    global schedule_first_receipts
    if cycle=="first":
        for name,fixture in schedule_names.items():
            shutil.copy2(schedule_fixtures/fixture,project/name)
    receipts=wait(lambda:inspect_schedule_gui_db(db),"real MPP and independent MSPDI source ingest",180)
    wait(lambda:inspect_synced(db),"schedule worker queue settled",60)
    if cycle=="first":
        schedule_first_receipts=receipts
    else:
        assert receipts==schedule_first_receipts,(cycle,receipts,schedule_first_receipts)
    click(coords=wait(lambda:locate_text(main,"Documents",cycle+"-schedule-docs"),"Documents tab",25))
    for name in schedule_names:
        click(coords=wait(lambda:locate_prefix(main,name,cycle+"-schedule-file",receipts[name]["version"][:8]),"schedule exact row "+name,30))
        dlg=wait(lambda:window(proc.pid,"File Inspector"),"schedule file inspector",25)
        dlg.set_focus()
        time.sleep(0.8)
        def visible_review():
            _,img=screenshot(dlg,cycle+"-"+name+"-review")
            labels,_=ocr(np.array(img))
            controls=" ".join(c.window_text() for c in uia.window(handle=dlg.handle).descendants())
            labeltext=(controls+" "+" ".join(str(row[1]) for row in labels or [])).lower().replace("-"," ")
            return "review only" in labeltext and "critical path" in labeltext and "not computed" in labeltext
        wait(visible_review,"visible schedule review-only inspector "+name,20)
        dlg.post_message(0x0010)
        wait(lambda:not window(proc.pid,"File Inspector"),"close schedule inspector",20)
        record("schedule-file-inspector-review-only",cycle=cycle,filename=name,**receipts[name])
    click(coords=wait(lambda:locate_text(main,"Dashboard",cycle+"-schedule-dashboard"),"Dashboard",25))

def exercise_exact_inspector_gui(proc,main,db,cycle):
    from pywinauto.mouse import scroll
    if cycle=="first":
        new=write_revision("BRAVO")
        inspector_sources["new_pdf"]=("Revision.pdf",new)
    def persisted():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            for tag,(name,digest) in inspector_sources.items():
                row=conn.execute("""SELECT fv.archive_relpath,er.status,er.diagnostics_json FROM file_versions fv
                         JOIN extraction_runs er ON fv.file_version_id=er.file_version_id
                         WHERE fv.file_version_id=? ORDER BY er.rowid DESC LIMIT 1""",(digest,)).fetchone()
                if not row or row[1] not in ("SUCCESS","PARTIAL"):
                    return None
                assert hashlib.sha256((db.parent/row[0]).read_bytes()).hexdigest()==digest
                if tag in ("old_pdf","new_pdf") and os.environ.get("SERAPEUM_EXPECT_PDF_VECTOR")=="1":
                    pages=conn.execute("SELECT page_no,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(digest,)).fetchall()
                    assert [n for n,_ in pages]==[1,2], (tag,cycle)
                    for n,meta in pages:
                        meta=json.loads(meta)
                        evidence=meta["native_vector_evidence"]
                        viewports=meta["pdf_viewport_evidence"]["viewports"]
                        assert [(v["declared_ratio"],v["status"]) for v in viewports]==[
                            ("1:50" if tag=="old_pdf" else "1:100","DECLARED_UNVERIFIED"),
                            ("1:20","DECLARED_UNVERIFIED"),("1:25","HOLD")]
                        assert viewports[2]["reason"]=="EXPLICIT_NOT_TO_SCALE"
                        written=meta["pdf_written_anchor_evidence"]
                        assert written["status"]=="CAPTURED"
                        assert written["labels"][0]["literal"]==("352.78 mm" if tag=="old_pdf" else "705.56 mm")
                        sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
                        from src.engine.extractors.pdf_written_anchor import measure_from_page
                        def selector(y,x):
                            return next((p["path_order"],i) for p in evidence["paths"]
                                        for i,item in enumerate(p["items"],1)
                                        if item==["l",[50,y],[x,y]])
                        fields=dict(source_sha=digest,page_no=n,label_index=1,
                                    anchor_line=selector(590,70),measured_line=selector(610,60))
                        measured=measure_from_page(meta,viewport_index=1,**fields)
                        assert measured["status"]=="REVIEW_ONLY", measured
                        assert abs(measured["length_mm"]-(176.39 if tag=="old_pdf" else 352.78))<0.001
                        assert measure_from_page(meta,viewport_index=3,**fields)["status"]=="HOLD"
                        assert evidence["status"]=="CAPTURED" and evidence["calibration"]=="UNVERIFIED", evidence
                        assert evidence["use"]=="SOURCE_REVIEW_ONLY", evidence
                        end=44 if tag=="old_pdf" else 64
                        assert any(["l",[24,100+n*10],[end,100+n*10]] in p["items"] for p in evidence["paths"]), (tag,n,evidence)
                if tag=="dense_pdf":
                    dense_meta=conn.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(digest,)).fetchone()
                    assert dense_meta, "Dense test page absent"
                    dense_vectors=json.loads(dense_meta[0])["native_vector_evidence"]
                    assert dense_vectors["status"]=="PARTIAL" and dense_vectors["issues"]==["VECTOR_BUDGET"],dense_vectors["issues"]
                if tag=="public_pdf":
                    assert row[1]=="SUCCESS"
                    pages=conn.execute("""SELECT page_no,text_content FROM pdf_pages
                                          WHERE file_version_id=? ORDER BY page_no""",(digest,)).fetchall()
                    assert [page[0] for page in pages]==[1]
                    txt=re.sub(r"[^a-z0-9]","",pages[0][1].lower())
                    assert "cuyd" in txt and "uscustomarystandard" in txt and "millimeters" not in txt
                    assert (project/name).read_bytes()==Path(public_pdf_source).read_bytes()
                    assert conn.execute("SELECT COUNT(*) FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]==1
                if tag=="public_ifc":
                    assert row[1]=="SUCCESS"
                    if installed_ifc_gui:
                        meta=conn.execute("SELECT diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(digest,)).fetchone()
                        assert json.loads(meta[0]).get("ifc_process_isolation")=="WINDOWS_APPCONTAINER"
                    rows=conn.execute("""SELECT element_id,lower(entity_type),spatial_container_id FROM ifc_elements
                                         WHERE file_version_id=? AND lower(entity_type) IN
                                         ('ifcdoor','ifcwindow','ifcwallstandardcase')""",(digest,)).fetchall()
                    assert {guid:(typ,storey) for guid,typ,storey in rows}==public_ifc_expected
                    assert len(rows)==94 and (project/name).read_bytes()==Path(public_ifc_source).read_bytes()
                    assert conn.execute("PRAGMA foreign_key_check").fetchall()==[]
                if tag in ("dgn_v7", "dgn_v8"):
                    rowmeta=conn.execute("SELECT diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(digest,)).fetchone()
                    assert rowmeta and rowmeta[0]
                    native=json.loads(rowmeta[0]).get("native_ezdgn", {})
                    assert native.get("reader") == "ezdgn" and native.get("status") == "read_only"
                    assert native.get("entity_count") == (4 if tag=="dgn_v7" else 34)
                    assert native.get("source_sha256") == digest
                    if tag=="dgn_v7": assert native.get("units") == "mu" and "Demo Text" in native.get("text", [])
                    else:
                        assert native.get("units") == [{"master":"m","sub":"mm"}] and "myTéxt" in native.get("text", [])
                        assert any(g.get("kind")=="LINE" and g.get("vertices_master")==[[0.0,1.0,2.0],[3.0,4.0,5.0]] for g in native.get("geometry", []))
                    record("dgn-db-evidence", cycle=cycle, kind=tag, file_version_id=digest,
                           source_sha256=native.get("source_sha256"), status=native.get("status"),
                           reader=native.get("reader"), oracle=("V7-count-text-units" if tag=="dgn_v7" else "V8-count-text-units-line"))
                if tag=="hold":
                    assert row[1]=="PARTIAL"
                table={"old_pdf":"pdf_pages","new_pdf":"pdf_pages","xlsx":"register_rows",
                       "dxf":"cad_entities","ifc":"ifc_elements","xer":"p6_activities"}.get(tag)
                if table:
                    assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE file_version_id=?",(digest,)).fetchone()[0]>0
                assert conn.execute("SELECT COUNT(*) FROM extraction_runs WHERE file_version_id=?",(digest,)).fetchone()[0]==1
        return inspect_synced(db)
    wait(persisted,"exact inspector fixture source hashes and versions",160)
    click(coords=wait(lambda:locate_text(main,"Documents",cycle+"-exact-docs"),"Documents tab",25))
    def visible(dlg,stage):
        _,img=screenshot(dlg,stage)
        labels,_=ocr(np.array(img))
        controls=" ".join(c.window_text() for c in uia.window(handle=dlg.handle).descendants())
        return (controls+" "+" ".join(str(row[1]) for row in labels or [])).lower()
    def open_exact(name,digest):
        # The CTk entry placeholder can be absent while focused.
        # The fixed 340-pixel field sits immediately left of Find version.
        # Click the center-right part of that actual field using its button anchor.
        find=wait(lambda:locate_text(main,"Find version",cycle+"-find-version"),"find version button",20)
        click(coords=(find[0]-150,find[1]))
        send_keys("^a")
        send_keys(digest,with_spaces=True,pause=0.01)
        screenshot(main,cycle+"-filter-typed-"+digest[:8])
        click(coords=find)
        def exact_row():
            # Never mistake the search field (full digest) for the visible
            # document row, whose label includes filename and [short digest].
            r,img=screenshot(main,cycle+"-exact-row-"+digest[:8])
            labels,_=ocr(np.array(img))
            candidates=[]
            for quad,label,score in labels or []:
                if score<0.65:
                    continue
                matched=visible_revision_row(label, name, digest)
                if not matched:
                    # A tiny final hex glyph can vanish only in whole-window OCR.
                    # Locate a candidate crop, but require the complete expected
                    # bracket there and keep archive/digest verification unchanged.
                    partial=re.fullmatch(r"([^\[]+)\s*\[([0-9a-f]{6,7})\]",str(label).strip().casefold())
                    if partial and partial[1].strip()==name.casefold() and digest[:8].startswith(partial[2]):
                        x0=max(0,int(min(pt[0] for pt in quad))-24)
                        y0=max(0,int(min(pt[1] for pt in quad))-18)
                        x1=min(img.width,int(max(pt[0] for pt in quad))+24)
                        y1=min(img.height,int(max(pt[1] for pt in quad))+18)
                        cropped=img.crop((x0,y0,x1,y1)).resize(((x1-x0)*3,(y1-y0)*3),Image.Resampling.LANCZOS)
                        high,_=ocr(np.array(cropped))
                        expected=" ".join(f"{name} [{digest[:8]}]".casefold().split())
                        matched=any(" ".join(str(candidate).casefold().split())==expected and confidence>=0.65
                                    for _,candidate,confidence in high or [])
                if matched:
                    candidates.append((r.left+int(sum(p[0] for p in quad)/4),r.top+int(sum(p[1] for p in quad)/4)))
            return candidates[0] if len(candidates)==1 else None
        click(coords=wait(exact_row,"exact filtered document row "+name+" "+digest[:8],25))
        return wait(lambda:window(proc.pid,"File Inspector"),"exact-version inspector",20)
    tags=("public_ifc",) if public_ifc_source else (("public_pdf",) if public_pdf_source else ("old_pdf","new_pdf","xlsx","dxf","ifc","xer","hold") + (("dgn_v7","dgn_v8") if dgn_fixtures else ()))
    if "dense_pdf" in inspector_sources and cycle in ("first","restored"):
        tags+=("dense_pdf",)
    for tag in tags:
        name,digest=inspector_sources[tag]
        dlg=open_exact(name,digest)
        dlg.set_focus()
        def review():
            text=visible(dlg,cycle+"-"+tag+"-review")
            # OCR can omit repeated hex digits; require two non-overlapping\n            # 12-character exact digest spans, the actual filename and archive status.\n            assert sum(digest[i:i+12] in text for i in (0,12,24,36,48))>=2 and name.casefold() in text and "file inspector failed" not in text,text
            assert "verified" in text or tag=="hold",text
            return True
        wait(review,"exact source and archive status "+tag,25)
        record("exact-inspector-archive-visible",cycle=cycle,kind=tag,version=digest)
        if tag in ("old_pdf","new_pdf"):
            marker="alpha" if tag=="old_pdf" else "bravo"
            click(coords=wait(lambda:locate_grouped_text(dlg,"Original Source",cycle+"-original-tab"),"Original Source tab",20))
            def original(n):
                text=visible(dlg,cycle+"-"+tag+"-original-"+str(n))
                return marker in text and f"page{n}" in text.replace(" ","") and digest[:12] in text.replace("o","0")
            wait(lambda:original(1),"exact archived page 1 "+tag,25)
            record("exact-rendered-page",cycle=cycle,kind=tag,page=1,marker=marker,version=digest)
            click(coords=wait(lambda:locate_grouped_text(dlg,"Next page",cycle+"-next-page"),"next original page",20))
            wait(lambda:original(2),"exact archived page 2 "+tag,25)
            record("exact-rendered-page",cycle=cycle,kind=tag,page=2,marker=marker,version=digest)
            if os.environ.get("SERAPEUM_EXPECT_PDF_VECTOR")=="1" or os.environ.get("SERAPEUM_EXPECT_PDF_BACKEND")=="pdfium":
                if os.environ.get("SERAPEUM_EXPECT_PDF_BACKEND")=="pdfium":
                    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as check:
                        raw=check.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(digest,)).fetchall()
                        assert len(raw)==2
                        for (md,) in raw:
                            manifest=json.loads(md)["pdfium_raw_vector_manifest"]
                            assert manifest["source_sha256"]==digest and manifest["status"]=="RAW_VECTOR_CAPTURED"
                            assert manifest["counts"]["paths"]==3
                    record("pdfium-raw-exact-version-persisted",cycle=cycle,kind=tag,version=digest,pages=2,paths_per_page=3)
                else:
                    record("pdf-vector-exact-version-persisted",cycle=cycle,kind=tag,version=digest,pages=2,calibration="UNVERIFIED")
                    record("pdf-viewports-exact-version-persisted",cycle=cycle,kind=tag,version=digest,views=3,nts="HOLD")
                    record("pdf-written-anchor-exact-version-persisted",cycle=cycle,kind=tag,version=digest,pages=2,measurement="REVIEW_ONLY",length_mm=176.39 if tag=="old_pdf" else 352.78)
                if (cycle,tag) in (("first","old_pdf"),("restored","new_pdf")):
                    click(coords=wait(lambda:locate_text(dlg,"Measure",cycle+"-measure"),"Measure on the archived page",20))
                    measure=wait(lambda:window(proc.pid,"Measure archived PDF"),"measure window",20)
                    measure.set_focus()
                    def page_rect():
                        import cv2
                        rect,img=screenshot(measure,cycle+"-measure-page")
                        white=(np.min(np.asarray(img),axis=-1)>246).astype("uint8")
                        count,_,stats,_=cv2.connectedComponentsWithStats(white)
                        for n in sorted(range(1,count),key=lambda i:stats[i][4],reverse=True):
                            x,y,w,h,area=map(int,stats[n])
                            if w>240 and h>340 and abs(w/h-595/842)<0.035 and area>0.8*w*h:
                                return rect.left+x,rect.top+y,w,h
                    x,y,w,h=wait(page_rect,"locate the exact white PDF canvas",15)
                    for sx,sy,phrase in (
                        (45,565,"Click the written dimension"),
                        (75 if os.environ.get("SERAPEUM_EXPECT_PDF_BACKEND")=="pdfium" else 62,582 if os.environ.get("SERAPEUM_EXPECT_PDF_BACKEND")=="pdfium" else 580,"matching dimension line"),
                        (60,590,"separate line you want"),
                        (56,610,("176.39 mm" if tag=="old_pdf" else "352.78 mm"))):
                        click(coords=(round(x+sx*w/595),round(y+sy*h/842)))
                        wait(lambda:locate_grouped_text(measure,phrase,cycle+"-measure-step"),phrase,20)
                        if phrase=="matching dimension line":
                            click(coords=wait(lambda:locate_text(measure,"Zoom in",cycle+"-measure-zoom-in"),"Zoom in",20))
                            wait(lambda:locate_grouped_text(measure,"150%",cycle+"-measure-zoomed"),"150 percent",20)
                            # Fit must preserve the written selection and resume the same workflow.
                            click(coords=wait(lambda:locate_text(measure,"Fit page",cycle+"-measure-fit"),"Fit page",20))
                            wait(lambda:locate_grouped_text(measure,"100%",cycle+"-measure-fitted"),"100 percent",20)
                            wait(lambda:locate_grouped_text(measure,phrase,cycle+"-measure-kept"),"anchor selection survived zoom",20)
                            x,y,w,h=wait(page_rect,"locate fitted PDF after zoom",15)
                            record("archived-pdf-measurement-zoom-return",cycle=cycle,kind=tag,
                                   anchor_selected=True,levels=[100,150,100])
                    record("archived-pdf-measurement-visible",cycle=cycle,kind=tag,version=digest,
                           page=2,length_mm=176.39 if tag=="old_pdf" else 352.78)
                    measure.close()
                    wait(lambda:not window(proc.pid,"Measure archived PDF"),"measure window closed",10)
                    click(coords=wait(lambda:locate_grouped_text(dlg,"Written size",cycle+"-written-button"),
                                      "Written size on exact archived page",20))
                    measure=wait(lambda:window(proc.pid,"Read written size"),"written size window",20)
                    measure.set_focus()
                    x,y,w,h=wait(page_rect,"locate written-size PDF canvas",15)
                    click(coords=(round(x+(75 if os.environ.get("SERAPEUM_EXPECT_PDF_BACKEND")=="pdfium" else 62)*w/595),round(y+(582 if os.environ.get("SERAPEUM_EXPECT_PDF_BACKEND")=="pdfium" else 580)*h/842)))
                    written="352.78 mm" if tag=="old_pdf" else "705.56 mm"
                    def written_visible():
                        contents=visible(measure,cycle+"-written-result")
                        # OCR/UIA may split words across lines, omit punctuation or join the unit.
                        # Still require the exact number/unit and the explicit not-measured qualifier.
                        number=written.split()[0]
                        exact_value=re.search(r"\bwritten\s*[:;]?\s*"+re.escape(number)+r"\s*mm\b",contents)
                        qualifier=re.search(r"\breview\s+only\s*[,;:.]?\s*not\s+measured\b",contents)
                        return bool(exact_value and qualifier)
                    wait(written_visible,"written value is visible and explicitly not measured",25)
                    record("archived-pdf-written-size-visible",cycle=cycle,kind=tag,version=digest,
                           page=2,written=written,status="WRITTEN_TEXT_REVIEW_ONLY")
                    measure.close()
                    wait(lambda:not window(proc.pid,"Read written size"),"written size window closed",10)
        elif tag=="dense_pdf":
            click(coords=wait(lambda:locate_grouped_text(dlg,"Original Source",cycle+"-dense-original"),"Original Source tab",20))
            click(coords=wait(lambda:locate_text(dlg,"Measure",cycle+"-dense-measure"),"Measure dense archived page",20))
            measure=wait(lambda:window(proc.pid,"Measure archived PDF"),"dense measure window",20)
            measure.set_focus()
            def dense_rect():
                import cv2
                rect,img=screenshot(measure,cycle+"-dense-page")
                white=(np.min(np.asarray(img),axis=-1)>246).astype("uint8")
                count,_,stats,_=cv2.connectedComponentsWithStats(white)
                for k in sorted(range(1,count),key=lambda i:stats[i][4],reverse=True):
                    x,y,w,h,area=map(int,stats[k])
                    if w>240 and h>340 and abs(w/h-595/842)<0.035 and area>0.8*w*h:
                        return rect.left+x,rect.top+y,w,h
            x,y,w,h=wait(dense_rect,"exact dense archived source image",20)
            for sx,sy,phrase in ((37,560,"of the region"),(108,638,"Region recovered"),
                (62,580,"matching dimension line"),(60,590,"separate line you want"),(55,610,"176.39 mm")):
                click(coords=(round(x+sx*w/595),round(y+sy*h/842)))
                wait(lambda:locate_grouped_text(measure,phrase,cycle+"-region-step"),phrase,36)
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
                md=json.loads(conn.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(digest,)).fetchone()[0])
                assert md["native_vector_evidence"]["status"]=="PARTIAL"
            record("archived-dense-region-measurement-visible",cycle=cycle,version=digest,page=1,
                   length_mm=176.39,whole_page="PARTIAL")
            measure.close()
            wait(lambda:not window(proc.pid,"Measure archived PDF"),"dense measurement closed",12)
        elif tag=="public_pdf":
            click(coords=wait(lambda:locate_grouped_text(dlg,"Original Source",cycle+"-fhwa-original"),"Original Source tab",20))
            # Compare visible drawing pixels with a distinctive portion of the exact
            # publisher sheet, in addition to checking visible page/edition identity.
            # This does not require tiny lettering inside a wide-format plan to OCR.
            import cv2
            import fitz
            with fitz.open(public_pdf_source) as sheet:
                page=sheet[0]
                scale=min(540/page.rect.width,460/page.rect.height,2.0)
                pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False)
                source=np.frombuffer(pix.samples,dtype=np.uint8).reshape(pix.height,pix.width,3)
                gray=cv2.cvtColor(source,cv2.COLOR_RGB2GRAY)
                patch=gray[int(gray.shape[0]*.14):int(gray.shape[0]*.6),int(gray.shape[1]*.1):int(gray.shape[1]*.6)]
            assert patch.std()>15, "Reference patch lacks distinctive graphics"
            templates=[cv2.resize(patch,None,fx=k,fy=k,interpolation=cv2.INTER_LINEAR)
                       for k in (.8,.9,1.0,1.1,1.2,1.25,1.4,1.5,1.75,2.0)]
            def fhwa_original_visible():
                for win,scope in ((main,"desktop"),(dlg,"inspector")):
                    _,img=screenshot(win,cycle+"-fhwa-original-"+scope)
                    frame=np.array(img.convert("RGB"))
                    rows,_=ocr(frame)
                    lines=[re.sub(r"[^a-z0-9]","",str(row[1]).lower()) for row in (rows or [])]
                    joined="".join(lines)
                    banner="verifiedarchivedpdffhwa6015pdfpage11" in joined and digest[:10] in joined
                    if not banner:
                        continue
                    view=cv2.cvtColor(frame,cv2.COLOR_RGB2GRAY)
                    score=max((cv2.minMaxLoc(cv2.matchTemplate(view,f,cv2.TM_CCOEFF_NORMED))[1]
                               for f in templates if f.shape[0]<=view.shape[0] and f.shape[1]<=view.shape[1]),default=0)
                    observed_heading=any(h in joined for h in (
                        "wingwallplan","pipeculvert","wingwallelevation","wzngwallelevation"))
                    if score>=.70 or observed_heading:
                        record("public-pdf-rendered-match",cycle=cycle,scope=scope,
                               raster_score=round(score,3),visible_heading=observed_heading)
                        return True
                return False
            wait(fhwa_original_visible,"rendered archived FHWA drawing and page 1",25)
            record("public-pdf-archived-render-verified",cycle=cycle,page=1,version=digest,unit="CUYD",no_reimport=True)
        elif tag=="public_ifc":
            record("public-ifc-storeys-verified",cycle=cycle,elements=94,storeys=4,version=digest,no_reimport=True)
        elif tag in ("dgn_v7", "dgn_v8"):
            text=visible(dlg,cycle+"-"+tag+"-review")
            assert "dgn native reader" in text and "review only" in text, text
            record("dgn-review-only-inspector",cycle=cycle,kind=tag,version=digest)
        elif tag!="hold":
            click(coords=wait(lambda:locate_grouped_text(dlg,"Raw Deterministic Extraction",cycle+"-raw-tab"),"Raw extraction tab",20))
            expected={"xlsx":"cement","dxf":"walls","ifc":"testwall","xer":"successor"}[tag]
            def raw_visible():
                text=visible(dlg,cycle+"-"+tag+"-raw")
                # OCR may separate underscores; preserve actual semantic label.
                return expected.replace("_","") in text.replace("_","").replace(" ","")
            if not raw_visible():
                box=dlg.rectangle()
                for _ in range(8):
                    scroll(coords=(box.left+box.width()//2,box.top+int(box.height()*0.66)),wheel_dist=-3)
                    time.sleep(0.35)
                    if raw_visible(): break
                else:
                    raise AssertionError("Visible raw source record missing: "+tag)
        else:
            wait(lambda:"partial" in visible(dlg,cycle+"-unsupported"),"unsupported archive hold",20)
        dlg.post_message(0x0010)
        wait(lambda:not window(proc.pid,"File Inspector"),"close exact inspector",20)
        record("exact-source-inspector",cycle=cycle,kind=tag,source=name,version=digest)
    find=wait(lambda:locate_text(main,"Find version",cycle+"-clear-final"),"find version button",20)
    click(coords=(find[0]-150,find[1]))
    send_keys("^a{BACKSPACE}")
    click(coords=find)
    click(coords=wait(lambda:locate_text(main,"Dashboard",cycle+"-exact-dashboard"),"Dashboard",25))

def exercise_reference_gui(proc,main,db,cycle):
    code,publisher,kind=("ADA Standards for Accessible Design","US Department of Justice","STANDARD") if public_reference_gui else ("Synthetic UI code","Test issuer","CODE")
    def locate_global():
        return next(iter(root.rglob("global.sqlite3")),None)
    global_path=wait(locate_global,"global database",15)
    def receipts():
        with closing(sqlite3.connect(global_path.as_uri()+"?mode=ro",uri=True)) as conn:
            rows=conn.execute("SELECT id,meta FROM standards").fetchall()
            out={}
            for sid,raw in rows:
                meta=json.loads(raw)
                if meta.get("code")!=code: continue
                edition=meta["edition"]
                source=ref_sources[edition]
                expected=hashlib.sha256(source.read_bytes()).hexdigest()
                assert meta["source_sha256"]==expected and meta["publisher"]==publisher
                assert hashlib.sha256((global_path.parent/meta["archive_relpath"]).read_bytes()).hexdigest()==expected
                assert meta["share_confirmed"] is True and meta["source_type"]==kind
                clauses=conn.execute("SELECT path,text,meta FROM clauses WHERE standard_id=?",(sid,)).fetchall()
                assert clauses and (public_reference_sentence if public_reference_gui else "المساحة") in clauses[0][1] and json.loads(clauses[0][2])["source_sha256"]==expected
                out[edition]=(sid,meta["file_version_id"],meta["authority_status"],expected)
            assert conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            return out
    def selected():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            row=conn.execute("SELECT value_json FROM kv WHERE key LIKE 'reference:active:%'").fetchone()
            if not row: return []
            key="reference:set:"+json.loads(row[0])
            result=conn.execute("SELECT value_json FROM kv WHERE key=?",(key,)).fetchone()
            return json.loads(result[0]).get("items",[]) if result else []
    def check_selected(edition):
        items=selected()
        active=[i for i in items if i["status"]=="SELECTED"]
        return len(active)==1 and active[0]["edition"]==edition
    def text_view(w,stage):
        _,img=screenshot(w,stage)
        labels,_=ocr(np.array(img))
        return " ".join(str(row[1]) for row in labels or []).casefold()
    def enter_reference(edition,approve):
        click(coords=wait(lambda:locate_text(main,"Add reference",cycle+"-add"),"Add reference",25))
        dlg=wait(lambda:window(proc.pid,"Choose local reference source"),"reference file picker",25)
        dlg.set_focus()
        send_keys("%n")
        send_keys(str(ref_sources[edition]),with_spaces=True,pause=0.01)
        send_keys("{ENTER}")
        accept_dialog(proc,"Cross-project reference permission","Yes" if approve else "No")
        if not approve:
            record("reference-promotion-declined",cycle=cycle)
            return
        for value in (code,edition,"US" if public_reference_gui else ("UNKNOWN" if edition=="UNKNOWN" else "Test"),publisher,kind):
            dlg=wait(lambda:window(proc.pid,"Reference identity"),"reference identity field",25)
            dlg.set_focus()
            send_keys(value,with_spaces=True,pause=0.01)
            send_keys("{ENTER}")
            time.sleep(0.55)
        def reference_ready():
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
                failed=conn.execute("SELECT error_text FROM job_queue WHERE status='FAILED'").fetchall()
                if failed:
                    raise AssertionError("Reference job failed: "+str(failed))
            return edition in receipts()
        wait(reference_ready,"reference persisted "+edition,60)
        click(coords=wait(lambda:locate_text(main,"Reference library",cycle+"-library-refresh"),"refresh reference library",20))
        record("reference-source-import",cycle=cycle,edition=edition,authority=receipts()[edition][2])
    def filter_version(version):
        find=wait(lambda:locate_text(main,"Find version",cycle+"-reference-filter"),"Find version",20)
        click(coords=(find[0]-150,find[1]))
        send_keys("^a")
        send_keys(version,with_spaces=True,pause=0.01)
        click(coords=find)
    def pin(edition):
        rid,vid,state,digest=receipts()[edition]
        filter_version(vid)
        click(coords=wait(lambda:locate_grouped_text(main,"Select edition",cycle+"-pin-"+edition),"select exact edition "+edition,25))
        accept_dialog(proc,"Select reference edition","Yes")
        accept_dialog(proc,"Reference selected","OK")
        wait(lambda:check_selected(edition),"persisted exact selection "+edition,20)
        record("reference-edition-pinned",cycle=cycle,edition=edition,version=vid,source_sha=digest)
    def search(marker):
        click(coords=wait(lambda:locate_text(main,"Selected references",cycle+"-selected"),"Selected references",25))
        dlg=wait(lambda:window(proc.pid,"Project selected references"),"project reference search",20)
        dlg.set_focus()
        pos=wait(lambda:locate_text(dlg,"Search selected references",cycle+"-reference-query"),"reference search field",20)
        click(coords=pos)
        send_keys("door openings" if public_reference_gui else "bearing",with_spaces=True)
        # The real CTk entry binds Return to the same user-facing search command.
        # OCR sees the button but its score can be below the click threshold.
        send_keys("{ENTER}")
        def verified():
            visible=text_view(dlg,cycle+"-reference-result-"+marker)
            return marker.casefold() in visible and "review" in visible and ("blue-24" not in visible if marker=="GREEN-26" else "green-26" not in visible)
        wait(verified,"exact edition visible bilingual reference excerpt "+marker,25)
        record("reference-search-selected-only",cycle=cycle,marker=marker)
        dlg.post_message(0x0010)
        wait(lambda:not window(proc.pid,"Project selected references"),"close selected references",20)
    click(coords=wait(lambda:locate_text(main,"Documents",cycle+"-reference-docs"),"Documents tab",25))
    if public_reference_gui:
        if cycle=="first":
            enter_reference("2010",True)
            pin("2010")
        assert check_selected("2010") and set(receipts())=={"2010"}
        search("815")
        assert len(selected())==1
        record("public-ada-excerpt-pinned-and-visible",cycle=cycle,edition="2010")
        click(coords=wait(lambda:locate_text(main,"Dashboard",cycle+"-reference-dashboard"),"Dashboard",25))
        return
    if cycle=="first":
        enter_reference("PRIVATE",False)
        assert not receipts()
        for edition in ("2024","2026","UNKNOWN"):
            enter_reference(edition,True)
        assert receipts()["UNKNOWN"][2]=="IDENTITY_HOLD"
        click(coords=wait(lambda:locate_text(main,"Reference library",cycle+"-ref-lib"),"reference library",20))
        pin("2024")
        search("BLUE-24")
        pin("2026")
        search("GREEN-26")
    else:
        assert check_selected("2026") and receipts()["UNKNOWN"][2]=="IDENTITY_HOLD"
        search("GREEN-26")
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM file_versions WHERE source_path LIKE ?",("%Synthetic_Refs%",)).fetchone()[0]==0
    assert set(receipts())=={"2024","2026","UNKNOWN"}
    assert len(selected())==2 and [i["status"] for i in selected()]==["SUPERSEDED","SELECTED"]
    record("reference-isolation-authority-retained",cycle=cycle,editions=3,selected="2026",held="UNKNOWN",private_excluded=True)
    if cycle=="first" and os.environ.get("SERAPEUM_VERIFY_SHARED_SWITCH")=="1":
        original_db=db
        library_before=global_path.stat()
        original_refs=receipts()
        alternate=evidence.parent/"Reference_Project_B"
        alternate.mkdir()
        (alternate/"b-only.txt").write_text("Synthetic B-only project source.",encoding="utf-8")

        def mount_other(folder, tag):
            click(coords=wait(lambda:locate_text(main,"Dashboard",tag+"-dashboard"),"Dashboard before switch",25))
            click(coords=wait(lambda:locate_text(main,"Close Project",tag+"-close"),"Close Project",25))
            choose_folder(proc,"Select SerapeumAI Project Folder",folder,tag)
            opened=wait(lambda:next(iter((folder/".serapeum").glob("serapeum_*.sqlite3")),None),"project database after switch",35)
            wait(lambda:locate_text(main,"Project: "+folder.name,tag+"-opened"),"exact active project status",25)
            return opened

        db=mount_other(alternate,"shared-b")
        assert db!=original_db and not selected(), db
        click(coords=wait(lambda:locate_text(main,"Chat","shared-b-chat") or
                          locate_grouped_text(main,"Expert Chat","shared-b-expert"),"B Chat",25))
        wait(lambda:locate_grouped_text(main,"Project chat ready","shared-b-chat-ready"),"B has source, but context still missing",40)
        attach=wait(lambda:locate_text(main,"Attach","shared-b-attach"),"Attach",25)
        send=wait(lambda:locate_text(main,"Send","shared-b-send"),"Send",25)
        query="Calculate room volume for project B."
        prepare_exact_chat_input(main,query,"shared-b",attach,send)
        record("second-project-chat-prompt-visible", exact_entry_readback=True)
        # The tiny selected composer was proven exact. Use the actual Send
        # control, rather than assuming keyboard focus survived screenshot/OCR.
        click(coords=send)
        wait(lambda:locate_grouped_text(main,query,"shared-b-submitted"),"B submitted exact prompt",20)
        wait(lambda:locate_grouped_text(main,"Set Project Context","shared-b-context-held"),"missing context refuses engineering work",25)
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            assert not conn.execute("SELECT 1 FROM engineering_work_runs").fetchone()
        click(coords=wait(lambda:locate_text(main,"Dashboard","shared-b-back"),"B Dashboard",25))
        click(coords=wait(lambda:locate_text(main,"Project Context","shared-b-context"),"B Project Context",25))
        dlg=wait(lambda:window(proc.pid,"Project engineering context"),"B context dialog",25)
        dlg.set_focus()
        wait(lambda:locate_text(dlg,"No saved context","shared-b-context-empty"),"B must not inherit A context",20)
        for name in ("Technical Consultant","Str","DESIGN"):
            click(coords=wait(lambda:locate_grouped_text(dlg,name,"shared-b-context-option"),"B "+name,20))
        for label,value in (("Enter project substage","Design development"),("Enter context reason","Shared library GUI fixture")):
            click(coords=wait(lambda:locate_text(dlg,label,"shared-b-context-entry"),"B "+label,20))
            send_keys(value,with_spaces=True,pause=0.01)
        click(coords=wait(lambda:locate_text(dlg,"Save project context","shared-b-context-save"),"B save context",20))
        wait(lambda:not window(proc.pid,"Project engineering context"),"B context saved",25)
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            assert conn.execute("SELECT revision,role,discipline,stage,substage FROM engineering_project_contexts").fetchall()==[
                (1,"Technical Consultant","Str","DESIGN","Design development")]
        click(coords=wait(lambda:locate_text(main,"Documents","shared-b-docs"),"B Documents",25))
        click(coords=wait(lambda:locate_text(main,"Reference library","shared-b-library"),"B reference library",20))
        pin("2024")
        search("BLUE-24")
        assert receipts()==original_refs
        db=mount_other(project,"shared-a-return")
        assert db==original_db and check_selected("2026") and inspect_context(db)
        click(coords=wait(lambda:locate_text(main,"Documents","shared-a-return-docs"),"A Documents",25))
        search("GREEN-26")
        stat_now=global_path.stat()
        assert (stat_now.st_ino,stat_now.st_dev)==(library_before.st_ino,library_before.st_dev)
        assert receipts()==original_refs
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            assert not conn.execute("SELECT 1 FROM file_versions WHERE source_path LIKE '%Reference_Project_B%'").fetchone()
        record("mounted-shared-library-a-b-a",a_edition="2026",b_edition="2024",
               one_installation_library=True,distinct_project_databases=True,
               independent_engineering_contexts=True,engineering_request_without_context_held=True)

    click(coords=wait(lambda:locate_text(main,"Dashboard",cycle+"-reference-dashboard"),"Dashboard",25))

def exercise_procedure_gui(proc,main,db,cycle):
    global_path=wait(lambda:next(iter(root.rglob("global.sqlite3")),None),"global database",15)
    project_id=None
    expected_targets=("ETHICS","PRACTICE","U01","U02","U03","U04","U05")
    target_labels={"ETHICS":"Ethics","PRACTICE":"Practice","U01":"Requirement",
                   "U02":"Revision","U03":"Quantities","U04":"BOQ","U05":"Programme"}
    def visual(w,stage):
        _,img=screenshot(w,stage)
        labels,_=ocr(np.array(img))
        return " ".join(str(row[1]) for row in labels or []).casefold()
    def sources():
        result={}
        with closing(sqlite3.connect(global_path.as_uri()+"?mode=ro",uri=True)) as conn:
            for rid,raw in conn.execute("SELECT id,meta FROM standards").fetchall():
                meta=json.loads(raw)
                typ=meta.get("source_type")
                if typ not in procedure_sources: continue
                path,code,marker=procedure_sources[typ]
                if meta.get("code")!=code: continue
                digest=hashlib.sha256(path.read_bytes()).hexdigest()
                assert meta["source_sha256"]==digest and meta["edition"]=="2024" and meta["publisher"]=="Test issuer"
                assert hashlib.sha256((global_path.parent/meta["archive_relpath"]).read_bytes()).hexdigest()==digest
                clauses=conn.execute("SELECT path,text,meta FROM clauses WHERE standard_id=?",(rid,)).fetchall()
                assert len(clauses)==1 and marker in clauses[0][1]
                result[typ]={"id":rid,"version":meta["file_version_id"],"digest":digest,
                             "locator":clauses[0][0],"clause_sha":hashlib.sha256(clauses[0][1].encode("utf-8")).hexdigest()}
        return result
    def selected():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            row=conn.execute("SELECT value_json FROM kv WHERE key LIKE 'reference:active:%'").fetchone()
            if not row: return []
            key="reference:set:"+json.loads(row[0])
            value=conn.execute("SELECT value_json FROM kv WHERE key=?",(key,)).fetchone()
            return [i for i in json.loads(value[0])["items"] if i["status"]=="SELECTED"] if value else []
    def bindings():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            rows=conn.execute("SELECT target,revision,source_json,context_json,reason,binding_id,catalog_sha256 FROM engineering_procedure_bindings ORDER BY target").fetchall()
            out={}
            for target,rev,source,context,reason,bid,contract in rows:
                meta=json.loads(source);ctx=json.loads(context)
                typ=target if target in ("ETHICS","PRACTICE") else "TECHNIQUE"
                receipt=sources()[typ]
                assert rev==1 and meta["standard_id"]==receipt["id"] and meta["source_sha256"]==receipt["digest"]
                assert meta["locator"]==receipt["locator"] and meta["clause_sha256"]==receipt["clause_sha"]
                assert ctx["revision"]==1 and ctx["stage"]=="TENDER" and ctx["role"]=="Contractor"
                assert reason=="Synthetic GUI applicability" and len(contract)==64
                out[target]=bid
            assert conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            assert conn.execute("SELECT COUNT(*) FROM file_versions WHERE source_path LIKE ?",("%Synthetic_Refs%",)).fetchone()[0]==0
            return out
    click(coords=wait(lambda:locate_text(main,"Documents",cycle+"-procedure-docs"),"Documents tab",25))
    if cycle=="first":
        for typ,(path,code,marker) in procedure_sources.items():
            click(coords=wait(lambda:locate_text(main,"Add reference",cycle+"-procedure-add"),"Add reference",25))
            dlg=wait(lambda:window(proc.pid,"Choose local reference source"),"reference picker",25)
            dlg.set_focus()
            send_keys("%n")
            send_keys(str(path),with_spaces=True,pause=0.01)
            send_keys("{ENTER}")
            accept_dialog(proc,"Cross-project reference permission","Yes")
            for value in (code,"2024","Test","Test issuer",typ):
                dlg=wait(lambda:window(proc.pid,"Reference identity"),"reference identity",25)
                dlg.set_focus()
                send_keys(value,with_spaces=True,pause=0.01)
                send_keys("{ENTER}")
                time.sleep(0.55)
            wait(lambda:typ in sources(),"persisted exact procedure reference "+typ,60)
            click(coords=wait(lambda:locate_text(main,"Reference library",cycle+"-procedure-refresh"),"Reference library",20))
            rid=sources()[typ]
            find=wait(lambda:locate_text(main,"Find version",cycle+"-procedure-filter"),"Find version",20)
            click(coords=(find[0]-150,find[1]))
            send_keys("^a")
            send_keys(rid["version"],with_spaces=True,pause=0.01)
            click(coords=find)
            click(coords=wait(lambda:locate_grouped_text(main,"Select edition",cycle+"-procedure-pin-"+typ),"Select edition",25))
            accept_dialog(proc,"Select reference edition","Yes")
            accept_dialog(proc,"Reference selected","OK")
            wait(lambda:any(i["standard_id"]==rid["id"] for i in selected()),"exact procedure source selected",20)
            record("procedure-source-pinned",cycle=cycle,source_type=typ,version=rid["version"],source_sha=rid["digest"])
        assert not bindings()
        # Resolve the active project only after the fixture references have
        # been pinned; never let an empty fallback make a broad key match.
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as _conn:
            _active_keys=[row[0] for row in _conn.execute(
                "SELECT key FROM kv WHERE key LIKE 'reference:active:%'").fetchall()]
        assert len(_active_keys)==1 and _active_keys[0].startswith("reference:active:")
        project_id=_active_keys[0].split("reference:active:",1)[1]
        assert project_id
        # Exercise the real Documents > Selected references governing-clause
        # control.  This is deliberately a different source from the saved
        # TECHNIQUE method; the backend EV64/EV60 tests cover the mounted U03
        # hand-off, while this lane proves the packaged UI persists and clears
        # the project-scoped choice.
        gov = sources()["PRACTICE"]
        click(coords=wait(lambda:locate_text(main,"Selected references",cycle+"-governing-open"),
                          "selected references governing control",25))
        govdlg=wait(lambda:window(proc.pid,"Project selected references"),
                    "project selected references governing dialog",20)
        govdlg.set_focus()
        query_label=wait(lambda:locate_text(govdlg,"Search selected references",cycle+"-governing-query"),
                         "selected reference search field",20)
        click(coords=(query_label[0]+220,query_label[1])); send_keys("Synthetic practice",with_spaces=True)
        send_keys("{ENTER}")
        click(coords=wait(lambda:locate_grouped_text(govdlg,"Choose governing clause",cycle+"-governing-choices"),
                          "open explicit governing clause options",20))
        wait(lambda:locate_grouped_text(govdlg,"Choose Synthetic method",cycle+"-governing-method-option"),
             "separate method search result",20)
        practice_option=wait(lambda:locate_grouped_text(govdlg,"Choose Synthetic practice",cycle+"-governing-practice-option"),
                             "explicit practice clause option",20)
        def governing_saved():
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
                row=conn.execute("SELECT value_json FROM kv WHERE key=?",(f"reference:governing:{project_id}",)).fetchone()
                value=json.loads(row[0]) if row else None
                return value=={"standard_id":gov["id"],"path":gov["locator"]}
        assert not governing_saved(), "search must not silently choose governing authority"
        click(coords=practice_option)
        wait(governing_saved,"project-scoped governing clause persisted",20)
        record("governing-clause-selected-in-packaged-ui",cycle=cycle,project=project_id,
               standard_id=gov["id"],locator=gov["locator"],method_source=sources()["TECHNIQUE"]["id"],
               distinct_from_method=True,backend_contract="EV64")
        click(coords=wait(lambda:locate_text(govdlg,"Clear governing clause",cycle+"-governing-clear"),
                          "clear governing clause",20))
        def governing_cleared():
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
                row=conn.execute("SELECT value_json FROM kv WHERE key=?",(f"reference:governing:{project_id}",)).fetchone()
                return row is None or json.loads(row[0]) is None
        wait(governing_cleared,"project-scoped governing clause cleared",20)
        record("governing-clause-cleared-in-packaged-ui",cycle=cycle,project=project_id,
               project_scoped_key_cleared=True)
        govdlg.post_message(0x0010)
        wait(lambda:not window(proc.pid,"Project selected references"),"close governing dialog",20)
    assert set(sources())==set(procedure_sources) and len(selected())==3
    click(coords=wait(lambda:locate_grouped_text(main,"Methods & ethics",cycle+"-methods-button"),"Methods & ethics",25))
    dlg=wait(lambda:window(proc.pid,"Engineering methods and ethics"),"methods dialog",25)
    dlg.set_focus()
    def select_target(t):
        click(coords=wait(lambda:locate_text(dlg,target_labels[t],cycle+"-target-"+t),"visible method selector "+t,20))
        time.sleep(0.45)
    def button(label):
        click(coords=wait(lambda:locate_grouped_text(dlg,label,cycle+"-"+label.replace(" ","-")),"visible "+label,20))
    def current_status(t,state):
        text=visual(dlg,cycle+"-status-"+t)
        # Verify the exact status line, not a second optional OCR paragraph.
        # Persisted source identity, applicability reason and clause digest
        # are independently asserted in bindings() on every cycle.
        compact="".join(c for c in text if c.isalnum())
        target_ids=[t.casefold()]
        if t.startswith("U0"): target_ids.append(t.casefold().replace("0","o"))
        if state=="bound":
            return any(k+"boundreviewonly" in compact for k in target_ids)
        return any(k+"hold" in compact for k in target_ids)
    if cycle=="first":
        assert wait(lambda:current_status("ETHICS","hold"),"unadopted policy visible hold",20)
        button("Adopt source")
        accept_dialog(proc,"Source held","OK")
        assert not bindings()
        for t in expected_targets:
            if t!="ETHICS": select_target(t)
            if t not in ("ETHICS","PRACTICE"):
                click(coords=wait(lambda:locate_grouped_text(dlg,"Synthetic method",cycle+"-method-source-"+t),"exact selected method source "+t,20))
            button("Preview clause")
            marker=procedure_sources[t if t in ("ETHICS","PRACTICE") else "TECHNIQUE"][2]
            wait(lambda:marker.casefold() in visual(dlg,cycle+"-preview-"+t),"exact source wording "+t,20)
            # The placeholder is intentionally absent once the native entry has focus.
            # Anchor to its persistent on-screen form label, then require visible typed text.
            point=wait(lambda:locate_text(dlg,"Selection reason",cycle+"-reason-"+t),"reason field label",20)
            click(coords=(point[0]+240,point[1]))
            send_keys("^a")
            send_keys("Synthetic GUI applicability",with_spaces=True,pause=0.01)
            # Exact input is checked in bindings() after explicit confirmation.
            # OCR may split typed letters, so keep a screenshot for diagnosis only.
            screenshot(dlg,cycle+"-typed-reason-"+t)
            if t=="ETHICS":
                button("Adopt source")
                accept_dialog(proc,"Confirm method source","No")
                assert not bindings()
                record("procedure-declined-no-binding",cycle=cycle,target=t)
            button("Adopt source")
            accept_dialog(proc,"Confirm method source","Yes")
            accept_dialog(proc,"Method source recorded","OK")
            wait(lambda:t in bindings(),"exact persisted method "+t,20)
            wait(lambda:current_status(t,"bound"),"visible bound review-only state "+t,20)
            record("procedure-bound-in-gui",cycle=cycle,target=t,binding=bindings()[t])
    else:
        assert set(bindings())==set(expected_targets)
        for t in expected_targets:
            if t!="ETHICS": select_target(t)
            wait(lambda:current_status(t,"bound"),"persisted bound state "+t,20)
            record("procedure-binding-restored-visible",cycle=cycle,target=t,binding=bindings()[t])
    assert set(bindings())==set(expected_targets)
    record("procedure-source-bound-receipts",cycle=cycle,count=7,policy_types=2,workflow_templates=5)
    dlg.post_message(0x0010)
    wait(lambda:not window(proc.pid,"Engineering methods and ethics"),"close methods dialog",20)
    click(coords=wait(lambda:locate_text(main,"Dashboard",cycle+"-procedure-dashboard"),"Dashboard",25))

def exercise_discovery_gui(proc,main,db,cycle):
    global discovery_receipt
    public_doi="10.1520/e1557-09r24"
    global_path=wait(lambda:next(iter(root.rglob("global.sqlite3")),None),"global database",15)
    def receipts():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            rows=conn.execute("SELECT receipt_id,project_id,query,result_json FROM online_reference_discovery").fetchall()
            assert conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            assert conn.execute("SELECT COUNT(*) FROM kv WHERE key LIKE 'reference:active:%'").fetchone()[0]==0
        with closing(sqlite3.connect(global_path.as_uri()+"?mode=ro",uri=True)) as conn:
            assert conn.execute("SELECT COUNT(*) FROM standards").fetchone()[0]==0
        return rows
    click(coords=wait(lambda:locate_text(main,"Documents",cycle+"-discovery-docs"),"Documents tab",25))
    click(coords=wait(lambda:locate_grouped_text(main,"Discover references",cycle+"-discovery-entry"),"Discover references",25))
    dlg=wait(lambda:window(proc.pid,"Public reference discovery"),"discovery dialog",25)
    dlg.set_focus()
    def visual():
        _,img=screenshot(dlg,cycle+"-discovery-state")
        rows,_=ocr(np.array(img))
        return " ".join(str(r[1]) for r in rows or []).casefold()
    def state(value):
        text="".join(c for c in visual() if c.isalnum())
        return "".join(c for c in value.casefold() if c.isalnum()) in text
    def button(label):
        click(coords=wait(lambda:locate_grouped_text(dlg,label,cycle+"-discovery-"+label.replace(" ","-")),"visible "+label,20))
    if cycle=="first":
        assert not receipts()
        assert wait(lambda:state("OFFLINE DEFAULT"),"offline default visible",15)
        label=wait(lambda:locate_grouped_text(dlg,"Public title",cycle+"-public-query"),"public query entry label",20)
        click(coords=(label[0]+240,label[1]))
        send_keys("^a")
        send_keys(public_doi,with_spaces=True,pause=0.03)
        wait(lambda:public_doi in visual().replace("o","0"),"exact public query visible",20)
        button("Search local only")
        wait(lambda:state("HOLD_OFFLINE"),"offline hold",20)
        assert not receipts()
        button("Discover online")
        accept_dialog(proc,"Send public query","No")
        wait(lambda:state("HOLD_OFFLINE"),"declined query remains offline",20)
        assert not receipts()
        record("public-query-declined-no-receipt",cycle=cycle)
        button("Discover online")
        accept_dialog(proc,"Send public query","Yes")
        rows=wait(receipts,"persisted public discovery receipt",40)
        assert len(rows)==1
        rid,pid,q,raw=rows[0]
        out=json.loads(raw)
        record("public-query-result",cycle=cycle,state=out["state"],response_sha=out.get("response_sha256"),candidates=len(out["candidates"]))
        assert out["state"]=="PROPOSED_METADATA_ONLY",out
        assert q==public_doi and out["request_url"]=="https://api.crossref.org/works/"+public_doi
        assert len(out["response_sha256"])==64 and out["fetched_at"] and not out["can_govern_truth"]
        candidate=out["candidates"][0]
        assert candidate["doi"].casefold()==public_doi and "astm" in candidate["publisher"].casefold()
        assert "uniformat" in candidate["title"].casefold() and candidate["licensing"] and candidate["edition"]
        assert candidate["state"]=="PROPOSED_METADATA_ONLY" and not candidate["can_govern_truth"]
        wait(lambda:state("PROPOSED_METADATA_ONLY") and "uniformat" in visual(),"visible publisher candidate",25)
        discovery_receipt=rows[0]
        record("published-metadata-receipt",cycle=cycle,receipt=rid,doi=candidate["doi"],publisher=candidate["publisher"],edition=candidate["edition"],no_adoption=True)
    else:
        assert receipts()==[discovery_receipt]
        button("Last discovery")
        wait(lambda:state("PROPOSED_METADATA_ONLY") and "uniformat" in visual(),"visible restored publisher candidate",25)
        record("public-discovery-restored",cycle=cycle,receipt=discovery_receipt[0],no_repeat_request=True,no_adoption=True)
    dlg.post_message(0x0010)
    wait(lambda:not window(proc.pid,"Public reference discovery"),"close discovery dialog",20)
    click(coords=wait(lambda:locate_text(main,"Dashboard",cycle+"-discovery-dashboard"),"Dashboard",25))

def private_reuse_gui(proc,main,db,cycle):
    global private_first_receipt
    global_path=wait(lambda:next(iter(root.rglob("global.sqlite3")),None),"global database",15)
    def receipts():
        with closing(sqlite3.connect(global_path.as_uri()+"?mode=ro",uri=True)) as conn:
            assert conn.execute("SELECT COUNT(*) FROM standards").fetchone()[0]==0
            assert conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
            return conn.execute("SELECT record_id,revision,action,payload_json,sources_json,reason FROM private_reuse_events ORDER BY revision,created_at").fetchall()
    def local_project_id():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            return conn.execute("SELECT DISTINCT project_id FROM file_registry").fetchone()[0]
    def db_quote():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            rows=conn.execute("""SELECT b.text, fv.sha256, fv.archive_relpath FROM doc_blocks b JOIN file_versions fv ON fv.file_version_id=b.file_version_id
                               WHERE b.text LIKE '%Ceramic tiles%' AND b.source_type='text'""").fetchall()
            return rows[0] if len(rows)==1 else None
    native=wait(db_quote,"exact current native quote fixture",45)
    assert hashlib.sha256((db.parent/native[2]).read_bytes()).hexdigest()==native[1]
    click(coords=wait(lambda:locate_text(main,"Documents",cycle+"-private-docs"),"Documents tab",25))
    click(coords=wait(lambda:locate_grouped_text(main,"Private reuse",cycle+"-private-entry"),"Private reuse",25))
    dlg=wait(lambda:window(proc.pid,"Private reuse library"),"private reuse dialog",25);dlg.set_focus()
    # Keep a real resizable dialog within the runner desktop, rather than OCR a clipped window.
    screen=ImageGrab.grab();width,height=screen.size
    dlg.move_window(x=max(0,(width-910)//2),y=max(0,(height-720)//2),width=min(910,width-12),height=min(680,height-55),repaint=True)
    time.sleep(0.5)
    def visual():
        _,img=screenshot(dlg,cycle+"-private-view")
        out,_=ocr(np.array(img))
        return " ".join(str(r[1]) for r in out or []).casefold()
    def compare_visual():
        _,img=screenshot(dlg,cycle+"-private-comparison")
        w,h=img.size
        result=img.crop((int(w*.025),int(h*.84),int(w*.975),int(h*.98)))
        result=result.resize((result.width*2,result.height*2))
        out,_=ocr(np.array(result))
        recognized=" ".join(str(r[1]) for r in out or []).casefold()
        # Native read-only Tk text also supports selection and copying; use
        # actual UI text as fallback when OCR skips the result lines.
        if "difference" in recognized or "no historical comparable" in recognized:return recognized
        from pywinauto.mouse import press,move,release
        from pywinauto.clipboard import GetData
        box=dlg.rectangle()
        try:
            press(coords=(box.left+35,box.top+int(h*.86)))
            move(coords=(box.right-35,box.top+int(h*.965)))
            release(coords=(box.right-35,box.top+int(h*.965)))
            send_keys("^c");time.sleep(.2)
            copied=GetData()
            if isinstance(copied,str) and "historical price comparison" in copied.casefold():
                return copied.casefold()
        except Exception:
            pass
        return recognized
    def buttons(label):
        def visible_button():
            stage=cycle+"-private-"+label.replace(" ","-")
            found=locate_grouped_text(dlg,label,stage)
            if found:return found
            # RapidOCR joins the two visible words on this narrow CTk button.
            # Exact joined-label only; never select a substring of a record.
            if label=="Revoke reuse":return locate_text(dlg,"Revokereuse",stage+"-compact")
            return None
        click(coords=wait(visible_button,"visible "+label,20))
    def fill(label,value,right=False):
        point=wait(lambda:locate_grouped_text(dlg,label,cycle+"-field-"+label),"visible field "+label,20)
        box=dlg.rectangle()
        # The actual form has two equally spaced label/entry pairs, not fixed
        # offsets from variable-length label text.
        click(coords=(box.left+int(box.width()*(0.84 if right else 0.34)),point[1]))
        send_keys("^a");send_keys(value,with_spaces=True,pause=0.02)
    def menu_option(option):
        # Tk's native combo menu can extend outside the dialog's rectangle.
        img=ImageGrab.grab();img.save(evidence/f"{cycle}-private-menu.png")
        out,_=ocr(np.array(img))
        box=dlg.rectangle()
        for quad,label,score in out or []:
            label=str(label)
            offset=label.casefold().find(option.casefold())
            if offset<0 or score<0.60:continue
            x=int(quad[0][0]+(quad[1][0]-quad[0][0])*(offset+len(option)/2)/len(label))
            y=int(sum(p[1] for p in quad)/4)
            if box.left<=x<=box.right and box.top<=y<=box.bottom+60:
                return x,y
        return None
    def dropdown(label,option):
        point=wait(lambda:locate_grouped_text(dlg,label,cycle+"-dropdown-"+label),"dropdown "+label,20)
        box=dlg.rectangle()
        for edge in (42,32,52):
            click(coords=(box.right-edge,point[1]));time.sleep(0.5)
            item=menu_option(option)
            if item:
                click(coords=item);time.sleep(0.4);return
            send_keys("{ESC}");time.sleep(0.2)
        raise RuntimeError("Native dropdown choice not visible: "+option)
    def select_source():
        point=wait(lambda:locate_grouped_text(dlg,"Find native quote",cycle+"-quote-query"),"quote evidence query",20)
        box=dlg.rectangle()
        click(coords=(box.left+int(box.width()*0.39),point[1]));send_keys("^a")
        send_keys("Ceramic tiles",with_spaces=True,pause=0.02)
        buttons("Find quote source")
        filename="fixture.txt" if cycle!="second_project" else "new-quotation.txt"
        dropdown("Select source evidence",filename)
        # Match the selected GUI locator to the exact, independently read
        # native block. The full visible text is saved for visual verification:
        # the prior runs showed the complete Beta line but OCR missed that row.
        expected=quote_first if cycle!="second_project" else quote_second
        assert native[0].strip()==expected.strip()
        def visible_selection():
            seen="".join(visual().split())
            return filename.casefold() in seen and native[1][:10] in seen
        wait(visible_selection,"visible exact native source identity",18)
        _,img=screenshot(dlg,cycle+"-exact-native-quote-preview")
        record("private-quote-exact-source-selected",cycle=cycle,filename=filename,source_sha=native[1],native_text=native[0])
    def fill_quote(vendor,date_text,price):
        for j,(label,val) in enumerate((("Item","Ceramic tiles"),("Specification","Grade A"),("Scope","Supply only"),("Vendor",vendor),
                          ("Location","Riyadh"),("Quote date",date_text),("Unit","m2"),("Currency","SAR"),("Unit price",price))):
            fill(label,val,right=bool(j%2))
        point=wait(lambda:locate_grouped_text(dlg,"Reason for publication or correction",cycle+"-reuse-reason"),"reuse reason",20)
        click(coords=point);send_keys("^a")
        send_keys("Synthetic private reuse",with_spaces=True,pause=0.02)
    def validate_record(row,price,source):
        p=json.loads(row[3]);e=json.loads(row[4])[0]
        assert p["unit_price"]==price and p["currency"]=="SAR" and p["unit"]=="m2"
        assert p["item"]=="Ceramic tiles" and p["scope"]=="Supply only" and p["specification"]=="Grade A" and p["location"]=="Riyadh"
        assert e["source_sha256"]==source[1] and e["source_project"]==local_project_id()
        private=global_path.parent/"private-reuse"/e["private_archive_relpath"]
        assert hashlib.sha256(private.read_bytes()).hexdigest()==source[1]
        assert e["excerpt_sha256"]==hashlib.sha256(e["excerpt"].encode()).hexdigest()
        assert row[5]=="Synthetic private reuse"
    if cycle=="first":
        assert not receipts()
        select_source();fill_quote("Alpha","2024-01-01","50")
        buttons("Publish private quote");accept_dialog(proc,"Private reuse permission","No")
        assert not receipts()
        record("private-reuse-declined-no-event",cycle=cycle)
        buttons("Publish private quote");accept_dialog(proc,"Private reuse permission","Yes")
        rows=wait(lambda:(r if len(r:=receipts())==1 else None),"private quote committed",30);assert len(rows)==1 and rows[0][1:3]==(1,"PUBLISHED")
        validate_record(rows[0],"50",native);private_first_receipt=rows[0]
        record("private-quote-published",cycle=cycle,record_id=rows[0][0],source_sha=native[1],price="50")
    elif cycle in ("reopen","restored"):
        assert receipts()==[private_first_receipt]
        buttons("Records")
        dropdown("Select private record","Ceramic tiles")
        wait(lambda:"published" in visual() and "ceramic tiles" in visual(),"historical private record visible",20)
        record("private-quote-persisted",cycle=cycle,record_id=private_first_receipt[0],no_republish=True)
    else:
        assert cycle=="second_project" and receipts()==[private_first_receipt]
        select_source();fill_quote("Beta","2025-01-01","100")
        buttons("Compare historical")
        def comparison_visible():
            rendered=compare_visual()
            compact="".join(rendered.split())
            return "alpha" in rendered and ("difference:50" in compact or "difference50" in compact)
        wait(comparison_visible,"actual historical price difference",25)
        assert receipts()==[private_first_receipt]
        record("private-quote-second-project-comparison",cycle=cycle,price="100",old_price="50",difference="50",no_adoption=True)
        buttons("Records");dropdown("Select private record","Ceramic tiles")
        buttons("Revoke reuse")
        dlg_reason=wait(lambda:window(proc.pid,"Revocation reason"),"revocation reason",20)
        dlg_reason.set_focus();send_keys("Synthetic revocation",with_spaces=True,pause=0.02);send_keys("{ENTER}")
        accept_dialog(proc,"Revoke private reuse","Yes")
        rows=wait(lambda:(r if len(r:=receipts())==2 else None),"revocation event committed",25)
        assert rows[0]==private_first_receipt and rows[1][0]==rows[0][0] and rows[1][1:3]==(2,"REVOKED")
        buttons("Quotes")
        buttons("Compare historical")
        wait(lambda:"no historical comparable" in compare_visual(),"revoked quote excluded",25)
        record("private-quote-revoked",cycle=cycle,record_id=rows[1][0],history_retained=True,no_compare=True)
        buttons("Publish private quote");accept_dialog(proc,"Private reuse permission","Yes")
        rows=wait(lambda:(r if len(r:=receipts())==3 else None),"second project quote committed",25)
        new=next(r for r in rows if r[0]!=private_first_receipt[0])
        validate_record(new,"100",native)
        assert json.loads(new[4])[0]["source_project"]!=json.loads(private_first_receipt[4])[0]["source_project"]
        record("private-quote-second-source-retained",cycle=cycle,record_id=new[0],source_sha=native[1],price="100")
    dlg.post_message(0x0010);wait(lambda:not window(proc.pid,"Private reuse library"),"private panel closed",20)
    click(coords=wait(lambda:locate_text(main,"Dashboard",cycle+"-private-dashboard"),"Dashboard",25))

def second_private_project():
    global project
    saved=project
    project=evidence.parent/"Second_Synthetic_Project";project.mkdir()
    (project/"new-quotation.txt").write_text(quote_second,encoding="utf-8")
    proc=subprocess.Popen([str(exe)],cwd=root)
    try:
        main=wait(lambda:window(proc.pid,"SerapeumAI | Engineering Workspace"),"second main window")
        handle_pdf_tools_warning(proc,"second-project")
        second=open_project(proc,main,"second_project")
        private_reuse_gui(proc,main,second,"second_project")
        main.post_message(0x0010);assert proc.wait(timeout=30)==0
        assert (project/"new-quotation.txt").read_text(encoding="utf-8")==quote_second
        record("private-cross-project-original-unchanged",cycle="second_project")
    except Exception:
        dlg=window(proc.pid,"Private reuse library")
        if dlg:
            _,img=screenshot(dlg,"second-project-private-failure")
            out,_=ocr(np.array(img));record("second-project-private-ocr",labels=[str(r[1]) for r in out or []])
        raise
    finally:
        if proc.poll() is None:
            proc.terminate();proc.wait(timeout=15)
        project=saved

def open_engineering_history(proc,main,tag):
    click(coords=wait(lambda:locate_grouped_text(main,"Saved calculation reviews",tag+"-saved-reviews"),"saved engineering review records",25))
    dlg=wait(lambda:window(proc.pid,"Saved engineering review records"),"actual saved review window",25)
    width,height=ImageGrab.grab().size
    dlg.move_window(x=12,y=12,width=min(880,width-28),height=min(650,height-55),repaint=True)
    dlg.set_focus()
    return dlg

def close_engineering_history(proc,dlg):
    dlg.post_message(0x0010)
    wait(lambda:not window(proc.pid,"Saved engineering review records"),"review history closed",15)

def check_programme_dossiers(db,work,statuses,*,project_output=False):
    import csv
    roots=(db.parent.parent/"Working",db.parent.parent/"Deliverables") if project_output else (db.parent/"engineering_work_products",)
    receipts={}
    for folder in (f for root in roots for f in root.glob(work["run_id"]+"-*")):
        j,c=folder/"dossier.json",folder/"dossier.csv"
        payload=json.loads(j.read_text(encoding="utf-8"))
        status=payload["status"]
        if project_output:
            assert folder.parent.name==("Working" if status=="PROPOSED_REVIEW_ONLY" else "Deliverables")
        assert status not in receipts
        assert payload["format"]=="serapeum-engineering-dossier-v1"
        assert payload["run_id"]==work["run_id"] and payload["project_id"]==work["project_id"]
        assert payload["journey"]=="U05" and payload["can_govern_truth"] is False
        assert payload["sources"]==work["inputs"] and payload["result"]==work["result"]
        verify_programme_review(dict(work,result=payload["result"],inputs=payload["sources"]))
        if status=="PROPOSED_REVIEW_ONLY":assert payload["review"] is None
        else:
            assert payload["review"]["decision"]=="APPROVE"
            assert payload["review"]["reason"]=="Synthetic evidence only"
        with c.open(encoding="utf-8-sig",newline="") as f: rows=list(csv.reader(f))
        assert rows[0]==["Section","Field","Value"] and ["Authority","Status",status] in rows
        assert ["Authority","Can certify","false"] in rows
        assert [json.loads(row[2]) for row in rows if row[0]=="sources"]==payload["sources"]
        assert json.loads(next(row[2] for row in rows if row[:2]==["result","issues"]))==payload["result"]["issues"]
        pair=[hashlib.sha256(x.read_bytes()).hexdigest() for x in (j,c)]
        assert folder.name==work["run_id"]+"-"+pair[0][:16]
        receipts[status]=pair
    assert set(receipts)==set(statuses),receipts
    return receipts

def click_dossier(proc,dlg,tag,label="Export dossier"):
    dlg.set_focus()
    def visible_button():
        point=locate_grouped_text(dlg,label,tag)
        if not point:
            from pywinauto.mouse import scroll
            rect=dlg.rectangle()
            scroll(coords=((rect.left+rect.right)//2,(rect.top+rect.bottom)//2),wheel_dist=-3)
        return point
    click(coords=wait(visible_button,label,30))
    accept_dialog(proc,"Dossier exported","OK")

def run_programme_revision_gui(proc,main,db,original):
    query="Compare latest and prior revisions of Programme.xer."
    send=wait(lambda:locate_text(main,"Send","rev-send"),"Send control",25)
    attach=wait(lambda:locate_text(main,"Attach","rev-attach"),"Attach control",25)
    point=locate_grouped_text(main,"Ask about the project","rev-input") or ((attach[0]+send[0])//2,attach[1])
    click(coords=point);send_keys(query,with_spaces=True,pause=0.015);click(coords=send)
    def rows():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            return conn.execute("SELECT run_id,state,payload_json FROM engineering_work_runs ORDER BY rowid").fetchall()
    row=wait(lambda:next((r for r in rows() if r[0]!=original["run_id"] and r[1]=="PROPOSED"),None),"revision parent proposal",40)
    parent_id,_,parent_raw=row
    def visible_revision():
        return locate_grouped_text(main,"Request revision","request-programme-revision")
    click(coords=wait(visible_revision,"Request revision",25))
    dlg=wait(lambda:window(proc.pid,"Engineer review"),"engineer revision dialog",25);dlg.set_focus()
    reason="Check the source calendar"
    send_keys(reason,with_spaces=True,pause=0.02);send_keys("{ENTER}")
    def decision():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            return conn.execute("SELECT decision,note FROM engineering_work_reviews WHERE run_id=?",(parent_id,)).fetchone()
    assert wait(decision,"persisted revision request",25)==("REVISE",reason)
    assert len(rows())==2, "Requesting revision must not launch or replay work"
    dlg=open_engineering_history(proc,main,"programme-revision")
    def revise_button():
        short="Run revised programme comparison"
        point=locate_grouped_text(dlg,short,"run-revised-programme")
        if not point:
            from pywinauto.mouse import scroll
            rect=dlg.rectangle()
            scroll(coords=((rect.left+rect.right)//2,(rect.top+rect.bottom)//2),wheel_dist=-3)
        return point
    click(coords=wait(revise_button,"Run revised programme comparison",30))
    wait(lambda:not window(proc.pid,"Saved engineering review records"),"revision history closed",20)
    child=wait(lambda:next((r for r in rows() if r[0] not in (parent_id,original["run_id"]) and r[1]=="PROPOSED"),None),"terminal linked revision",45)
    payload=json.loads(child[2])
    assert payload["request_envelope"]["revision_of"]["run_id"]==parent_id
    assert payload["request_envelope"]["revision_of"]["reason"]==reason
    assert payload["result"]==json.loads(parent_raw)["result"]
    assert next(r[2] for r in rows() if r[0]==parent_id)==parent_raw
    assert decision()==("REVISE",reason) and len(rows())==3
    revision_receipts.update(parent_id=parent_id,parent_raw=parent_raw,child_id=child[0],child_raw=child[2],reason=reason)
    record("actual-linked-programme-revision",parent=parent_id,child=child[0],reason=reason,no_auto_replay=True,source_unchanged=True)

def document_workflow_review(proc,main,db,journey):
    query=(("Find applicable requirement in the project and selected code: "+("door openings" if public_reference_gui else "ZONEMARKER")) if journey=="U01" else
           "Compare latest and prior revisions of automatic.txt.")
    if journey=="U04":query=f'Compare BOQ item "{boq_item}" in "Issued-BOQ.xlsx" sheet "BOQ" against "BOQ-Plan.dxf" handle {boq_handle} and specification "BOQ-Spec.txt".'
    if journey=="U05":query="Compare latest and prior revisions of Programme.xer."
    main.set_focus()
    def chat_tab():
        return locate_text(main,"Chat",journey+"-chat") or locate_grouped_text(main,"Expert Chat",journey+"-expert-chat")
    click(coords=wait(chat_tab,"actual Chat navigation",25))
    # Detect the real input row using both visible adjacent controls.
    # CTk's placeholder may be empty after focus; don't rely on OCR of it.
    attach=wait(lambda:locate_text(main,"Attach",journey+"-attach"),"Attach control",25)
    send=wait(lambda:locate_text(main,"Send",journey+"-send"),"Send control",25)
    assert send[0]-attach[0]>150 and abs(send[1]-attach[1])<20,(attach,send)
    # Windows GetWindowRect includes invisible resize margins and may exceed
    # the captured desktop even when all actual controls fit. Check the
    # physical click targets, not the outer non-client rectangle.
    bounds=main.rectangle();screen=ImageGrab.grab()
    screen.save(evidence / f"{journey}-desktop-visible.png")
    point=locate_grouped_text(main,"Ask about the project",journey+"-ask") or ((attach[0]+send[0])//2,attach[1])
    record("document-chat-visible-targets",journey=journey,window=[bounds.left,bounds.top,bounds.right,bounds.bottom],desktop=list(screen.size),attach=attach,send=send,input=point)
    for name,(x,y) in (("attach",attach),("send",send),("input",point)):
        assert 0<=x<screen.width and 0<=y<screen.height,(name,x,y,screen.size)
    if journey=="U01" and os.environ.get("SERAPEUM_VERIFY_SHARED_SWITCH")=="1":
        wait(lambda:locate_grouped_text(main,"Project chat ready",journey+"-post-switch-ready"),
             "returned project chat intake ready",30)
        prepare_exact_chat_input(main,query,journey+"-returned",attach,send)
        record("returned-project-chat-prompt-visible",journey=journey, exact_entry_readback=True)
        screenshot(main,journey+"-post-switch-exact-input")
        click(coords=send)
    else:
        click(coords=point);send_keys(query,with_spaces=True,pause=0.015)
        click(coords=send)
    def result():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            row=conn.execute("SELECT state,payload_json FROM engineering_work_runs WHERE query=? ORDER BY created_at DESC LIMIT 1",(query,)).fetchone()
            return row if row and row[0] in ("HOLD","PROPOSED") else None
    row=wait(result,"actual mounted terminal engineering result",60)
    work=json.loads(row[1])
    assert row[0]=="PROPOSED",work
    assert work["request_envelope"]["journey"]==journey and work["can_govern_truth"] is False
    if journey=="U01":
        assert work["inputs"][0]["source_sha256"]==hashlib.sha256(initial_bytes).hexdigest()
        edition="2010" if public_reference_gui else "2026"
        assert work["references"][0]["edition"]==edition and work["references"][0]["source_sha256"]==hashlib.sha256(ref_sources[edition].read_bytes()).hexdigest()
        unit,val,refval=("mm","800","815") if public_reference_gui else ("mpa","25","35")
        assert work["result"]["issues"]==[{"unit":unit,"project_value":val,"reference_value":refval,"classification":"POTENTIAL_NUMERIC_CONFLICT_REVIEW_ONLY"}]
        if public_reference_gui:
            assert public_reference_sentence in work["references"][0]["method_quote"]
            assert work["result"]["decision"]=="UNRESOLVED"
    elif journey=="U02":
        assert work["result"]["comparison_scope"]=="NATIVE_TEXT_ONLY"
        assert work["result"]["issues"][0]["prior"]==[{"location":"Line 1","text":"AUTOMATICFIRST"}]
        assert work["result"]["issues"][0]["current"]==[{"location":"Line 1","text":"AUTOMATICSECOND"}]
        assert [item["source_sha256"] for item in work["inputs"]]==[hashlib.sha256(x.encode()).hexdigest() for x in ("AUTOMATICFIRST","AUTOMATICSECOND")]
    elif journey=="U04":
        check_boq_product(db,work)
        assert len(work["request_envelope"]["attempts"])==5
    elif journey=="U05":
        verify_programme_review(work)
    else:raise AssertionError("Unexpected engineering journey")
    screenshot(main,journey+"-actual-result")
    if dossier_gui and journey=="U05":
        dlg=open_engineering_history(proc,main,"dossier-proposal")
        click_dossier(proc,dlg,"dossier-proposal-button")
        dossier_receipts.update(check_programme_dossiers(db,work,["PROPOSED_REVIEW_ONLY"]))
        if project_output_gui:
            click_dossier(proc,dlg,"save-project-draft","Save draft to Working")
            assert check_programme_dossiers(db,work,["PROPOSED_REVIEW_ONLY"],project_output=True)==dossier_receipts
        close_engineering_history(proc,dlg)
    def approval():
        return locate_grouped_text(main,"Approve stage review",journey+"-approve") or locate_text(main,"Approvestage review",journey+"-approve-compact")
    click(coords=wait(approval,"engineer review control",30))
    dlg=wait(lambda:window(proc.pid,"Engineer review"),"review reason dialog",25);dlg.set_focus()
    send_keys("Synthetic evidence only",with_spaces=True,pause=0.015);send_keys("{ENTER}")
    def reviewed():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            row=conn.execute("SELECT decision,note FROM engineering_work_reviews WHERE run_id=?",(work["run_id"],)).fetchone()
            return row if row else None
    assert wait(reviewed,"actual persisted review",30)==("APPROVE","Synthetic evidence only")
    if dossier_gui and journey=="U05":
        dlg=open_engineering_history(proc,main,"dossier-reviewed")
        click_dossier(proc,dlg,"dossier-reviewed-button")
        receipts=check_programme_dossiers(db,work,["PROPOSED_REVIEW_ONLY","STAGE_REVIEW_RECORDED_NOT_CERTIFIED"])
        assert receipts["PROPOSED_REVIEW_ONLY"]==dossier_receipts["PROPOSED_REVIEW_ONLY"]
        dossier_receipts.update(receipts)
        if project_output_gui:
            click_dossier(proc,dlg,"save-project-reviewed","Save to Deliverables")
            assert check_programme_dossiers(db,work,dossier_receipts,project_output=True)==dossier_receipts
        record("actual-engineering-dossier-exported",versions=receipts,governing=False,project_output_folders=project_output_gui)
        close_engineering_history(proc,dlg)
    if revision_gui and journey=="U05":
        run_programme_revision_gui(proc,main,db,work)
    document_receipts[journey]=(row[1],work["run_id"])
    record("actual-document-review",journey=journey,run_id=work["run_id"],issues=work["result"].get("issues",[]),review="APPROVE",governing=False)
    click(coords=wait(lambda:locate_text(main,"Dashboard",journey+"-dashboard"),"Dashboard",25))

def prove_quantity_hold_in_chat(proc,main,db):
    query="Tender calculate room volume for plant room."
    click(coords=wait(lambda:locate_text(main,"Chat","quantity-hold-chat") or locate_grouped_text(main,"Expert Chat","quantity-hold-expert-chat"),"Chat navigation",25))
    attach=wait(lambda:locate_text(main,"Attach","quantity-hold-attach"),"Attach control",25)
    send=wait(lambda:locate_text(main,"Send","quantity-hold-send"),"Send control",25)
    point=locate_grouped_text(main,"Ask about the project","quantity-hold-input") or ((attach[0]+send[0])//2,attach[1])
    click(coords=point);send_keys(query,with_spaces=True,pause=0.015);click(coords=send)
    def held():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            row=conn.execute("SELECT run_id,state,payload_json FROM engineering_work_runs WHERE query=? ORDER BY rowid DESC LIMIT 1",(query,)).fetchone()
            return row if row and row[1] in ("PROPOSED","HOLD") else None
    row=wait(held,"actual U03 terminal response",50)
    run=json.loads(row[2]);envelope=run["request_envelope"]
    assert row[1]=="HOLD" and envelope["journey"]=="U03" and run["formula_id"]=="room_volume",run
    assert run["reason"] in ("Local model unavailable for method/input selection.","Local model could not provide a validated input proposal."),run
    assert not run["can_govern_truth"] and run["result"] is None and run["references"] and not envelope["attempts"],run
    assert run["engineering_context"]["stage"]=="TENDER"
    assert any(r["edition"]=="2026" for r in run["references"]),run
    wait(lambda:locate_grouped_text(main,"Local model","visible-quantity-hold"),"visible model blocker",25)
    quantity_hold_receipt.update(run_id=row[0],payload=row[2])
    record("actual-quantity-no-model-hold",run_id=row[0],stage="TENDER",edition="2026",tool_calls=0)
    click(coords=wait(lambda:locate_text(main,"Dashboard","quantity-hold-dashboard"),"Dashboard",25))

def check_boq_product(db,work):
    from openpyxl import load_workbook
    result=work["result"]
    assert (result["measured_m2"],result["issued_m2"],result["difference_m2"])==boq_expected,work
    assert result["classification"]=="POTENTIAL_QUANTITY_DIFFERENCE" and not result["can_govern_truth"]
    assert [i["source_sha256"] for i in work["inputs"]]==[boq_digests[name] for name in ("Issued-BOQ.xlsx","BOQ-Spec.txt","BOQ-Plan.dxf")]
    assert all(hashlib.sha256((project/name).read_bytes()).hexdigest()==digest for name,digest in boq_digests.items())
    product=db.parent/result["workbook"]["relative_path"]
    assert hashlib.sha256(product.read_bytes()).hexdigest()==result["workbook"]["sha256"]
    wb=load_workbook(product,read_only=True,data_only=False)
    try:
        assert list(wb["BOQ review"].values)[1][2:5]==boq_expected
        refs=list(wb["Source evidence"].values)
        assert [r[3] for r in refs[1:]]==list(boq_digests.values())
        assert all(r[4] for r in refs[1:])
    finally:wb.close()
    record("actual-boq-workbook-verified",measured_m2=boq_expected[0],issued_m2=boq_expected[1],difference_m2=boq_expected[2],public_dxf=bool(public_dxf_gui),source_hashes=boq_digests,workbook_hash=result["workbook"]["sha256"])

def verify_programme_review(work):
    result=work["result"]
    assert [i["source_sha256"] for i in work["inputs"]]==programme_hashes
    assert hashlib.sha256(programme.read_bytes()).hexdigest()==programme_hashes[1]
    assert not result["critical_path_computed"] and not work["can_govern_truth"]
    if public_xer_gui:
        basis=next(i for i in result["issues"] if i["kind"]=="RELATION_LAG_CALENDAR_BASIS_CHANGED")
        assert basis["location"]=="SCHEDOPTIONS sched_calendar_on_relationship_lag"
        assert (basis["before"],basis["after"])==("rcal_Predecessor","rcal_Successor")
        assert not any(i["kind"]=="ACTIVITY_CHANGED" for i in result["issues"])
        assert any(i["kind"]=="FLOAT_UNKNOWN" and i["location"]=="TASK 1338401" for i in result["issues"])
        record("public-xer-programme-review-verified",versions=programme_hashes,basis_before=basis["before"],
               basis_after=basis["after"],float_unknown=True,critical_path=False)
        return
    activity=next(i for i in result["issues"] if i["kind"]=="ACTIVITY_CHANGED")
    assert activity["location"]=="TASK A2" and activity["after"]["target_end_date"]=="2026-01-20"
    assert any(i["kind"]=="FLOAT_UNKNOWN" and i["location"]=="TASK A2" for i in result["issues"])
    record("actual-programme-review-verified",versions=programme_hashes,issued_finish="2026-01-20",float_unknown=True,critical_path=False)

def document_workflow_recovered(proc,main,db,cycle):
    expected={"U05"} if schedule_workflow_gui else {"U04"} if boq_workflow_gui else {"U01","U02"}
    assert set(document_receipts)==expected
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        for journey,(payload,run_id) in document_receipts.items():
            row=conn.execute("SELECT w.payload_json,r.decision,r.note FROM engineering_work_runs w JOIN engineering_work_reviews r ON r.run_id=w.run_id WHERE w.run_id=?",(run_id,)).fetchone()
            assert row==(payload,"APPROVE","Synthetic evidence only")
            if journey=="U04":check_boq_product(db,json.loads(payload))
            if journey=="U01" and public_reference_gui:
                recovered=json.loads(payload)
                assert recovered["result"]["decision"]=="UNRESOLVED" and not recovered["can_govern_truth"]
                assert recovered["references"][0]["edition"]=="2010"
                assert public_reference_sentence in recovered["references"][0]["method_quote"]
                record("public-ada-review-receipt-recovered",cycle=cycle,edition="2010",no_replay=True)
            if journey=="U05":
                verify_programme_review(json.loads(payload))
                if dossier_gui:
                    assert check_programme_dossiers(db,json.loads(payload),dossier_receipts)==dossier_receipts
                    if project_output_gui:
                        assert check_programme_dossiers(db,json.loads(payload),dossier_receipts,project_output=True)==dossier_receipts
                    record("actual-engineering-dossiers-recovered",cycle=cycle,versions=dossier_receipts,no_replay=True)
        if revision_gui:
            for name in ("parent","child"):
                actual=conn.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(revision_receipts[name+"_id"],)).fetchone()
                assert actual==(revision_receipts[name+"_raw"],)
            assert conn.execute("SELECT decision,note FROM engineering_work_reviews WHERE run_id=?",(revision_receipts["parent_id"],)).fetchone()==("REVISE",revision_receipts["reason"])
            record("actual-linked-programme-revision-recovered",cycle=cycle,parent=revision_receipts["parent_id"],child=revision_receipts["child_id"],no_replay=True)
        if quantity_hold_gui:
            actual=conn.execute("SELECT state,payload_json FROM engineering_work_runs WHERE run_id=?",(quantity_hold_receipt["run_id"],)).fetchone()
            assert actual==("HOLD",quantity_hold_receipt["payload"])
            assert conn.execute("SELECT COUNT(*) FROM engineering_work_reviews WHERE run_id=?",(quantity_hold_receipt["run_id"],)).fetchone()[0]==0
            record("actual-quantity-hold-recovered",cycle=cycle,unreviewed=True,no_replay=True)
        assert conn.execute("SELECT COUNT(*) FROM engineering_work_runs").fetchone()[0]==len(expected)+(2 if revision_gui else 0)+(1 if quantity_hold_gui else 0)
    click(coords=wait(lambda:locate_text(main,"Chat",cycle+"-chat") or locate_grouped_text(main,"Expert Chat",cycle+"-expert-chat"),"Chat navigation",25))
    dlg=open_engineering_history(proc,main,cycle)
    def history_text(surface=dlg):
        _,img=screenshot(surface,cycle+("-parent-review-history" if surface is main else "-review-history"))
        labels,_=ocr(np.array(img))
        return " ".join(str(row[1]) for row in labels or []).casefold()
    def history_visible():
        normalized="".join(c for c in history_text() if c.isalnum())
        marker=("boqreview",) if boq_workflow_gui else ("programmereview",) if schedule_workflow_gui else ("revisioncomparison","requirementreview")
        visibility="revisesengineerreview" if revision_gui else "approve"
        exact_heading=any(word in normalized for word in marker)
        if (public_dxf_gui or (schedule_workflow_gui and not public_xer_gui and not revision_gui)):
            # Require workflow-specific evidence, not OCR recognition of the
            # repeated title (e.g. B0Q) or of a heading clipped by DPI.
            # The exact persisted approval, note, receipt, source hashes and
            # workbook (for U04) were already asserted immediately above.
            full=ImageGrab.grab()
            full.save(evidence / (cycle+"-full-desktop-review.png"))
            desktop_labels,_=ocr(np.array(full))
            desktop_words="".join(ch for row in desktop_labels or [] for ch in str(row[1]).casefold() if ch.isalnum())
            views=(normalized,desktop_words.split("taskbar")[0])
            if public_dxf_gui:
                markers=("asitepave","potentialquantitydifference")
            else:
                markers=("activitychanged","20260120")
            if any(all(marker in view for marker in markers) for view in views):
                record("specific-saved-review-evidence-visible",cycle=cycle,markers=markers)
                return True
        if schedule_workflow_gui and not revision_gui:
            # The persisted APPROVE decision and exact note have already
            # been checked directly. Require visible programme evidence
            # and either its decision or the exact saved note in the GUI.
            if exact_heading and ("approve" in normalized or "syntheticevidenceonly" in normalized):
                return True
            # At some runner display scales the dialog HWND rectangle is
            # reported differently from its rendered pixels. Capture the
            # actual screen occupied by the focused, modal parent as well.
            parent="".join(c for c in history_text(main) if c.isalnum())
            if (("programmereview" in parent or "programreview" in parent) and
                "currentprogramme" in parent and ("approve" in parent or "syntheticevidenceonly" in parent)):
                record("schedule-review-visible-on-desktop",cycle=cycle)
                return True
            return False
        return visibility in normalized and exact_heading
    wait(history_visible,"visible saved document review",45)
    if public_xer_gui:
        def basis_visible():
            visible="".join(ch for ch in history_text() if ch.isalnum())
            return "predecessor" in visible and "successor" in visible
        wait(basis_visible,"public XER source lag calendar basis visible in review history",30)
        record("public-xer-saved-basis-visible",cycle=cycle)
    record("actual-document-review-restored",cycle=cycle,receipts=len(expected),no_replay=True)
    dlg.post_message(0x0010);wait(lambda:not window(proc.pid,"Saved engineering review records"),"review history closed",15)
    click(coords=wait(lambda:locate_text(main,"Dashboard",cycle+"-document-dashboard"),"Dashboard",25))

def exercise_initial_intake_gate(proc, main):
    fixture = evidence.parent / "Readiness_Project"
    fixture.mkdir(exist_ok=False)
    db = open_project(proc, main, "readiness-empty", folder=fixture)
    def visible(label, tag):
        return locate_grouped_text(main, label, tag) or locate_text(main, label, tag)
    click(coords=wait(lambda: locate_text(main, "Chat", "readiness-chat") or
                      locate_grouped_text(main, "Expert Chat", "readiness-expert-chat"), "chat tab", 25))
    wait(lambda: visible("Project chat waiting", "readiness-empty-held"), "empty project chat held", 30)

    def assert_no_request(prompt):
        attach = wait(lambda: locate_text(main, "Attach", "readiness-attach"), "Attach control", 20)
        send = wait(lambda: locate_text(main, "Send", "readiness-send"), "Send control", 20)
        click(coords=((attach[0]+send[0])//2, attach[1]))
        send_keys(prompt, with_spaces=True, pause=0.01)
        send_keys("{ENTER}")
        wait(lambda: visible("No usable project source", "readiness-explained"), "held keyboard submission", 20)
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as conn:
            assert not conn.execute("SELECT 1 FROM engineering_work_runs WHERE query=?", (prompt,)).fetchone()
        send_keys("^a{BACKSPACE}")

    wait(lambda: visible("No project files", "readiness-enumerated-empty"), "empty inventory checked", 45)
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM file_versions").fetchone()[0]==0
        assert not conn.execute("SELECT 1 FROM job_queue WHERE type_name='INGEST_FILE'").fetchone()
    assert_no_request("Tender calculate room volume for empty project.")
    (fixture/"unsupported.zzz").write_bytes(b"unsupported synthetic source")
    damaged = fixture/"damaged.pdf"
    damaged.write_bytes(b"not a PDF; synthetic broken input")

    def damaged_failed():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as conn:
            return conn.execute(
                "SELECT 1 FROM file_versions v JOIN extraction_runs r USING(file_version_id) "
                "WHERE v.source_path=? AND r.status='FAILED'", (str(damaged),)
            ).fetchone()
    wait(damaged_failed, "broken source has explicit extraction failure", 45)
    click(coords=wait(lambda: visible("2/2 files checked", "readiness-file-list"), "both exceptions dispositioned", 45))
    pane = wait(lambda: window(proc.pid,"Project file intake"), "file status window", 20)
    def pane_has_exceptions():
        _, img = screenshot(pane, "readiness-two-exceptions")
        rows, _ = ocr(np.array(img))
        captured = " ".join(str(row[1]) for row in rows or []).casefold()
        return all(word in captured for word in ("unsupported", "unsupported.zzz", "failed", "damaged.pdf"))
    wait(pane_has_exceptions, "both names and exception states visible", 25)
    pane.post_message(0x0010)
    wait(lambda: not window(proc.pid,"Project file intake"), "file status closed", 15)
    assert_no_request("Tender calculate room volume for damaged project.")

    usable=fixture/"known-source.txt"
    payload=b"Verified readiness fixture reference. No engineering approval."
    usable.write_bytes(payload)
    wait(lambda: visible("Project chat ready", "readiness-source-available"), "chat opens after usable exact source", 60)
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as conn:
        row=conn.execute(
            "SELECT v.sha256 FROM file_versions v JOIN extraction_runs r USING(file_version_id) "
            "WHERE v.source_path=? AND r.status='SUCCESS'", (str(usable),)
        ).fetchone()
        assert row and row[0] == hashlib.sha256(payload).hexdigest(), row
        assert not conn.execute("SELECT 1 FROM file_versions WHERE source_path=?", (str(fixture/"unsupported.zzz"),)).fetchone()
    record("project-intake-initial-chat-gate", empty_held=True, unusable_only_held=True,
           unknown_format_disclosed=True, extraction_failure_disclosed=True,
           exact_usable_source_unlocks=True, no_request_dispatched_while_held=True)
    # Keep the changed file intentionally unindexed to make the current-byte
    # hold deterministic, regardless of the runner's scan speed.
    click(coords=wait(lambda: locate_text(main,"Auto-Ingest","readiness-auto"),"Auto-Ingest",20))
    wait(lambda: visible("Intake paused", "readiness-paused"), "pause automatic intake", 20)
    usable.write_bytes(b"New revision of the readiness fixture; not imported.")
    query="Tender calculate room volume from known-source.txt."
    attach=wait(lambda: locate_text(main,"Attach","readiness-changed-attach"),"Attach control",20)
    send=wait(lambda: locate_text(main,"Send","readiness-changed-send"),"Send control",20)
    click(coords=((attach[0]+send[0])//2,attach[1]))
    send_keys("^a")
    send_keys(query, with_spaces=True, pause=0.01)
    send_keys("{ENTER}")
    wait(lambda: visible("waiting to be read", "readiness-stale-held"), "exact changed source held", 25)
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        assert not conn.execute("SELECT 1 FROM engineering_work_runs WHERE query=?", (query,)).fetchone()
        actual=conn.execute("SELECT file_hash FROM documents WHERE abs_path=?",(str(usable),)).fetchone()
        assert actual and actual[0]==hashlib.sha256(payload).hexdigest(),actual
    record("project-intake-changed-source-held", old_version_retained=True,
           exact_query_not_dispatched=True, chat_remains_open=True)
    click(coords=wait(lambda: locate_text(main,"Close Project","readiness-close"),"Close Project",25))
    picker=wait(lambda: window(proc.pid,"Select SerapeumAI Project Folder"),"project switch folder picker",25)
    picker.set_focus()
    send_keys("{ESC}")
    wait(lambda: not window(proc.pid,"Select SerapeumAI Project Folder"),"close temporary picker",20)


def handle_pdf_tools_warning(proc, cycle):
    # A fully offline PDFium + bundled OCR package needs no Poppler warning.
    # Other package configurations retain the optional-tool warning as tested.
    marker=root/"_internal"/"serapeum_pdf_backend.txt"
    ocr=root/"optional_tools"/"tesseract"
    fully_bundled=marker.is_file() and marker.read_text(encoding="ascii").strip()=="pdfium" and (ocr/"tesseract.exe").is_file() and all((ocr/"tessdata"/(lang+".traineddata")).is_file() for lang in ("eng","ara"))
    if fully_bundled:
        time.sleep(2)
        assert not window(proc.pid,"PDF Tools Setup Required"), "Unnecessary PDF tools popup in complete offline package"
        record("bundled-pdf-tools-warning-absent",cycle=cycle)
        return
    warning=wait(lambda:window(proc.pid,"PDF Tools Setup Required"),"optional tools warning",30)
    screenshot(warning,f"{cycle}-optional-warning")
    warning.post_message(0x0010)
    wait(lambda:not window(proc.pid,"PDF Tools Setup Required"),"warning dismissal",20)
    assert proc.poll() is None
    record("warning-dismissed",cycle=cycle)


def one_cycle(cycle):
    proc = subprocess.Popen([str(exe)], cwd=root)
    try:
        main = wait(lambda: window(proc.pid, "SerapeumAI | Engineering Workspace"), "main window")
        handle_pdf_tools_warning(proc,cycle)
        if cycle=="first" and os.environ.get("SERAPEUM_VERIFY_WORKSPACE")=="1":
            def shell_text(label, tag):
                return locate_grouped_text(main,label,tag) or locate_text(main,label,tag)
            wait(lambda:shell_text("Project desk","shell-first-desk"),"new Project desk visible",25)
            wait(lambda:shell_text("Choose local folder","shell-first-intake"),"visible first-run project action",25)
            main.set_focus()
            send_keys("%2")
            wait(lambda:shell_text("Files & references","shell-files"),"Alt+2 reaches files and references",25)
            send_keys("%1")
            wait(lambda:shell_text("Project desk","shell-return-desk"),"Alt+1 returns to project desk",25)
            wait(lambda:shell_text("Document control","shell-document-control"),"document control visible",25)
            wait(lambda:shell_text("Working","shell-working"),"Working folder explained before opening",25)
            wait(lambda:shell_text("Deliverables","shell-deliverables"),"Deliverables folder explained before opening",25)
            if window(proc.pid,"Technical Inspector"):
                raise RuntimeError("Technical Inspector was open by default")
            main.set_focus()
            coords=wait(lambda:locate_text(main,"Inspector","shell-inspector-toggle"),"Inspector toggle",25)
            record("workspace-inspector-pointer", x=coords[0], y=coords[1])
            click(coords=coords)
            panel=wait(lambda:window(proc.pid,"Technical Inspector"),"owned Inspector window opens",25)
            width,height=ImageGrab.grab().size
            pane=panel.rectangle()
            if not (0 <= pane.left < pane.right <= width and 0 <= pane.top < pane.bottom <= height):
                raise RuntimeError(f"Inspector window is outside the desktop: {pane}")
            for label in ("Read-only inspection","Local database","Facts and sources","Engine diagnostics"):
                point=wait(lambda:locate_grouped_text(panel,label,"drawer-"+label.replace(" ","-")),label+" visible in drawer",25)
                if not (pane.left <= point[0] < pane.right and pane.top <= point[1] < pane.bottom):
                    raise RuntimeError(f"Drawer control outside the panel: {label}")
            screenshot(panel,"workspace-inspector-open")
            panel.post_message(0x0010)
            wait(lambda:not window(proc.pid,"Technical Inspector"),"Inspector closes",25)
            main.set_focus()
            click(coords=wait(lambda:locate_text(main,"Inspector","shell-inspector-reopen"),"Inspector toggle after close",25))
            panel=wait(lambda:window(proc.pid,"Technical Inspector"),"Inspector reopens after close",25)
            panel.set_focus()
            send_keys("{ESC}")
            wait(lambda:not window(proc.pid,"Technical Inspector"),"Inspector Escape closes",25)
            screenshot(main,"workspace-redesign-first-run")
            record("workspace-redesign-entry",cycle=cycle,keyboard_navigation=True)
        if cycle=="first" and os.environ.get("SERAPEUM_VERIFY_INITIAL_INTAKE")=="1":
            exercise_initial_intake_gate(proc, main)
        if cycle=="restored":
            click(coords=wait(lambda:locate_text(main,"Restore Backup","restore-start"),"Restore Backup",25))
            choose_folder(proc,"Select SerapeumAI backup folder",backup_path,"restore")
            accept_dialog(proc,"Restore project","Yes")
            accept_dialog(proc,"Restore complete","OK")
            db=wait(lambda:next(iter((project/".serapeum").glob("serapeum_*.sqlite3")),None),"restored database",30)
            record("restored-by-application-ui",database=db.name)
        else:
            db = open_project(proc, main, cycle)
            if os.environ.get("SERAPEUM_VERIFY_WORKSPACE")=="1":
                for name in ("Working","Deliverables"):
                    if not (project/name).is_dir():
                        raise RuntimeError(f"Missing project output directory: {name}")
                record("workspace-output-folders-created",cycle=cycle)
        if workspace_gui:
            assert (project/"Working"/"ExistingDraft.txt").read_text(encoding="utf-8")=="DRAFT_SENTINEL"
        if sync_test:
            # Context selection is independently exercised by the normal GUI
            # acceptance on the same application; this mode qualifies rich file evidence.
            if not rich_office_ocr and not exact_inspector_gui:
                exercise_engineering_context(proc,main,db,cycle)
            try:
                jobs = wait(lambda: inspect_synced(db), "native PDF archive, FTS, fact and deferred AI", 90)
            except RuntimeError:
                if rich_mixed_pdf:
                    try:
                        record_mixed_intake_snapshot(db)
                    except Exception as diagnostic_error:
                        record("mixed-intake-diagnostic-error", error=repr(diagnostic_error))
                raise
            if workspace_gui:
                with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
                    assert not conn.execute("SELECT 1 FROM documents WHERE abs_path LIKE '%ExistingDraft.txt'").fetchone()
                    assert not conn.execute("SELECT 1 FROM job_queue WHERE type_name='INGEST_FILE' AND payload_json LIKE '%ExistingDraft.txt'").fetchone()
                record("workspace-output-excluded-from-intake",cycle=cycle)
            screenshot(main, f"{cycle}-sync-complete")
            record("offline-native-pdf-sync", cycle=cycle, jobs=jobs, archive_verified=True, search_match=True, area=45, analysis="DEFERRED", office_locations_verified=True, image_ocr="OCR_UNVERIFIED" if (rich_office_ocr or installed_png_ocr) else "PARTIAL")
            if rich_office_ocr:
                record("rich-office-ocr-records-verified",cycle=cycle,header_footer=True,slide_regions=True,hidden_sheet=True,ocr_word_box=True,review_only=True)
            if reference_gui:
                exercise_reference_gui(proc,main,db,cycle)
                jobs=wait(lambda:inspect_synced(db),'reference queue settled',60)
                if managed_gui:
                    # The previous installed run already proved U01/U02, intake
                    # and exact persisted receipts. Focus this lane on the one
                    # missing capability: no-model HOLD -> real model -> restore.
                    assert cycle=="first" and quantity_hold_gui
                    prove_quantity_hold_in_chat(proc,main,db)
                elif document_workflow_gui:
                    if cycle=="first":
                        document_workflow_review(proc,main,db,"U01")
                        if quantity_hold_gui:prove_quantity_hold_in_chat(proc,main,db)
                    else:document_workflow_recovered(proc,main,db,cycle)
            if schedule_workflow_gui:
                if cycle=="first":
                    programme.write_bytes(programme_new.encode("latin-1"))
                    def programme_ready():
                        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
                            row=conn.execute("SELECT status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(programme_hashes[1],)).fetchone()
                            return row and row[0]=="SUCCESS"
                    wait(programme_ready,"automatic current XER extraction",60)
                    document_workflow_review(proc,main,db,"U05")
                else:document_workflow_recovered(proc,main,db,cycle)
                jobs=wait(lambda:inspect_synced(db),"programme queue settled",60)
            if boq_workflow_gui:
                if cycle=="first":document_workflow_review(proc,main,db,"U04")
                else:document_workflow_recovered(proc,main,db,cycle)
            if procedure_gui:
                exercise_procedure_gui(proc,main,db,cycle)
                jobs=wait(lambda:inspect_synced(db),'procedure queue settled',60)
            if private_gui:
                private_reuse_gui(proc,main,db,cycle)
                jobs=inspect_synced(db)
            if discovery_gui:
                exercise_discovery_gui(proc,main,db,cycle)
                jobs=inspect_synced(db)
            if exact_inspector_gui:
                exercise_exact_inspector_gui(proc,main,db,cycle)
                jobs=inspect_synced(db)
            if native_fixtures:
                exercise_native_gui(proc,main,db,cycle)
            if schedule_fixtures:
                exercise_schedule_gui(proc,main,db,cycle)
            if cycle=="first":
                if not managed_gui:
                    exercise_auto_intake(main,db)
                    if document_workflow_gui:document_workflow_review(proc,main,db,"U02")
            else:
                time.sleep(7)
                assert inspect_synced(db)==jobs, "Reopening caused duplicate intake jobs"
                record("automatic-reopen-no-duplicate-jobs",cycle=cycle,jobs=jobs)
                verify_interrupted_visible(proc,main,db,cycle)
                if cycle=="reopen":
                    click(coords=wait(lambda:locate_text(main,"Backup Project","backup-start"),"Backup Project",25))
                    choose_folder(proc,"Choose backup folder outside project",backup_parent,"backup")
                    accept_dialog(proc,"Backup project","Yes")
                    accept_dialog(proc,"Backup complete","OK")
                    backup=wait(lambda:next(iter(backup_parent.glob(project.name+"-backup-*")),None),"named backup from UI",30)
                    manifest=json.loads((backup/"serapeum-backup.json").read_text(encoding="utf-8"))
                    assert manifest["original_root"]==str(project) and len(manifest["files"])>10
                    record("named-backup-created-in-ui",files=len(manifest["files"]),database=manifest["database"])
        main.post_message(0x0010)
        if proc.wait(timeout=30) != 0:
            raise RuntimeError("Nonzero process exit")
        record("clean-exit", cycle=cycle)
        return db
    finally:
        if proc.poll() is None:
            try:
                main = window(proc.pid, "SerapeumAI | Engineering Workspace")
                if main:
                    screenshot(main, f"{cycle}-failure")
                    _,image=screenshot(main,f"{cycle}-failure-ocr")
                    labels,_=ocr(np.array(image))
                    record("visible-ocr-labels",cycle=cycle,labels=[str(row[1]) for row in (labels or [])])
                    for visible in desktop.windows(process=proc.pid,visible_only=True):
                        if "Project engineering context" in visible.window_text() or "Engineering methods and ethics" in visible.window_text() or "Public reference discovery" in visible.window_text() or "Private reuse library" in visible.window_text():
                            _,dialog_image=screenshot(visible,f"{cycle}-context-failure-ocr")
                            dialog_labels,_=ocr(np.array(dialog_image))
                            record("visible-context-ocr-labels",cycle=cycle,labels=[str(row[1]) for row in (dialog_labels or [])])
                    record("window-tree", cycle=cycle, controls=[
                        {"name": c.window_text(), "class": c.class_name()}
                        for c in main.descendants()[:100]])
            except Exception:
                pass
            proc.terminate()
            proc.wait(timeout=15)

def inspect(db):
    if not db.exists():
        raise RuntimeError("Project database not preserved")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)]:
            raise RuntimeError(f"Integrity check failed: {integrity}")
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )]
        if "file_versions" not in tables:
            raise RuntimeError("Expected project schema missing")
        return tables

backup_parent=evidence.parent/"UI_Backups"
backup_parent.mkdir(exist_ok=True)
first = one_cycle("first")
before = inspect(first)
if managed_gui:
    assert sync_test and reference_gui and quantity_hold_gui
    assert inspect_context(first) and inspect_synced(first)
    assert quantity_hold_receipt and original.read_bytes()==initial_bytes
    restored=first
    # The focused installed proof below explicitly reopens the project with
    # the model, records a reviewed result, then independently restores its
    # entire database and archived sources with the model absent. The generic
    # portable baseline (including interruption and backup) remains unchanged.
    record("managed-focused-quantity-proof-start",no_model_hold=True,source_intake_verified=True)
else:
    if sync_test:
        seed_interrupted(first)
    second = one_cycle("reopen")
    after = inspect(second)
    if first != second or before != after or original.read_bytes() != initial_bytes:
        raise RuntimeError("Project DB path/schema or original changed across reopen")
    record("project-reopen-and-integrity", database=second.name, tables=len(after), original_unchanged=True)
    if sync_test:
        # Simulate loss after the actual program created the named backup.
        backup_path=next(iter(backup_parent.glob(project.name+"-backup-*")))
        displaced=evidence.parent/"Displaced_Project"
        saved=backup_path/".serapeum"/first.name
        before_jobs=inspect_synced(first)
        assert before_jobs is not None and inspect(saved)==before
        if not exact_inspector_gui and not reference_gui and not procedure_gui and not discovery_gui and not private_gui and not boq_workflow_gui and not schedule_workflow_gui:
            # A mixed PDF adds ingest/extract/link/document-build/deferred-analysis.
            # Keep the fixed baseline to reject duplicate jobs and retain the same
            # exact archive/OCR assertions before and after independent restoration.
            expected_jobs=expected_fixed_jobs(len(native_names) if native_fixtures else 0,
                                               [Path(x).suffix for x in schedule_names] if schedule_fixtures else [],
                                               rich_mixed_pdf)
            assert before_jobs == expected_jobs, (before_jobs, expected_jobs)
            expected_sources=["fixture.txt","Technical-Scope.pdf","fixture.docx","fixture.pptx","fixture.xlsx","fixture.png","automatic.txt","automatic.txt"]
            if native_fixtures:expected_sources.extend(native_names)
            if schedule_fixtures:expected_sources.extend(schedule_names)
            if rich_mixed_pdf:expected_sources.append("Native-and-raster.pdf")
            with closing(sqlite3.connect(first.as_uri()+"?mode=ro",uri=True)) as conn:
                assert verify_fixed_job_population(conn,expected_sources)==expected_jobs
            with closing(sqlite3.connect(saved.as_uri()+"?mode=ro",uri=True)) as conn:
                assert verify_fixed_job_population(conn,expected_sources)==expected_jobs
            if rich_mixed_pdf:
                assert inspect_synced(saved) == expected_jobs
        # Windows can briefly retain handles after process exit. Every SQLite
        # reader above is explicitly closed; wait only for transient sharing locks.
        def displace_project():
            try:
                project.rename(displaced)
                return True
            except PermissionError:
                return False
        wait(displace_project, "release synthetic project handles after clean exit", 20)
        assert not project.exists() and displaced.is_dir()
        restored=one_cycle("restored")
        assert inspect(restored)==before and inspect_synced(restored)==before_jobs and (rich_office_ocr or exact_inspector_gui or inspect_context(restored))
        assert original.read_bytes()==initial_bytes
        record("application-ui-project-backup-restored", database=restored.name,
               jobs=before_jobs, originals_verified=True, no_reimport=True)
def exercise_engineering_interruption(db):
    # Detached, loopback-only proof of UI/client behavior. The fixture delays
    # the planner response; it does not demonstrate actual model capability.
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from threading import Event,Thread
    armed,entered,released=Event(),Event(),Event()
    received=[]
    model="synthetic-planner"
    query="Tender calculate room volume for plant room."
    class LocalPlanner(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def reply(self,code,payload):
            data=json.dumps(payload).encode()
            try:
                self.send_response(code)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
        def do_GET(self):
            if self.path=="/v1/models":
                self.reply(200,{"object":"list","data":[{"id":model,"object":"model"}]})
            else:self.reply(404,{"error":"fixture exposes only OpenAI-compatible loopback"})
        def do_POST(self):
            if self.path!="/v1/chat/completions":
                self.reply(404,{"error":"unsupported fixture route"});return
            raw=self.rfile.read(int(self.headers.get("Content-Length","0")))
            request=json.loads(raw)
            prompt=next((m.get("content") for m in request.get("messages",[]) if m.get("role")=="user"),None)
            if not armed.is_set() or not isinstance(prompt,str) or query not in prompt or "input_choices" not in prompt:
                self.reply(200,{"choices":[{"index":0,"message":{"role":"assistant","content":"{}"},"finish_reason":"stop"}]})
                return
            received.append(request["model"]);entered.set()
            if not released.wait(55):
                self.reply(503,{"error":"fixture timeout"});return
            self.reply(200,{"id":"synthetic-planner-response","object":"chat.completion","model":model,"choices":[{"index":0,"message":{"role":"assistant","content":"{}"},"finish_reason":"stop"}]})
    fixture=ThreadingHTTPServer(("127.0.0.1",0),LocalPlanner)
    runner=Thread(target=fixture.serve_forever,daemon=True);runner.start()
    env=dict(os.environ,SERAPEUM_LM_STUDIO_URL="http://127.0.0.1:"+str(fixture.server_port),
        SERAPEUM_LM_STUDIO_ENABLED="1",SERAPEUM_MODELS_CHAT_MODEL=model,SERAPEUM_MODELS_UNIVERSAL_MODEL=model)
    def mount(tag):
        proc=subprocess.Popen([str(exe)], cwd=root,env=env)
        try:
            main=wait(lambda:window(proc.pid,"SerapeumAI | Engineering Workspace"),"engineering interruption app",35)
            handle_pdf_tools_warning(proc,tag)
            assert open_project(proc,main,tag)==db
            inspect_context(db)
            click(coords=wait(lambda:locate_text(main,"Chat",tag+"-chat") or locate_grouped_text(main,"Expert Chat",tag+"-expert"),"actual Chat",25))
            return proc,main
        except BaseException:
            if proc.poll() is None:proc.terminate();proc.wait(timeout=15)
            raise
    def send_request(main,tag):
        attach=wait(lambda:locate_text(main,"Attach",tag+"-attach"),"Attach control",25)
        send=wait(lambda:locate_text(main,"Send",tag+"-send"),"Send control",25)
        point=locate_grouped_text(main,"Ask about the project",tag+"-input") or ((attach[0]+send[0])//2,attach[1])
        click(coords=point);send_keys(query,with_spaces=True,pause=0.015);click(coords=send)
        assert entered.wait(35), "Mounted quantity planner did not reach stalled fixture"
    def latest():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            return conn.execute("SELECT run_id,state,payload_json FROM engineering_work_runs WHERE query=? ORDER BY rowid DESC LIMIT 1",(query,)).fetchone()
    def validate_no_tools(row,expected_state):
        assert row[1]==expected_state
        payload=json.loads(row[2]);envelope=payload["request_envelope"]
        assert envelope["journey"]=="U03" and not envelope["attempts"] and not payload["can_govern_truth"]
        return payload
    proc=None
    try:
        proc,main=mount("cancel-first")
        armed.set();send_request(main,"cancel-first")
        first=latest();validate_no_tools(first,"IN_PROGRESS")
        wait(lambda:locate_grouped_text(main,"Method selected","cancel-stage"),"visible stage before cancellation",20)
        click(coords=wait(lambda:locate_grouped_text(main,"Cancel request","cancel-button"),"Cancel request button",20))
        wait(lambda:locate_grouped_text(main,"Cancellation requested","cancel-wait"),"visible cancelling status",20)
        released.set()
        def completed():
            row=latest()
            return row if row[0]==first[0] and row[1]=="HOLD" else None
        stopped=wait(completed,"cancelled engineering receipt",30)
        assert validate_no_tools(stopped,"HOLD")["request_envelope"]["classification"]=="CANCELLED_BY_OPERATOR"
        wait(lambda:locate_grouped_text(main,"Cancelled before completing","cancel-confirmed"),"cancellation receipt visibly displayed",22)
        record("actual-engineering-cancel",run_id=stopped[0],safe_step=True,no_tools=True,no_approval=True)
        entered.clear();released.clear()
        send_request(main,"before-crash")
        crashed=latest();validate_no_tools(crashed,"IN_PROGRESS")
        assert crashed[0]!=stopped[0] and received==[model,model]
        proc.kill();proc.wait(timeout=20)
        armed.clear();released.set()
        proc,main=mount("after-crash")
        assert latest()==crashed
        dlg=open_engineering_history(proc,main,"after-crash")
        wait(lambda:locate_grouped_text(dlg,"Interrupted; no automatic replay","interrupted-engineering-history"),"interrupted engineering receipt visible",30)
        close_engineering_history(proc,dlg)
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            assert conn.execute("SELECT state,payload_json FROM engineering_work_runs WHERE run_id=?",(stopped[0],)).fetchone()==stopped[1:]
            assert conn.execute("SELECT COUNT(*) FROM engineering_work_reviews WHERE run_id IN (?,?)",(stopped[0],crashed[0])).fetchone()[0]==0
            assert conn.execute("SELECT COUNT(*) FROM engineering_work_runs WHERE query=?",(query,)).fetchone()[0]==3
        assert len(received)==2 and inspect(db)
        record("actual-engineering-hard-close-reopened",run_id=crashed[0],no_replay=True,no_approval=True,synthetic_provider=True)
        main.post_message(0x0010)
        assert proc.wait(timeout=30)==0
    finally:
        armed.clear();released.set()
        if proc and proc.poll() is None:
            try:
                main=window(proc.pid,"SerapeumAI | Engineering Workspace")
                if main:
                    _,image=screenshot(main,"engineering-interruption-failure")
                    labels,_=ocr(np.array(image))
                    record("visible-ocr-labels",cycle="engineering-interruption",labels=[str(row[1]) for row in labels or []])
            finally:
                proc.terminate();proc.wait(timeout=15)
        fixture.shutdown();fixture.server_close()

def check_visible_engineering_card(main,payload):
    # Copy exactly what the installed GUI offers to the engineer; numbers
    # and disclosure must come from the same already verified saved record.
    import tkinter as tk
    wait(lambda:locate_grouped_text(main,"Engineering evidence","real-engineering-evidence"),
         "engineering evidence action visible",28)
    click(coords=wait(lambda:locate_grouped_text(main,"Copy Evidence","real-copy-engineering"),
                      "copy evidence button visible",25))
    clipboard=tk.Tk();clipboard.withdraw()
    try:
        text=wait(lambda:clipboard.clipboard_get() if "Context, method and assumptions" in clipboard.clipboard_get() else None,
                  "real application engineering evidence on clipboard",20)
    finally:clipboard.destroy()
    for value in ("Review required","Calculated result: 30 m","Context, method and assumptions","Project and reference sources",
                  "Checks and limits","plant_room.txt","2026","room_volume","No separate assumptions recorded."):
        assert value in text,(value,text)
    assert payload["inputs"][0]["file_version_id"] in text
    assert payload["references"][0]["method_quote"] in text
    record("actual-packaged-engineering-card",visible=True,verified_result="30",with_sources=True,with_method=True,with_limits=True)

def prove_actual_packaged_model(db):
    # Real local inference is isolated from the preceding offline/restore
    # cycles. The workflow prefetches and verifies binary/model digests.
    import urllib.request
    if managed_gui:
        assert managed_held_model.is_file() and not managed_model.exists()
        managed_held_model.rename(managed_model)
        alias="serapeum-managed-offline-candidate"
        # No manual endpoint, external server or staged config is supplied.
        env=dict(os.environ)
    else:
        endpoint=os.environ["SERAPEUM_PACKAGED_MODEL_ENDPOINT"]
        assert endpoint=="http://127.0.0.1:19493"
        alias=os.environ["SERAPEUM_PACKAGED_MODEL_ALIAS"]
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(endpoint+"/v1/models",timeout=5) as response:
            assert [d["id"] for d in json.load(response)["data"]]==[alias]
        env=dict(os.environ,SERAPEUM_LM_STUDIO_URL=endpoint,SERAPEUM_LM_STUDIO_ENABLED="1",
                 SERAPEUM_MODELS_CHAT_MODEL=alias,SERAPEUM_MODELS_UNIVERSAL_MODEL=alias)
    query="Tender calculate room volume for plant room."
    def open_chat(cycle,backup=None):
        use_env=env if backup is None else dict(env,SERAPEUM_LM_STUDIO_ENABLED="0")
        proc=subprocess.Popen([str(exe)],cwd=root,env=use_env)
        try:
            main=wait(lambda:window(proc.pid,"SerapeumAI | Engineering Workspace"),"actual model app",150 if managed_gui else 35)
            handle_pdf_tools_warning(proc,cycle)
            if backup is None:
                assert open_project(proc,main,cycle)==db
            else:
                click(coords=wait(lambda:locate_text(main,"Restore Backup",cycle+"-restore-start"),"Restore Backup",25))
                choose_folder(proc,"Select SerapeumAI backup folder",backup,cycle)
                accept_dialog(proc,"Restore project","Yes")
                accept_dialog(proc,"Restore complete","OK")
                wait(lambda:db.is_file(),"real-model project DB restored",30)
                wait(lambda:locate_text(main,f"Project: {project.name}",cycle+"-mounted"),
                     "restored project mounted in local review mode",25)
            assert inspect_context(db)
            click(coords=wait(lambda:locate_text(main,"Chat",cycle+"-chat") or locate_grouped_text(main,"Expert Chat",cycle+"-expert-chat"),"Chat navigation",25))
            return proc,main
        except BaseException:
            if proc.poll() is None:proc.terminate();proc.wait(timeout=15)
            raise
    def read_records():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            return conn.execute("SELECT run_id,state,payload_json FROM engineering_work_runs WHERE query=? ORDER BY rowid",(query,)).fetchall()
    proc=None
    try:
        initial=read_records()
        assert len(initial)==1 and initial[0][1]=="HOLD"
        proc,main=open_chat("real-model")
        attach=wait(lambda:locate_text(main,"Attach","real-model-attach"),"Attach",25)
        send=wait(lambda:locate_text(main,"Send","real-model-send"),"Send",25)
        point=locate_grouped_text(main,"Ask about the project","real-model-input") or ((attach[0]+send[0])//2,attach[1])
        if managed_gui:
            prepare_exact_chat_input(main,query,"real-model-managed",attach,send)
        else:
            click(coords=point);send_keys(query,with_spaces=True,pause=0.015)
        click(coords=send)
        def terminal():
            rows=read_records()
            return rows[-1] if len(rows)==2 and rows[-1][1] in ("HOLD","PROPOSED") else None
        run_id,state,raw=wait(terminal,"actual real model U03 result",110)
        payload=json.loads(raw)
        record("packaged-real-model-decision",alias=alias,status=state,reason=payload["reason"],
               proposals=payload.get("model_proposal"),result=(payload.get("result") or {}).get("computed_result"))
        if managed_gui:
            logs=list(root.rglob("serapeum.log"))
            assert any(any(marker in log.read_text(encoding="utf-8",errors="replace") for marker in ("App-owned local CPU runtime ready","App-owned local VULKAN runtime ready")) for log in logs), "App-owned local session not evidenced"
            record("app-owned-local-runtime-proof",alias=alias,provider="app_owned_offline",external_provider=False)
        assert state=="PROPOSED" and payload["result"]["computed_result"]=="30",payload["reason"]
        assert not payload["can_govern_truth"] and payload["engineering_context"]["stage"]=="TENDER"
        assert [source["field"] for source in payload["inputs"]]==["length","width","height"]
        assert all(Path(i["source_path"]).name=="plant_room.txt" for i in payload["inputs"])
        assert payload["references"][0]["edition"]=="2026"
        assert len(payload["request_envelope"]["attempts"])==4 and all(a["status"]=="SUCCEEDED" for a in payload["request_envelope"]["attempts"])
        if os.environ.get("SERAPEUM_ENGINEERING_CARD_GUI")=="1":
            check_visible_engineering_card(main,payload)
        def approve():
            return locate_grouped_text(main,"Approve stage quantity","real-quantity-approve")
        click(coords=wait(approve,"stage-only quantity review control",30))
        dlg=wait(lambda:window(proc.pid,"Engineer review"),"quantity review reason",25);dlg.set_focus()
        note="Synthetic real model review only"
        send_keys(note,with_spaces=True,pause=0.015);send_keys("{ENTER}")
        def receipt():
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
                return conn.execute("SELECT decision,note FROM engineering_work_reviews WHERE run_id=?",(run_id,)).fetchone()
        assert wait(receipt,"saved stage review actual real model",30)==("APPROVE",note)
        main.post_message(0x0010)
        assert proc.wait(timeout=30)==0
        proc,main=open_chat("real-model-reopen")
        assert read_records()==initial+[(run_id,state,raw)] and receipt()==("APPROVE",note)
        dlg=open_engineering_history(proc,main,"real-model-recovered")
        wait(lambda:locate_grouped_text(dlg,"30","real-model-history-quantity") or locate_grouped_text(dlg,"room_volume","real-model-history-type"),"actual quantity record visible",30)
        close_engineering_history(proc,dlg)
        record("packaged-real-model-review-recovered",alias=alias,result_m3="30",tool_calls=4,no_replay=True,run_id=run_id)
        if managed_gui and os.environ.get("SERAPEUM_REAL_SCOPE_TRIAL_GUI")=="1":
            import tkinter as tk
            def submit_text(message,tag):
                attach=wait(lambda:locate_text(main,"Attach",tag+"-attach"),"Attach",25)
                send=wait(lambda:locate_text(main,"Send",tag+"-send"),"Send",25)
                prepare_exact_chat_input(main,message,tag,attach,send)
                click(coords=send)
            submit_text("Hi","trial-greeting")
            wait(lambda:locate_grouped_text(main,"What would you like to work on", "trial-greeting-response"),"visible greeting response",35)
            submit_text("What is the scope of this project?","trial-scope")
            wait(lambda:locate_grouped_text(main,"generator room","trial-scope-answer"),"visible scope response grounded in fixture",100)
            click(coords=wait(lambda:locate_grouped_text(main,"Copy Evidence","trial-scope-copy-evidence"),"scope source evidence",25))
            clipboard=tk.Tk();clipboard.withdraw()
            try:
                scope_text=wait(lambda:clipboard.clipboard_get() if "Technical-Scope.pdf" in clipboard.clipboard_get() else None,"scope source clipboard",20)
            finally:clipboard.destroy()
            assert "generator room" in scope_text.casefold() and "Technical-Scope.pdf" in scope_text
            assert pdf_digest in scope_text,scope_text
            record("installed-greeting-and-source-linked-scope",source_sha256=pdf_digest,fixture="Technical-Scope.pdf",scope_marker="generator room",actual_managed_runtime=True)

        if os.environ.get("SERAPEUM_PACKAGED_CHECKPOINT_GUI")=="1":
            checkpoint_id,continued=check_packaged_saved_checkpoint(proc,main,db,query,raw)
        if os.environ.get("SERAPEUM_PACKAGED_U03_RESTORE")=="1":
            assert os.environ.get("SERAPEUM_PACKAGED_CHECKPOINT_GUI")!="1"
            def snapshot(path):
                with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as conn:
                    exact_run=conn.execute("SELECT run_id,state,payload_json FROM engineering_work_runs WHERE query=? ORDER BY rowid",(query,)).fetchall()
                    approvals=conn.execute("SELECT decision,note,created_at FROM engineering_work_reviews WHERE run_id=?",(run_id,)).fetchall()
                    facts=conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
                    jobs=conn.execute("SELECT COUNT(*) FROM job_queue").fetchone()[0]
                    rel=conn.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(payload["inputs"][0]["file_version_id"],)).fetchone()[0]
                    all_runs=conn.execute("SELECT run_id,state,payload_json FROM engineering_work_runs ORDER BY rowid").fetchall()
                    all_reviews=conn.execute("SELECT run_id,decision,note,created_at FROM engineering_work_reviews ORDER BY rowid").fetchall()
                    versions=conn.execute("SELECT file_version_id,sha256,archive_relpath FROM file_versions ORDER BY file_version_id").fetchall()
                    assert conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
                    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
                digest=hashlib.sha256((path.parent/rel).read_bytes()).hexdigest()
                assert digest==payload["inputs"][0]["file_version_id"]
                if managed_gui:
                    assert versions and all(hashlib.sha256((path.parent/arc).read_bytes()).hexdigest()==sha for _,sha,arc in versions)
                return exact_run,approvals,facts,jobs,digest,all_runs,all_reviews,versions
            baseline=snapshot(db)
            assert baseline[0]==initial+[(run_id,state,raw)] and len(baseline[1])==1
            destination=evidence.parent/"Real_Quantity_Backups"
            destination.mkdir(exist_ok=True)
            click(coords=wait(lambda:locate_text(main,"Dashboard","real-quantity-dashboard"),"Dashboard",25))
            click(coords=wait(lambda:locate_text(main,"Backup Project","real-quantity-backup"),"Backup Project",25))
            choose_folder(proc,"Choose backup folder outside project",destination,"real-quantity-backup")
            accept_dialog(proc,"Backup project","Yes")
            accept_dialog(proc,"Backup complete","OK")
            full_backup=wait(lambda:next(iter(destination.glob(project.name+"-backup-*")),None),
                             "named backup acquired after real quantity approval",30)
            assert snapshot(full_backup/".serapeum"/db.name)==baseline
            main.post_message(0x0010)
            assert proc.wait(timeout=30)==0
            displaced=evidence.parent/"Displaced_Real_Quantity_Project"
            def displace_quantity():
                try:
                    project.rename(displaced)
                    return not project.exists() and displaced.is_dir()
                except PermissionError:
                    return False
            wait(displace_quantity,"displace real quantity project before restore",20)
            # Set the packaged app's supported machine-local no-model provider.
            # Merely disabling the legacy LM Studio flag can select embedded mode.
            from yaml import safe_load,safe_dump
            config_root = root / "_internal"
            assert (config_root / "src").is_dir(), "Expected packaged config root not found"
            override=config_root/".serapeum"/"config.yaml"
            override.parent.mkdir(exist_ok=True)
            previous_config=override.read_bytes() if override.exists() else None
            cfg=safe_load(previous_config) if previous_config else {}
            cfg=cfg or {}
            cfg.setdefault("runtime",{})["selected_provider"]="local_review_only"
            override.write_text(safe_dump(cfg,sort_keys=False),encoding="utf-8")
            if managed_gui:
                managed_model.rename(managed_held_model)
            proc,main=open_chat("real-model-independent-restore",backup=full_backup)
            assert snapshot(db)==baseline and receipt()==("APPROVE",note)
            app_log=project/".serapeum"/"logs"/"project.log"
            assert "Initialized in local-only review mode" in app_log.read_text(encoding="utf-8",errors="replace"),"Local-only provider did not initialize during restore"
            dlg=open_engineering_history(proc,main,"real-model-independent-restore")
            wait(lambda:locate_grouped_text(dlg,"30","real-restored-quantity") or
                 locate_grouped_text(dlg,"room_volume","real-restored-formula"),"restored quantity visible",30)
            close_engineering_history(proc,dlg)
            assert snapshot(db)==baseline, "Application replayed or altered the restored receipt"
            record("packaged-real-model-independent-backup-restored",result_m3="30",tool_calls=4,
                   stage_approval=True,source_verified=True,no_replay=True,provider="local_review_only",run_id=run_id)
        main.post_message(0x0010)
        assert proc.wait(timeout=30)==0
    finally:
        if proc and proc.poll() is None:
            try:
                main=window(proc.pid,"SerapeumAI | Engineering Workspace")
                if main:
                    _,image=screenshot(main,"real-model-gui-failure")
                    labels,_=ocr(np.array(image))
                    record("visible-ocr-labels",cycle="packaged-real-model",labels=[str(row[1]) for row in labels or []])
            finally:
                proc.terminate();proc.wait(timeout=15)

def check_packaged_saved_checkpoint(proc,main,db,query,full_result):
    # Test-only state injection: the real packaged run supplied the exact
    # source, selected clause and first audited conversion. The source suite
    # separately tests an actual operator cancellation after this conversion.
    from uuid import uuid4
    import copy
    base=json.loads(full_result)
    checkpoint_id=uuid4().hex
    envelope=copy.deepcopy(base["request_envelope"])
    first=envelope["attempts"][0]
    assert first["status"]=="SUCCEEDED" and first["tool_id"]=="unit_conversion.local"
    envelope.update(attempts=[first],checks=[],classification="CANCELLED_BY_OPERATOR")
    envelope["transitions"]=envelope["transitions"][:5]+[{"stage":"HOLD","at":int(time.time())}]
    reason="Synthetic cancellation checkpoint for installed UI test"
    checkpoint=dict(run_id=checkpoint_id,project_id=base["project_id"],state="HOLD",reason=reason,
        result=None,request_envelope=envelope,inputs=envelope["evidence_plan"],references=[],
        engineering_context=base["engineering_context"],can_govern_truth=False,tool_results=[],audit_events=[])
    checkpoint_json=json.dumps(checkpoint,ensure_ascii=False)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("INSERT INTO engineering_work_runs(run_id,project_id,query,state,payload_json,created_at) VALUES (?,?,?,?,?,?)",
            (checkpoint_id,base["project_id"],query,"HOLD",checkpoint_json,int(time.time())))
        conn.commit()
    dlg=open_engineering_history(proc,main,"resume-ready")
    def button():
        found=locate_grouped_text(dlg,"Continue saved quantity","continue-saved-qty")
        if not found:
            from pywinauto.mouse import scroll
            rect=dlg.rectangle()
            scroll(coords=((rect.left+rect.right)//2,(rect.top+rect.bottom)//2),wheel_dist=-3)
        return found
    click(coords=wait(button,"Continue saved quantity button",35))
    wait(lambda:not window(proc.pid,"Saved engineering review records"),"continuation view closed",20)
    def child_record():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            row=conn.execute("""SELECT run_id,state,payload_json FROM engineering_work_runs
              WHERE json_extract(payload_json,'$.request_envelope.continuation_of.run_id')=?""",(checkpoint_id,)).fetchone()
            return row if row and row[1] in ("HOLD","PROPOSED") else None
    child=wait(child_record,"actual continued quantity result",55)
    payload=json.loads(child[2]);lineage=payload["request_envelope"]["continuation_of"]
    assert child[1]=="PROPOSED" and payload["result"]["computed_result"]=="30",payload
    assert lineage["reused_request_ids"]==[first["request_id"]] and lineage["completed_fields"]==["length"]
    remaining=payload["request_envelope"]["attempts"]
    assert [a["tool_id"] for a in remaining]==["unit_conversion.local","unit_conversion.local","quantity_formula.local"]
    assert all(a["request_id"]!=first["request_id"] and a["status"]=="SUCCEEDED" for a in remaining)
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        assert conn.execute("SELECT state,payload_json FROM engineering_work_runs WHERE run_id=?",(checkpoint_id,)).fetchone()==("HOLD",checkpoint_json)
        assert conn.execute("SELECT COUNT(*) FROM engineering_work_reviews WHERE run_id=?",(child[0],)).fetchone()[0]==0
    record("actual-packaged-checkpoint-continuation",parent=checkpoint_id,child=child[0],existing_calls=1,new_calls=3,fixture_injected=True,quantity_m3="30")
    return checkpoint_id,child

if private_gui:
    second_private_project()
if managed_gui or os.environ.get("SERAPEUM_PACKAGED_MODEL_ENDPOINT"):
    assert sync_test and quantity_hold_gui
    try:
        prove_actual_packaged_model(restored)
    finally:
        if managed_gui and managed_held_model.exists():
            managed_held_model.rename(managed_model)
if os.environ.get("SERAPEUM_ENGINEERING_CANCEL_GUI")=="1":
    assert sync_test and quantity_hold_gui
    exercise_engineering_interruption(restored)
if installed_model_held_gui:
    assert managed_held_model.exists() and not managed_model.exists()
    record("installed-model-execution",status="MODEL_NOT_RUN_HOSTED_RESOURCE_LIMIT",payload_verified=True,reason="Selected live coordinator requires actual eligible target hardware; no inference executed.")
record("scope", status="PASS", limitation=("Hosted Windows full installed CPU candidate: explicit actual quantity, stage review, independent model-absent restore; not a physically clean machine, released model or engineer acceptance." if managed_gui else "Hosted Windows native PDF ingestion with no model, FTS and fact persistence across reopen and independent synthetic backup recovery; restore by actual GUI; context verified in standard mode, rich Office source locations and installed OCR in rich mode; model execution not qualified by GUI." if sync_test else "Hosted Windows interactive automation of warning, folder selection, reopen and integrity. Full clean VM acceptance and real document processing not qualified."))
