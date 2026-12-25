"""Source-level actual subprocess, receipt tamper and Windows launch contract."""
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch
import pytest
from src.infra.services.document_reader_process import execute_reader,_launch_source,_load_receipt
from src.workers.document_reader_worker import encode,SCHEMA
from src.infra.services.document_reader_runtime import build_manifest,_stage,MANIFEST

def ctx(p):
    return {"doc_id":"d","file_version_id":"v","run_id":"r","source_sha256":hashlib.sha256(p.read_bytes()).hexdigest()}

def test_real_worker_returns_exact_literal_and_only_allowed_context(tmp_path):
    from src.engine.extractors.text_extractor import TextExtractor
    p=tmp_path/"A.txt";p.write_text("Arabic note: اختبار\nDoor width 900 mm")
    expected=TextExtractor().extract(str(p),ctx(p))
    result=execute_reader("text",p,{**ctx(p),"db_root":str(tmp_path/"private"),"unrelated_secret":"never sent"})
    assert result.success and result.metadata["document_reader_process_boundary"]=="DEVELOPMENT_PROCESS_ONLY"
    # Normalized source provenance already carries original hash; compare the
    # entire actual record payload except temporary parser path and metadata.
    assert result.records[0]["data"]["text_content"]==expected.records[0]["data"]["text_content"]
    assert result.records[1]["data"]==expected.records[1]["data"]
    assert "never sent" not in str(result) and "private" not in str(result)
    assert hashlib.sha256(p.read_bytes()).hexdigest()==ctx(p)["source_sha256"]

def test_real_timeout_kills_worker_and_leaves_original(tmp_path):
    p=tmp_path/"A.txt";p.write_text("untouched")
    before=p.read_bytes()
    with pytest.raises(ValueError,match="timed out"):
        execute_reader("text",p,ctx(p),timeout=.0001)
    assert p.read_bytes()==before

def test_actual_failed_worker_exits_without_fallback(tmp_path):
    work=tmp_path/"work";work.mkdir()
    (work/"request.json").write_text("{}")
    with pytest.raises(ValueError,match="process failed"):_launch_source(work,timeout=10)
    assert not (work/"manifest.json").exists()

@pytest.mark.parametrize("variant",["foreign_record","offset_digest","missing_manifest","duplicate_key","input_replaced"])
def test_parent_rejects_worker_receipt_and_source_tampering(tmp_path,monkeypatch,variant):
    p=tmp_path/"Original.txt";p.write_text("literal evidence");before=p.read_bytes()
    def fake(work,timeout):
        req=json.loads((work/"request.json").read_bytes())
        assert set(req["context"])=={"doc_id","file_version_id","run_id","source_sha256"}
        if variant=="missing_manifest":return
        rec={"type":"p6_project" if variant=="foreign_record" else "pdf_page","data":{"page_no":1,"text_content":"literal"}}
        raw=encode(rec)+b"\n"
        (work/"records.ndjson").write_bytes(raw)
        receipt={"schema":SCHEMA,"nonce":req["nonce"],"route":req["route"],"source_sha256":req["context"]["source_sha256"],
                 "success":True,"metadata":{},"diagnostics":[],"record_count":1,"record_bytes":len(raw),
                 "record_sha256":"0"*64 if variant=="offset_digest" else hashlib.sha256(raw).hexdigest()}
        if variant=="duplicate_key":
            (work/"manifest.json").write_bytes(encode(receipt)[:-1]+b',"success":false}')
        else:(work/"manifest.json").write_bytes(encode(receipt))
        if variant=="input_replaced":(work/"input"/req["source_name"]).write_text("changed")
    monkeypatch.setattr("src.infra.services.document_reader_process._launch_source",fake)
    with pytest.raises((ValueError,OSError)):execute_reader("text",p,ctx(p))
    assert p.read_bytes()==before

def test_runtime_manifest_excludes_unlisted_state_and_detects_tampered_install(tmp_path):
    root=tmp_path/"install";root.mkdir();(root/"_internal").mkdir()
    (root/"SerapeumAI.exe").write_bytes(b"fixture executable")
    (root/"_internal"/"module.pyd").write_bytes(b"trusted runtime")
    manifest=build_manifest(root)
    assert {x["path"] for x in manifest["entries"]}=={"SerapeumAI.exe","_internal/module.pyd"}
    # State created after installation is not part of the frozen manifest.
    state=root/"_internal"/".serapeum";state.mkdir();(state/"global.sqlite3").write_bytes(b"private")
    dest=tmp_path/"staged";dest.mkdir();_stage(root,dest)
    assert not (dest/"_internal"/".serapeum").exists()
    assert (dest/"_internal"/"module.pyd").read_bytes()==b"trusted runtime"
    (root/"_internal"/"module.pyd").write_bytes(b"changed runtime")
    other=tmp_path/"staged2";other.mkdir()
    with pytest.raises(ValueError,match="mismatch"):_stage(root,other)

def test_build_manifest_refuses_private_state(tmp_path):
    (tmp_path/"SerapeumAI.exe").write_bytes(b"fixture")
    (tmp_path/"_internal"/".serapeum").mkdir(parents=True)
    (tmp_path/"_internal"/".serapeum"/"global.sqlite3").write_bytes(b"private")
    with pytest.raises(ValueError,match="Unexpected private") :build_manifest(tmp_path)

def test_windows_document_launch_reuses_existing_isolation_contract(tmp_path,monkeypatch):
    from src.infra.services import windows_dwg_isolation as win
    work=tmp_path/"document-read-fixture"/"work";work.mkdir(parents=True);(work/"request.json").write_text("{}")
    shared=tmp_path/"staged";runtime=shared/"runtime";runtime.mkdir(parents=True);exe=runtime/"SerapeumAI.exe";exe.touch()
    monkeypatch.setattr("src.infra.services.document_reader_runtime.staged_runtime",lambda *a:(shared,runtime,exe))
    calls=[]
    monkeypatch.setattr(win,"_launch",lambda *args,**kw:calls.append((args,kw)))
    win.run_document(exe,runtime/"_internal",work,timeout_seconds=17)
    assert len(calls)==1
    args,kw=calls[0]
    assert args[4]==["--document-reader-worker",str(work)] and args[5:]==(17,2048)
    assert kw["shared_runtime_root"]==shared
    # Source contract only; no false claim of an actual Windows token.

def test_image_worker_preserves_explicit_missing_language_without_fallback(tmp_path,monkeypatch):
    from PIL import Image
    from src.engine.extractors import local_ocr
    p=tmp_path/"literal.png";Image.new("RGB",(20,20),"white").save(p)
    monkeypatch.setattr(local_ocr,"requested_languages",lambda:"serapeum_missing_language")
    r=execute_reader("image",p,ctx(p))
    assert r.success and r.metadata["partial"]
    assert r.metadata["ocr_languages"]=="serapeum_missing_language"
    meta=r.records[0]["data"]["metadata"]
    assert meta["evidence_quality"]=="OCR_REQUIRED" and meta["ocr_languages"]=="serapeum_missing_language"
    assert not r.records[0]["data"]["text_content"] and r.metadata["ocr_holds"]
    assert meta["raster_source_receipt"]["status"]=="DECODED_SOURCE_COORDINATE_RECEIPT"

def test_image_worker_rejects_invalid_language_before_execution(tmp_path,monkeypatch):
    from PIL import Image
    from src.engine.extractors import local_ocr
    p=tmp_path/"image.png";Image.new("RGB",(20,20),"white").save(p)
    monkeypatch.setattr(local_ocr,"requested_languages",lambda:"eng;--config")
    with pytest.raises(ValueError,match="Invalid OCR language"):execute_reader("image",p,ctx(p))

def test_pinned_ocr_runtime_stages_only_approved_files_and_rejects_tampering(tmp_path,monkeypatch):
    from src.infra.services import document_reader_runtime as rt
    repo=Path(__file__).resolve().parents[2]
    original=json.loads((repo/"docs/internal/SERAPEUMAI_OCR_556_NATIVE_EVIDENCE.json").read_text())
    assert len(original["native_files"])==54
    assert all(rt.OCR_PINS[k]==v["sha256"] for k,v in original["native_files"].items())
    assert set(rt.OCR_PINS)==set(original["native_files"])|{"tessdata/eng.traineddata","tessdata/ara.traineddata"}
    install=tmp_path/"install";ocr=install/"optional_tools"/"tesseract";(ocr/"tessdata").mkdir(parents=True)
    (ocr/"tesseract.exe").write_bytes(b"fixture OCR");(ocr/"tessdata"/"eng.traineddata").write_bytes(b"fixture data")
    (ocr/"private.sqlite").write_bytes(b"private")
    monkeypatch.setattr(rt,"OCR_PINS",{k:rt.sha(ocr/k) for k in ("tesseract.exe","tessdata/eng.traineddata")})
    dest=tmp_path/"runtime";dest.mkdir()
    rt._stage_ocr(install,dest)
    assert {p.relative_to(dest/"optional_tools"/"tesseract").as_posix() for p in (dest/"optional_tools"/"tesseract").rglob("*") if p.is_file()}==set(rt.OCR_PINS)
    (ocr/"tesseract.exe").write_bytes(b"tampered")
    dest2=tmp_path/"runtime2";dest2.mkdir()
    with pytest.raises(ValueError,match="digest mismatch"):rt._stage_ocr(install,dest2)
    assert not (dest2/"optional_tools"/"tesseract-staging").exists()

def test_windows_image_worker_only_allows_one_bounded_ocr_child(tmp_path,monkeypatch):
    from src.infra.services import windows_dwg_isolation as win
    work=tmp_path/"document-read-fixture"/"work";work.mkdir(parents=True);(work/"request.json").write_text("{}")
    shared=tmp_path/"staged";runtime=shared/"runtime";runtime.mkdir(parents=True);exe=runtime/"SerapeumAI.exe";exe.touch()
    staged=[];calls=[]
    def stage(*a,**kw):staged.append(kw);return shared,runtime,exe
    monkeypatch.setattr("src.infra.services.document_reader_runtime.staged_runtime",stage)
    monkeypatch.setattr(win,"_launch",lambda *args,**kw:calls.append((args,kw)))
    win.run_document(exe,runtime/"_internal",work,ocr=True)
    assert staged==[{"ocr":True}]
    assert calls[0][1]["active_process_limit"]==2 and calls[0][0][-1]==2048

@pytest.mark.parametrize("variant",["foreign_source","wrong_archive_path","changed_derivative_bytes","missing_archive","bad_page"])
def test_pdf_worker_rejects_untrusted_derivative_before_parent_archive(tmp_path,monkeypatch,variant):
    from src.tests.test_pdf_embedded_3d import make_pdf
    from src.infra.services import document_reader_process as proc
    p=tmp_path/"model.pdf";make_pdf(p);parent=tmp_path/"private";parent.mkdir()
    original=p.read_bytes();launch=proc._launch_source
    def tamper(work,timeout):
        launch(work,timeout)
        manifest_path=work/"manifest.json";m=json.loads(manifest_path.read_bytes());r=m["metadata"]["pdf_embedded_3d_receipts"][0]
        assert r["status"]=="RAW_STREAM_ARCHIVED"
        archive=work/"derivatives"/r["stream_archive_relpath"]
        if variant=="foreign_source":r["source_sha256"]="0"*64
        elif variant=="wrong_archive_path":r["stream_archive_relpath"]="../../outside"
        elif variant=="changed_derivative_bytes":archive.write_bytes(b"PRC tampered")
        elif variant=="missing_archive":archive.unlink()
        elif variant=="bad_page":r["page"]=999
        manifest_path.write_bytes(encode(m))
    monkeypatch.setattr(proc,"_launch_source",tamper)
    with pytest.raises((ValueError,OSError)):execute_reader("pdf",p,{**ctx(p),"db_root":parent})
    assert p.read_bytes()==original and not (parent/"originals").exists()

def test_actual_pdf_source_worker_preserves_selected_backend_layers_and_raw_archive(tmp_path,monkeypatch):
    from src.tests.test_pdf_embedded_3d import make_pdf
    from src.infra.persistence.original_archive import resolve_archive
    p=tmp_path/"actual-model.pdf";make_pdf(p);parent=tmp_path/"archive";parent.mkdir()
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    result=execute_reader("pdf",p,{**ctx(p),"db_root":parent})
    assert result.success and result.metadata["document_reader_process_boundary"]=="DEVELOPMENT_PROCESS_ONLY"
    assert result.metadata["pdf_page_backend"]=="pdfium" and result.metadata["partial"]
    receipt=result.metadata["pdf_embedded_3d_receipts"][0]
    assert receipt["source_sha256"]==ctx(p)["source_sha256"] and receipt["status"]=="RAW_STREAM_ARCHIVED"
    assert resolve_archive(parent,receipt["stream_sha256"],receipt["stream_archive_relpath"]).read_bytes()==b"PRC synthetic stream, test-only"
    assert not any(r["type"]=="native_reader_record" and r["data"]["record_type"].startswith("pdf_3d_") for r in result.records)

def test_scanned_pdf_worker_keeps_required_language_hold(tmp_path,monkeypatch):
    from PIL import Image,ImageDraw
    from src.engine.extractors import local_ocr
    p=tmp_path/"scan.pdf";im=Image.new("RGB",(500,200),"white");ImageDraw.Draw(im).text((30,30),"SHEET 01  900 mm",fill="black");im.save(p,"PDF")
    monkeypatch.setattr(local_ocr,"requested_languages",lambda:"serapeum_missing_language")
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    result=execute_reader("pdf",p,ctx(p))
    assert result.success and result.metadata["partial"] and result.metadata["ocr_holds"]
    page=next(r["data"] for r in result.records if r["type"]=="pdf_page")
    meta=json.loads(page["metadata"])
    assert meta["ocr_languages"]=="serapeum_missing_language" and meta["evidence_quality"]=="OCR_REQUIRED"
    assert not page["text_content"]

def test_review_raw_pixels_and_written_source_are_exact(tmp_path):
    from src.tests.test_pdf_written_anchor import sample
    from src.infra.services.document_reader_process import execute_document_review
    from src.infra.adapters.pdfium_page_reader import render_reference_preview
    from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
    p,_=sample(tmp_path);sha=ctx(p)["source_sha256"]
    payload,pixels,raw=execute_document_review(p,sha,{"kind":"pdf_render","page":1,"backend":"pdfium","zoom":1,"with_frame":False,"review":False})
    expected,n=render_reference_preview(p,1)
    assert payload["count"]==n and (pixels["width"],pixels["height"])==expected.size and raw==expected.tobytes()
    written,_,_=execute_document_review(p,sha,{"kind":"pdf_written","page":1,"backend":"pdfium"})
    assert written==json.loads(json.dumps(read_pdfium_written_page(p,sha,1)))

@pytest.mark.parametrize("variant",["pixel_bytes","operation_identity","pixel_dimensions","extra_argument"])
def test_review_rejects_tampered_pixels_or_operation(tmp_path,monkeypatch,variant):
    from src.tests.test_pdf_written_anchor import sample
    from src.infra.services import document_reader_process as proc
    p,_=sample(tmp_path);sha=ctx(p)["source_sha256"]
    op={"kind":"pdf_render","page":1,"backend":"pdfium","zoom":1,"with_frame":False,"review":False}
    launch=proc._launch_source
    def tamper(work,timeout):
        launch(work,timeout)
        if variant=="pixel_bytes":
            path=work/"pixels.rgb";data=bytearray(path.read_bytes());data[0]^=1;path.write_bytes(data);return
        path=work/"records.ndjson";obj=json.loads(path.read_bytes())
        if variant=="operation_identity":obj["data"]["operation"]["page"]=2
        else:obj["data"]["pixels"]["width"]=99999
        raw=encode(obj)+b"\n";path.write_bytes(raw)
        mp=work/"manifest.json";m=json.loads(mp.read_bytes());m.update(record_bytes=len(raw),record_sha256=hashlib.sha256(raw).hexdigest());mp.write_bytes(encode(m))
    monkeypatch.setattr(proc,"_launch_source",tamper)
    if variant=="extra_argument":op["command"]="unapproved"
    with pytest.raises(ValueError):proc.execute_document_review(p,sha,op)
    assert ctx(p)["source_sha256"]==sha

def test_review_cache_rechecks_live_hash_and_copies_receipts(tmp_path,monkeypatch):
    from src.tests.test_pdf_written_anchor import sample
    from src.infra.services import document_reader_process as proc
    p,_=sample(tmp_path);sha=ctx(p)["source_sha256"];op={"kind":"pdf_scale","page":1,"backend":"pdfium"}
    payload,_,_=proc.execute_document_review(p,sha,op);assert payload["status"]=="CHECKED"
    payload["status"]="tampered"
    def fail(*args,**kw):raise AssertionError("Duplicate worker launch")
    monkeypatch.setattr(proc,"_launch_source",fail)
    cached,_,_=proc.execute_document_review(p,sha,op);assert cached["status"]=="CHECKED"
    p.write_bytes(b"changed")
    with pytest.raises(ValueError,match="identity differs"):proc.execute_document_review(p,sha,op)

@pytest.mark.parametrize("kind",["pdf_native_text_set","workbook_cells","cad_rectangle"])
def test_engineering_review_rejects_forged_source_result(tmp_path,monkeypatch,kind):
    from src.infra.services import document_reader_process as proc
    if kind=="pdf_native_text_set":
        from src.tests.test_pdf_written_anchor import sample
        p,_=sample(tmp_path)
        op={"kind":kind,"page":1,"backend":"pdfium","pages":None,"mode":"revision"};suffix=".pdf"
    elif kind=="workbook_cells":
        from openpyxl import Workbook
        p=tmp_path/"cells.xlsx";wb=Workbook();wb.active["A1"]=12;wb.save(p)
        op={"kind":kind,"sheet":"Sheet","addresses":["A1"]};suffix=".xlsx"
    else:
        import ezdxf
        p=tmp_path/"shape.dxf";d=ezdxf.new();d.header["$INSUNITS"]=6;d.layers.new("ITEM")
        line=d.modelspace().add_lwpolyline([(0,0),(2,0),(2,3),(0,3)],close=True,dxfattribs={"layer":"ITEM"});d.saveas(p)
        op={"kind":kind,"item":"ITEM","handle":line.dxf.handle};suffix=".dxf"
    launch=proc._launch_source
    def tamper(work,timeout):
        launch(work,timeout)
        path=work/"records.ndjson";obj=json.loads(path.read_bytes());payload=obj["data"]["payload"]
        if kind=="pdf_native_text_set":payload["pages"][0]["page_no"]=2
        elif kind=="workbook_cells":payload["cells"]["B1"]=payload["cells"].pop("A1")
        else:payload["area"]="7"
        raw=encode(obj)+b"\n";path.write_bytes(raw)
        mp=work/"manifest.json";m=json.loads(mp.read_bytes());m.update(record_bytes=len(raw),record_sha256=hashlib.sha256(raw).hexdigest());mp.write_bytes(encode(m))
    monkeypatch.setattr(proc,"_launch_source",tamper)
    before=p.read_bytes()
    with pytest.raises(ValueError):
        if kind=="cad_rectangle":
            from src.application.services.engineering_boq_workflow import _rectangle
            _rectangle(p,op["item"],op["handle"])
        else:proc.execute_document_review(p,ctx(p)["source_sha256"],op,suffix=suffix)
    assert p.read_bytes()==before

def test_boq_native_review_does_not_reject_unrelated_date_column(tmp_path):
    from datetime import datetime
    from openpyxl import Workbook
    from src.application.services.engineering_boq_workflow import _boq
    from decimal import Decimal
    p=tmp_path/"boq.xlsx";wb=Workbook();ws=wb.active
    ws.append(["Item","Description","Unit","Quantity","Issue date"])
    ws.append(["A","Native item","m2",12,datetime(2026,12,1)])
    wb.save(p)
    assert _boq(p,"Sheet","A")[:3]==("Native item","m2",Decimal(12))
