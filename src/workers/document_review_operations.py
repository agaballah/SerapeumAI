"""Fixed source-review operations executed solely in the shared reader worker.

Return source-linked JSON or bounded raw RGB; never model output, arbitrary
callable, project database, or compressed image bytes for parent decoding.
"""
from __future__ import annotations
import hashlib
import math
from src.engine.extractors.base import ExtractionResult

PDF_KINDS={"pdf_render","pdf_written","pdf_region","pdf_scale","pdf_words","pdf_measurement_frame","pdf_vector_manifest","pdf_source_manifests","pdf_reference_text","pdf_native_text_set","pdf_quote_crop","pdf_visual_region","pdf_sheet_ocr","pdf_ruled_table","pdf_embedded_font_candidates","pdf_native_page_characters","pdf_render_command_manifest","pdf_tagged_native_cell_text"}
RASTER_EXTENSIONS={".png",".jpg",".jpeg",".bmp",".tif",".tiff",".webp"}
MAX_RASTER_PIXELS=32_000_000
MAX_PIXEL_BYTES=3*MAX_RASTER_PIXELS


def validate_operation(route,op):
    if route not in ("pdf_operation","raster_operation","workbook_operation","cad_operation","doc_operation","ifc_material_operation","office_picture_operation"):
        if op is not None:raise ValueError("Unexpected review operation")
        return
    if route=="ifc_material_operation":
        import re
        if op in ({"kind":"ifc_distribution_inventory"},{"kind":"ifc_space_profile_inventory"},{"kind":"ifc_material_assignment_inventory"}):return
        if isinstance(op,dict) and op.get("kind")=="ifc_component_types":
            if set(op)!={"kind","entity_class"} or not isinstance(op["entity_class"],str) or not re.fullmatch(r"Ifc[A-Z][A-Za-z0-9]{1,79}",op["entity_class"]):raise ValueError("Invalid exact IFC element class.")
            return
        if not isinstance(op,dict) or set(op)!={"kind","limit"} or op["kind"]!="rvt_materials" or type(op["limit"]) is not int or not 0<=op["limit"]<=50000:raise ValueError("Invalid bounded RVT scaffold material operation")
        return
    if route=="doc_operation":
        if op!={"kind":"doc_fields"}:raise ValueError("Invalid legacy DOC source operation")
        return
    if route=="cad_operation":
        import re
        if not isinstance(op,dict) or op.get("kind") not in ("cad_inventory","cad_rectangle","cad_layer","cad_note"):raise ValueError("Invalid CAD source review operation")
        fields={"kind"};kind=op["kind"]
        if kind=="cad_rectangle":
            fields.update(("item","handle"))
            if not isinstance(op.get("item"),str) or not 1<=len(op["item"])<=255 or not isinstance(op.get("handle"),str) or not re.fullmatch(r"[0-9A-Fa-f]{1,32}",op["handle"]):
                raise ValueError("Exact CAD item and handle required")
        if kind=="cad_note":
            fields.add("handle")
            if not isinstance(op.get("handle"),str) or not re.fullmatch(r"[0-9A-Fa-f]{1,32}",op["handle"]):
                raise ValueError("Exact CAD note handle required")
        if kind=="cad_layer":
            fields.update(("layer","handle"))
            handle,layer=op.get("handle"),op.get("layer")
            if (handle is None)==(layer is None) or (handle is not None and (not isinstance(handle,str) or not re.fullmatch(r"[0-9A-Fa-f]{1,32}",handle))) or (layer is not None and (not isinstance(layer,str) or not 1<=len(layer)<=255)):
                raise ValueError("Select an exact CAD layer or handle")
        if set(op)!=fields:raise ValueError("Unexpected CAD review arguments")
        return
    if route=="office_picture_operation":
        if op!={"kind":"office_picture_custody"}:raise ValueError("Invalid native Office picture operation")
        return
    if route=="workbook_operation":
        if not isinstance(op,dict) or op.get("kind") not in ("workbook_cells","workbook_preflight","workbook_sheets","workbook_rows","workbook_native_definition_inventory"):raise ValueError("Invalid workbook operation")
        kind=op["kind"];fields={"kind"}
        if kind in ("workbook_cells","workbook_rows"):
            fields.add("sheet")
            if not isinstance(op.get("sheet"),str) or not 1<=len(op["sheet"])<=128:raise ValueError("Exact worksheet required")
        if kind=="workbook_rows" and "columns" in op:
            fields.add("columns");cols=op["columns"]
            if not isinstance(cols,list) or not 1<=len(cols)<=12 or any(not isinstance(c,str) or not 1<=len(c)<=128 for c in cols) or len(set(c.casefold() for c in cols))!=len(cols):
                raise ValueError("Invalid bounded workbook columns")
        if kind=="workbook_cells":
            import re
            fields.add("addresses");a=op.get("addresses")
            if not isinstance(a,list) or not 1<=len(a)<=500 or any(not isinstance(v,str) or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,5}",v) for v in a) or len(set(a))!=len(a):
                raise ValueError("Invalid bounded source cell set")
        if set(op)!=fields:raise ValueError("Unexpected workbook review arguments")
        return
    if not isinstance(op,dict) or type(op.get("page")) is not int or not 1<=op["page"]<=4096:
        raise ValueError("Review operation requires an exact bounded source page")
    kind=op.get("kind")
    fields={"kind","page"}
    if route=="raster_operation":
        if kind=="raster_primary_ocr":
            from src.engine.extractors.local_ocr import validate_languages
            if set(op)!={"kind","page","language"} or op["page"]!=1:raise ValueError("Select one bounded exact embedded raster frame")
            validate_languages(op["language"])
            return
        if kind not in ("raster_frame","raster_independent_ocr") or set(op)!=fields:raise ValueError("Invalid raster review operation")
        return
    if kind not in PDF_KINDS:raise ValueError("Unsupported PDF review operation")
    if kind in ("pdf_render","pdf_written","pdf_scale","pdf_native_text_set"):
        fields.add("backend")
        if op.get("backend") not in ("pdfium","pymupdf"):raise ValueError("Invalid review backend")
    if kind=="pdf_render":
        fields.update(("zoom","with_frame","review"))
        zoom=op.get("zoom")
        if type(zoom) not in (int,float) or not math.isfinite(zoom) or not 1<=zoom<=3 or type(op.get("with_frame")) is not bool or type(op.get("review")) is not bool:
            raise ValueError("Invalid bounded PDF render request")
        if op["backend"]=="pdfium" and ((op["with_frame"] and not op["review"]) or zoom!=1):raise ValueError("Invalid PDFium preview coordinates")
        if op["review"] and op["backend"]!="pdfium":raise ValueError("Invalid review renderer")
    if kind=="pdf_native_text_set":
        fields.update(("pages","mode"));pages=op.get("pages")
        if op.get("mode")=="revision":
            if pages is not None or op["page"]!=1:raise ValueError("Revision inspection requires the complete source")
        elif op.get("mode")=="bid":
            if op["backend"]!="pdfium" or not isinstance(pages,list) or not 1<=len(pages)<=1000 or any(type(n) is not int or not 1<=n<=4096 for n in pages) or pages!=sorted(set(pages)) or op["page"]!=pages[0]:
                raise ValueError("Invalid selected native bid pages")
        else:raise ValueError("Invalid native text operation mode")
    if kind=="pdf_reference_text" and "backend" in op:
        fields.add("backend")
        if op["backend"] not in ("pdfium","pypdf"):raise ValueError("Invalid native reference backend")
    if kind=="pdf_tagged_native_cell_text":
        fields.add("mcids");ids=op.get("mcids")
        if not isinstance(ids,list) or not 1<=len(ids)<=1000 or any(type(x) is not int or not 0<=x<=2**31-1 for x in ids) or ids!=sorted(set(ids)):raise ValueError("Exact bounded authored page MCIDs required.")
    if kind=="pdf_sheet_ocr":
        from src.engine.extractors.local_ocr import validate_languages
        fields.add("language")
        validate_languages(op.get("language"))
    if kind=="pdf_ruled_table":
        from src.engine.extractors.local_ocr import validate_languages
        fields.update(("region","language"));r=op.get("region")
        validate_languages(op.get("language"))
        if not isinstance(r,list) or len(r)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>100000 for v in r) or not (r[0]<r[2] and r[1]<r[3]):
            raise ValueError("Invalid selected original PDF table region")
    if kind=="pdf_visual_region":
        fields.update(("region","rotation","psm","language"));r=op.get("region")
        import re
        if not isinstance(r,list) or len(r)!=4 or any(type(v) not in (int,float) or not math.isfinite(v) or abs(v)>100000 for v in r) or not (r[0]<r[2] and r[1]<r[3]) or op.get("rotation") not in (0,90,180,270) or type(op.get("rotation")) is not int or type(op.get("psm")) is not int or op["psm"] not in (6,7) or not isinstance(op.get("language"),str) or len(op["language"])>128 or not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*",op["language"]):
            raise ValueError("Invalid bounded visual source region")
    if kind=="pdf_quote_crop":
        fields.add("regions");regions=op.get("regions")
        if not isinstance(regions,list) or not 1<=len(regions)<=100 or any(not isinstance(r,list) or len(r)!=4 or any(type(v) not in (float,int) or not math.isfinite(v) or abs(v)>100000 for v in r) for r in regions):
            raise ValueError("Invalid bounded native quotation regions")
    if kind=="pdf_region":
        fields.add("rectangle");r=op.get("rectangle")
        if not isinstance(r,list) or len(r)!=4 or any(type(x) not in (float,int) or not math.isfinite(x) or abs(x)>100000 for x in r):
            raise ValueError("Invalid bounded PDF region")
    if set(op)!=fields:raise ValueError("Unexpected review operation arguments")


def _write_pixels(work,image):
    if image.mode!="RGB" or not 0<image.width*image.height<=MAX_RASTER_PIXELS:raise ValueError("Invalid review pixel dimensions")
    raw=image.tobytes()
    if len(raw)!=3*image.width*image.height:raise ValueError("Invalid RGB pixel payload")
    (work/"pixels.rgb").write_bytes(raw)
    return {"width":image.width,"height":image.height,"bytes":len(raw),"sha256":hashlib.sha256(raw).hexdigest()}


def _pdf_render(path,op):
    page_no=op["page"];backend=op["backend"];zoom=op["zoom"]
    if backend=="pdfium":
        if op["review"]:
            # Same existing high-resolution measurement preview.
            import pypdfium2
            from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count,checked_preview_scale
            check_source_size(path)
            with pypdfium2.PdfDocument(str(path)) as doc:
                count=check_page_count(len(doc))
                if page_no>count:raise IndexError(f"Page {page_no} unavailable; exact archived PDF has {count} pages")
                p=doc[page_no-1]
                try:
                    w,h=p.get_size()
                    bitmap=p.render(scale=checked_preview_scale(w,h,1620,1380,4))
                    try:
                        crop=list(p.get_bbox())
                        frame={"page_box":[0,0,crop[2]-crop[0],crop[3]-crop[1]],"rotation_degrees":p.get_rotation(),"crop_pdf_space":crop} if op["with_frame"] else None
                        return bitmap.to_pil().convert("RGB").copy(),count,frame
                    finally:bitmap.close()
                finally:p.close()
        from src.infra.adapters.pdfium_page_reader import render_reference_preview
        image,count=render_reference_preview(path,page_no)
        return image,count,None
    import fitz
    from PIL import Image
    from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count,checked_preview_scale
    check_source_size(path)
    with fitz.open(str(path),filetype="pdf") as doc:
        count=check_page_count(len(doc))
        if page_no>count:raise IndexError(f"Page {page_no} unavailable; exact archived PDF has {count} pages")
        page=doc[page_no-1]
        scale=checked_preview_scale(page.rect.width,page.rect.height,540*zoom,460*zoom,2.0*zoom)
        pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False)
        image=Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
        frame=None
        if op["with_frame"]:
            r=page.rect*page.derotation_matrix
            frame={"page_box":[0,0,r.width,r.height],"rotation_degrees":page.rotation}
        return image,count,frame


def _raster_frame(path,page):
    from PIL import Image
    from src.engine.extractors import image_source_evidence
    from src.engine.extractors.image_extractor import _ocr_canvas
    with Image.open(path) as original:
        total=getattr(original,"n_frames",1)
        if page>total:raise ValueError("Exact source frame missing.")
        original.seek(page-1)
        receipt=image_source_evidence.before_decode(original,original.format,page,image_source_evidence.container_metadata(path,original.format))
        w,h=receipt["authored_size_px"]
        if w*h>MAX_RASTER_PIXELS:raise ValueError("Source exceeds bounded full-frame review; use tiled original review.")
        frame=image_source_evidence.source_pixels(original,receipt)
        rgb,canvas=_ocr_canvas(frame)
        return rgb,{"count":total,"raster_source_receipt":receipt,"ocr_canvas_receipt":canvas}


def _native_text_set(path,op):
    from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count
    check_source_size(path);pages=[];chars=lines=0
    mode=op["mode"];selected=op["pages"]
    def keep(i,text):
        nonlocal chars,lines
        if mode=="bid":text=text.replace("\r\n","\n").strip()
        chars+=len(text);lines+=len(text.splitlines())
        if chars>(300000 if mode=="revision" else 2_000_000) or mode=="revision" and lines>1500:
            raise ValueError("Native comparison exceeds bounded line/text limit; no truncated register.")
        pages.append({"page_no":i,"text":text})
    if op["backend"]=="pdfium":
        import pypdfium2
        with pypdfium2.PdfDocument(str(path)) as doc:
            count=check_page_count(len(doc))
            for i in selected if selected is not None else range(1,count+1):
                if i>count:raise ValueError("Exact native page unavailable.")
                p=doc[i-1]
                try:
                    tp=p.get_textpage()
                    try:
                        if tp.count_chars()>150000:raise ValueError("Native page text budget exceeded.")
                        keep(i,tp.get_text_range())
                    finally:tp.close()
                finally:p.close()
    else:
        import fitz
        with fitz.open(str(path)) as doc:
            count=check_page_count(len(doc))
            for i in range(1,count+1):keep(i,doc[i-1].get_text("text"))
    return {"count":count,"pages":pages}


def review_source(route,path,context):
    op=context["operation"];kind=op["kind"];page=op.get("page");sha=context["source_sha256"];work=context["operation_workspace"]
    payload={};image=None
    try:
        if kind=="pdf_render":
            image,count,frame=_pdf_render(path,op)
            payload={"count":count,"frame":frame}
        elif kind=="raster_frame":
            image,payload=_raster_frame(path,page)
        elif kind=="raster_primary_ocr":
            import sys
            from src.engine.extractors import local_ocr
            if getattr(sys,"frozen",False):raise ValueError("Installed embedded raster review worker not qualified")
            image,payload=_raster_frame(path,page)
            raw=payload["raster_source_receipt"]
            if payload["count"]!=1 or raw["format"] not in ("PNG","JPEG"):raise ValueError("Only single-frame native PNG/JPEG selected review is qualified")
            token=local_ocr._worker_languages.set(local_ocr.validate_languages(op["language"]))
            try:
                text,regions=local_ocr.recognize_evidence(image,op["language"])
            except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
                text="";regions={"status":"REGIONS_UNAVAILABLE","coordinate_space":"rendered_image_pixels_top_left","width":image.width,"height":image.height,"words":[],"reason":str(exc)[:200]}
            finally:local_ocr._worker_languages.reset(token)
            rgb_sha=hashlib.sha256(image.tobytes()).hexdigest()
            payload.update(source_sha256=sha,page=page,language=op["language"],text=text,ocr_regions=regions,
                review_rgb_sha256=rgb_sha,can_govern_truth=False,visible_text_complete=False)
            image.close();image=None
        elif kind=="raster_independent_ocr":
            import sys
            from pathlib import Path
            from importlib.metadata import distribution
            from src.engine.extractors.rapid_ocr_worker import extract
            if getattr(sys,"frozen",False):raise ValueError("Independent OCR installed runtime not qualified.")
            image,payload=_raster_frame(path,page)
            frame=Path(work)/"independent-source.png"
            try:
                image.save(frame,format="PNG")
                assets=Path(distribution("rapidocr").locate_file("rapidocr/models"))
                candidate=extract(frame,assets)
                rgb_sha=hashlib.sha256(image.tobytes()).hexdigest()
                if candidate.get("rgb_pixel_sha256")!=rgb_sha:raise ValueError("Independent OCR canvas identity changed.")
                payload["review_rgb_sha256"]=rgb_sha
                candidate["execution"]="EXISTING_SOURCE_READER_CHILD_DIRECT"
                payload.update(source_sha256=sha,page=page,candidate=candidate,can_govern_truth=False)
            finally:frame.unlink(missing_ok=True)
            image.close();image=None
        elif kind=="pdf_written":
            from src.engine.extractors.pdf_written_observation import read_pdfium_written_page,read_archived_written_page
            reader=read_pdfium_written_page if op["backend"]=="pdfium" else read_archived_written_page
            payload=reader(path,sha,page)
        elif kind=="pdf_region":
            from src.engine.extractors.pdf_stroke_region import read_archived_stroke_region
            payload=read_archived_stroke_region(path,sha,page,op["rectangle"])
        elif kind=="pdf_scale":
            from src.application.services.pdf_scale_policy import scan_native_scale_policy
            payload=scan_native_scale_policy(path,sha,page,backend=op["backend"])
        elif kind in ("pdf_vector_manifest","pdf_source_manifests"):
            from src.application.services.pdfium_measurement_evidence import recapture_vector_manifest
            payload=recapture_vector_manifest(path,sha,page,include_text=kind=="pdf_source_manifests")
        elif kind=="pdf_measurement_frame":
            from src.application.services.pdfium_measurement_evidence import native_measurement_frame
            payload=native_measurement_frame(path,sha,page)
        elif kind=="pdf_native_text_set":
            payload=_native_text_set(path,op)
        elif kind=="pdf_tagged_native_cell_text":
            from src.application.services.pdf_tagged_cell_text_review import protected_mapping
            payload=protected_mapping(path,sha,page,op["mcids"])
        elif kind in ("pdf_native_page_characters","pdf_render_command_manifest"):
            from types import SimpleNamespace
            import pypdfium2
            from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count
            from src.engine.extractors.pdfium_text_evidence import capture_page_text,MAX_PAGE_BYTES
            check_source_size(path)
            doc=pypdfium2.PdfDocument(str(path))
            try:
                if page>check_page_count(len(doc)):raise IndexError("Exact source page unavailable")
                pg=doc[page-1]
                try:
                    m,rows,_=capture_page_text(SimpleNamespace(_page=pg,rotation=pg.get_rotation()),sha,page,"query-reinspection",0,MAX_PAGE_BYTES if kind=="pdf_render_command_manifest" else 2*1024*1024)
                    if kind=="pdf_render_command_manifest":
                        payload={"manifest":m,"can_govern_truth":False}
                    else:payload={"manifest":m,"chunks":[r["data"]["raw"] for r in rows],"can_govern_truth":False}
                finally:pg.close()
            finally:doc.close()
        elif kind=="pdf_embedded_font_candidates":
            # Use incumbent authored operand capture, never a new font decoder.
            from pypdf import PdfReader
            from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count
            from src.engine.extractors.pdf_source_text_operands import capture_page_operands,MAX_PAGE_BYTES
            from src.engine.extractors.pdf_tagged_table_source import capture_document,requested_marks
            from src.engine.extractors.pdf_optional_content_source import capture_document as capture_layers,group_refs
            from src.application.services.pdf_authored_text_review import embedded_cmap_candidates
            check_source_size(path)
            reader=PdfReader(str(path))
            if page>check_page_count(len(reader.pages)):raise IndexError("Exact source page unavailable")
            marks=requested_marks(capture_document(reader,sha,"reinspect"))
            layers=group_refs(capture_layers(reader,sha,"reinspect"))
            manifest,rows,_=capture_page_operands(reader.pages[page-1],sha,page,"reinspect",0,MAX_PAGE_BYTES,marks.get(page),layers)
            result=embedded_cmap_candidates({"status":manifest["status"],"records":[q for r in rows for q in r["data"]["raw"]["records"]]})
            payload={"source_sha":sha,"page_no":page,"candidate":result,"operand_chunk_sha256":manifest.get("chunk_set_sha256")}
        elif kind=="pdf_sheet_ocr":
            from src.engine.extractors.pdf_sheet_ocr import read_sheet
            payload=read_sheet(path,sha,op)
        elif kind=="pdf_ruled_table":
            from src.engine.extractors.pdf_ruled_table import read_table
            payload=read_table(path,sha,op)
        elif kind=="pdf_visual_region":
            from src.engine.extractors.pdf_visual_region import read_region
            payload,image=read_region(path,sha,op)
        elif kind=="pdf_quote_crop":
            from src.application.services.pdfium_raw_text_review import native_quote_crop
            image=native_quote_crop(path,page,op["regions"])
        elif kind=="ifc_space_profile_inventory":
            import sys
            if getattr(sys,"frozen",False):raise ValueError("Installed dedicated IFC space profile source worker not qualified.")
            import ifcopenshell
            from src.engine.extractors.ifc_space_profile_source import capture
            if ifcopenshell.version!="0.8.5":raise ValueError("Pinned IFC source reader version differs.")
            payload=capture(path,ifcopenshell.open(str(path)))
            payload["source_sha256"]=sha
        elif kind=="ifc_distribution_inventory":
            import sys
            if getattr(sys,"frozen",False):raise ValueError("Installed dedicated IFC distribution review worker not qualified.")
            import ifcopenshell
            from src.engine.extractors.ifc_distribution_source import capture
            if ifcopenshell.version!="0.8.5":raise ValueError("Pinned IFC source reader version differs.")
            model=ifcopenshell.open(str(path))
            payload=capture(path,model)
            payload["source_sha256"]=sha
        elif kind=="ifc_material_assignment_inventory":
            import sys
            if getattr(sys,"frozen",False):raise ValueError("Installed dedicated IFC material review worker not qualified.")
            import ifcopenshell
            from src.engine.extractors.ifc_material_assignment_source import capture
            if ifcopenshell.version!="0.8.5":raise ValueError("Pinned IFC source reader version differs.")
            payload=capture(path,ifcopenshell.open(str(path)))
            payload["source_sha256"]=sha
        elif kind=="ifc_component_types":
            import ifcopenshell
            from src.engine.extractors.ifc_extractor import capture_component_types
            model=ifcopenshell.open(str(path))
            rows=capture_component_types(path,model,op["entity_class"])
            payload={"source_sha256":sha,"entity_class":op["entity_class"],"rows":rows,"status":"NATIVE_COMPONENT_TYPE_REVIEW_ONLY","can_govern_truth":False}
        elif kind=="rvt_materials":
            from src.engine.extractors.rvt_derivative_material_evidence import capture_associations
            payload={"rows":capture_associations(path,set(),op["limit"])}
        elif kind=="doc_fields":
            from src.engine.extractors.legacy_doc_fields import source_fields
            payload=source_fields(path,sha)
        elif kind=="cad_rectangle":
            from src.application.services.engineering_boq_workflow import read_native_rectangle
            unit,w,h,area,points=read_native_rectangle(path,op["item"],op["handle"])
            payload={"unit":unit[0],"factor":str(unit[1]),"width":str(w) if w is not None else None,
                "height":str(h) if h is not None else None,"area":str(area),"vertices":points}
        elif kind=="cad_note":
            from src.application.services.drawing_note_review import read_cad_note_source
            payload=read_cad_note_source(path,op["handle"])
        elif kind in ("cad_inventory","cad_layer"):
            from src.application.services.cad_parallel_review import native_cad_inventory
            payload=native_cad_inventory(path,op)
        elif kind=="office_picture_custody":
            from src.engine.extractors.document_preflight import validate_office_package
            from src.engine.extractors.office_picture_source import capture
            validate_office_package(path);r,rows=capture(path,sha);payload={"receipt":r,"records":rows,"can_govern_truth":False}
        elif kind=="workbook_native_definition_inventory":
            from src.engine.extractors.document_preflight import validate_office_package
            from src.engine.extractors.workbook_native_definitions import capture
            validate_office_package(path);r,rows=capture(path,sha);payload={"receipt":r,"records":rows,"can_govern_truth":False}
        elif kind=="workbook_cells":
            from src.application.services.workbook_cell_evidence import read_selected_source_cells
            payload=read_selected_source_cells(path,op["sheet"],op["addresses"])
        elif kind in ("workbook_preflight","workbook_sheets","workbook_rows"):
            from src.application.services.engineering_boq_workflow import read_workbook_source
            payload=read_workbook_source(path,kind,op.get("sheet"),op.get("columns"))
        elif kind=="pdf_reference_text":
            from src.reference_service.native_reference_pages import _native_page_text
            payload={"text":_native_page_text(path,page,backend=op.get("backend","pdfium"))}
        elif kind=="pdf_words":
            import fitz
            from src.engine.extractors.pdf_written_anchor import MAX_WORDS,scaling_restriction
            from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count
            check_source_size(path)
            with fitz.open(str(path),filetype="pdf") as doc:
                if page>check_page_count(len(doc)):raise IndexError("Exact source page unavailable")
                words=doc[page-1].get_text("words")
            if len(words)>MAX_WORDS:raise ValueError("ARCHIVED_SCALE_NOTICE_UNVERIFIED")
            payload={"scaling_restriction":scaling_restriction(words)}
        else:raise ValueError("Unknown source-review operation")
        pixels=_write_pixels(work,image) if image is not None else None
        return ExtractionResult(records=[{"type":"document_review_result","data":{"source_sha256":sha,"operation":op,"payload":payload,"pixels":pixels}}],
                                metadata={"operation_status":"OK"})
    except IndexError as exc:
        return ExtractionResult(records=[],metadata={"operation_status":"PAGE_UNAVAILABLE"},diagnostics=[str(exc)],success=False)
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,ImportError) as exc:
        return ExtractionResult(records=[],metadata={"operation_status":"HOLD"},diagnostics=[str(exc)[:300]],success=False)
    finally:
        if image is not None:image.close()
