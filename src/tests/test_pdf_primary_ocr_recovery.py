"""Actual isolated local OCR recovery after parent discards a worker result."""
from pathlib import Path
import shutil
import json
import pytest
from PIL import Image,ImageDraw,ImageFont
from src.infra.services.document_reader_process import execute_reader
from src.engine.extractors.pdf_primary_ocr_recovery import discard_committed,validate
from src.tests.test_document_reader_process import ctx

def _fixture(tmp_path):
    image=Image.new("RGB",(1100,420),"white")
    font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",64)
    ImageDraw.Draw(image).text((40,100),"ROOM 875",font=font,fill="black")
    p=tmp_path/"scan.pdf";image.save(p,"PDF",resolution=150)
    return p

def _page(result):
    data=next(r["data"] for r in result.records if r["type"]=="pdf_page")
    return data["text_content"],json.loads(data["metadata"])["ocr_regions"]

def test_actual_ocr_primary_receipt_survives_discarded_parent_result(tmp_path,monkeypatch):
    tessdata=Path("/usr/share/tesseract-ocr/5/tessdata")
    if not shutil.which("tesseract") or not (tessdata/"eng.traineddata").is_file():pytest.skip("Exact local English OCR fixture unavailable")
    monkeypatch.setenv("TESSDATA_PREFIX",str(tessdata))
    monkeypatch.setattr("src.engine.extractors.local_ocr.requested_languages",lambda:"eng")
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    p=_fixture(tmp_path);root=tmp_path/"db";root.mkdir();context={**ctx(p),"db_root":str(root)}
    from src.infra.services import document_reader_process as proc
    # An application-local auth secret survives projects; inject an isolated
    # installation credential in this fixture, never use a real owner's key.
    monkeypatch.setattr("src.engine.extractors.pdf_primary_ocr_recovery._local_secret",lambda root:b"test fixture only: 32 byte key!!")
    original=proc._load_receipt
    observed={}
    def interrupt(work,req,record_spool=None):
        result=original(work,req,record_spool)
        observed["baseline"]=_page(result)
        assert "ROOM 875" in observed["baseline"][0]
        raise ValueError("Injected interruption before parent persistence")
    monkeypatch.setattr(proc,"_load_receipt",interrupt)
    with pytest.raises(ValueError,match="Injected interruption"):
        execute_reader("pdf",p,context)
    receipt=root/"cache"/"pdf-primary-ocr"/context["source_sha256"]/"0001.json"
    assert receipt.is_file()
    old=json.loads(receipt.read_text())["receipt"]
    assert validate(old,context["source_sha256"],"pdfium","eng",1)["text"].strip()=="ROOM 875"
    monkeypatch.setattr(proc,"_load_receipt",original)
    retry=execute_reader("pdf",p,{**context,"run_id":"retry"})
    assert retry.success
    text,regions=_page(retry)
    marker=regions.pop("primary_ocr_recovery")
    assert marker=={"status":"REUSED_EXACT_PRIMARY_OCR_CANDIDATE","body_sha256":old["body_sha256"],"can_govern_truth":False}
    assert (text,regions)==observed["baseline"]
    # Tampered persistent receipt is not used, and a fresh OCR receipt replaces it.
    # Recompute the public body digest too: an untrusted project file cannot
    # forge the parent-only authentication.
    from src.engine.extractors.pdf_primary_ocr_recovery import digest
    envelope=json.loads(receipt.read_text())
    envelope["receipt"]["body"]["text"]="FORGED"
    envelope["receipt"]["body_sha256"]=digest(envelope["receipt"]["body"])
    receipt.write_text(json.dumps(envelope))
    fresh=execute_reader("pdf",p,{**context,"run_id":"retry2"})
    text,regions=_page(fresh)
    assert "primary_ocr_recovery" not in regions and text==observed["baseline"][0]
    discard_committed(root,context["source_sha256"])
    assert not receipt.exists()

def test_actual_worker_interruption_before_second_page_preserves_primary_candidate(tmp_path,monkeypatch):
    import subprocess,time
    tessdata=Path("/usr/share/tesseract-ocr/5/tessdata")
    if not shutil.which("tesseract") or not (tessdata/"eng.traineddata").is_file():pytest.skip("Exact local English OCR fixture unavailable")
    monkeypatch.setenv("TESSDATA_PREFIX",str(tessdata))
    monkeypatch.setattr("src.engine.extractors.local_ocr.requested_languages",lambda:"eng")
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    monkeypatch.setattr("src.engine.extractors.pdf_primary_ocr_recovery._local_secret",lambda root:b"test fixture only: 32 byte key!!")
    font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",64)
    pages=[]
    for text in ("ROOM 875","ROOM 942"):
        image=Image.new("RGB",(1100,420),"white")
        ImageDraw.Draw(image).text((40,100),text,font=font,fill="black")
        pages.append(image)
    p=tmp_path/"scan.pdf"
    pages[0].save(p,"PDF",resolution=150,save_all=True,append_images=pages[1:])
    root=tmp_path/".serapeum";root.mkdir();context={**ctx(p),"db_root":str(root)}
    original=subprocess.Popen
    stopped=[]
    def launch(command,*args,**kwargs):
        child=original(command,*args,**kwargs)
        if not any(str(x).endswith("document_reader_worker.py") for x in command):return child
        wait=child.wait
        first=[True]
        work=Path(kwargs["cwd"])
        def interrupt(timeout=None):
            if first[0] and timeout is not None:
                first[0]=False
                deadline=time.monotonic()+min(60,timeout)
                while time.monotonic()<deadline and child.poll() is None:
                    if (work/"ocr-recovery-out"/"0001.json").is_file():
                        stopped.append(child.pid)
                        # Trigger the actual parent's timeout kill and cleanup.
                        raise subprocess.TimeoutExpired(command,timeout)
                    time.sleep(.01)
                raise AssertionError("Actual first-page primary OCR checkpoint never observed")
            return wait(timeout)
        child.wait=interrupt
        return child
    monkeypatch.setattr(subprocess,"Popen",launch)
    with pytest.raises(ValueError,match="timed out"):
        execute_reader("pdf",p,context,timeout=60)
    assert stopped
    cache=root/"cache"/"pdf-primary-ocr"/context["source_sha256"]
    assert (cache/"0001.json").is_file() and not (cache/"0002.json").exists()
    monkeypatch.setattr(subprocess,"Popen",original)
    from src.tests.test_engineering_document_workflow import run_ingest
    db=run_ingest(tmp_path,[p])
    try:
        page_records=db.execute("SELECT text_content,metadata_json FROM pdf_pages ORDER BY page_no").fetchall()
        assert len(page_records)==2
        first,second=[json.loads(x[1])["ocr_regions"] for x in page_records]
        assert first["primary_ocr_recovery"]["status"]=="REUSED_EXACT_PRIMARY_OCR_CANDIDATE"
        assert "primary_ocr_recovery" not in second
        assert "ROOM 875" in page_records[0][0] and "ROOM 942" in page_records[1][0]
        assert not cache.exists() # actual mounted ExtractJob commit retired intermediates
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:db.close_all_connections()

def test_application_authentication_key_is_not_project_data(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from src.engine.extractors.pdf_primary_ocr_recovery import _local_secret,_auth,_authenticated
    app=tmp_path/"installation";app.mkdir()
    project=tmp_path/"project";project.mkdir()
    root=project/".serapeum";root.mkdir()
    monkeypatch.setattr("src.infra.config.configuration_manager.get_config",lambda:SimpleNamespace(root_dir=app))
    key=_local_secret(root)
    assert len(key)==32 and key==_local_secret(root)
    assert (app/".serapeum"/"pdf-primary-ocr-recovery.key").read_bytes()==key
    assert not (root/"pdf-primary-ocr-recovery.key").exists()
    receipt={"candidate":"test only"}
    envelope={"receipt":receipt,"auth":_auth(key,root,receipt)}
    assert _authenticated(envelope,key,root)==receipt
    with pytest.raises(ValueError):_authenticated(envelope,key,tmp_path/"other")
    envelope["receipt"]={"candidate":"modified"}
    with pytest.raises(ValueError):_authenticated(envelope,key,root)
    monkeypatch.setattr("src.infra.config.configuration_manager.get_config",lambda:SimpleNamespace(root_dir=project))
    with pytest.raises(ValueError):_local_secret(root)

def test_primary_reuse_refuses_changed_pixels_or_runtime(tmp_path,monkeypatch):
    from src.engine.extractors import pdf_primary_ocr_recovery as recovery
    req={"context":{"source_sha256":"a"*64},"nonce":"nonce","ocr_languages":"eng","pdf_backend":"pdfium"}
    (tmp_path/"ocr-recovery-in").mkdir();(tmp_path/"ocr-recovery-out").mkdir()
    monkeypatch.setattr(recovery,"runtime_identity",lambda lang:"1"*64)
    session=recovery.WorkerRecovery(tmp_path,req)
    calls=[]
    def recognize(img,lang):
        calls.append(img.getpixel((0,0)))
        return "TEST",{"coordinate_space":"rendered_image_pixels_top_left","width":img.width,"height":img.height,
            "status":"OCR_UNVERIFIED","table_structure":"NOT_INFERRED","words":[{"text":"TEST","bbox_px":[0,0,10,10],"confidence_raw":90.0,"block":1,"paragraph":1,"line":1,"word":1}]}
    a=Image.new("RGB",(20,20),"white")
    session.recognize(1,a,"eng",recognize)
    envelope=json.loads((tmp_path/"ocr-recovery-out"/"0001.json").read_text())
    (tmp_path/"ocr-recovery-in"/"0001.json").write_text(json.dumps(envelope["receipt"]))
    assert session.recognize(1,a,"eng",recognize)[1]["primary_ocr_recovery"]
    assert len(calls)==1
    session.recognize(1,Image.new("RGB",(20,20),"black"),"eng",recognize)
    assert len(calls)==2
    monkeypatch.setattr(recovery,"runtime_identity",lambda lang:"2"*64)
    session=recovery.WorkerRecovery(tmp_path,req)
    session.recognize(1,a,"eng",recognize)
    assert len(calls)==3

def test_mounted_exact_pdf_copies_share_only_primary_ocr_until_final_commit(tmp_path,monkeypatch):
    tessdata=Path("/usr/share/tesseract-ocr/5/tessdata")
    if not shutil.which("tesseract") or not (tessdata/"eng.traineddata").is_file():pytest.skip("Exact local English OCR fixture unavailable")
    monkeypatch.setenv("TESSDATA_PREFIX",str(tessdata))
    monkeypatch.setattr("src.engine.extractors.local_ocr.requested_languages",lambda:"eng")
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    monkeypatch.setattr("src.engine.extractors.pdf_primary_ocr_recovery._local_secret",lambda root:b"test fixture only: 32 byte key!!")
    p=_fixture(tmp_path);copy=tmp_path/"different-name.pdf";copy.write_bytes(p.read_bytes())
    from src.tests.test_engineering_document_workflow import run_ingest
    db=run_ingest(tmp_path,[p,copy])
    try:
        records=db.execute("""SELECT v.file_version_id,er.run_id,p.text_content,p.metadata_json
            FROM pdf_pages p JOIN file_versions v ON v.file_version_id=p.file_version_id
            JOIN extraction_runs er ON er.file_version_id=v.file_version_id ORDER BY er.rowid""").fetchall()
        assert len(records)==2 and records[0][0]!=records[1][0] and records[0][1]!=records[1][1]
        assert records[0][2]==records[1][2] and "ROOM 875" in records[0][2]
        first,second=[json.loads(r[3]) for r in records]
        assert "primary_ocr_recovery" not in first["ocr_regions"]
        assert second["ocr_regions"]["primary_ocr_recovery"]["status"]=="REUSED_EXACT_PRIMARY_OCR_CANDIDATE"
        assert first["pdfium_raw_vector_manifest"]["run_id"]==records[0][1]
        assert second["pdfium_raw_vector_manifest"]["run_id"]==records[1][1]
        cache=Path(db.root_dir)/"cache"/"pdf-primary-ocr"/ctx(p)["source_sha256"]
        assert not cache.exists()
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
    finally:db.close_all_connections()
