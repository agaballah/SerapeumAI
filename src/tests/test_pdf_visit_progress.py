import pytest
from unittest.mock import patch
from src.tests.test_pdf_embedded_3d import make_pdf
from src.tests.test_document_reader_process import ctx
from src.infra.services.document_reader_process import execute_reader,_pdf_progress
from src.workers.document_reader_worker import _write_pdf_progress,encode,require_plain_directory,strict_json

def test_actual_worker_pdf_visit(tmp_path):
    p=tmp_path/"test.pdf";make_pdf(p);events=[]
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        result=execute_reader("pdf",p,{**ctx(p),"db_root":str(tmp_path/"db"),"on_stage":lambda *a,**kw:events.append(kw["pdf_visit"])})
    assert result.success
    assert events[-1]=={"page":1,"visited":1,"total":1,"phase":"PAGE_VISITED","committed":False}
    assert all(e["committed"] is False for e in events)
    assert [(e["visited"],e["page"]) for e in events]==sorted((e["visited"],e["page"]) for e in events)

@pytest.mark.parametrize("key,value",[("nonce","forged"),("source_sha256","x"),("visited",99),("phase","DONE"),("total",4097),("page",True),("extra","x")])
def test_forged_progress_rejected(tmp_path,key,value):
    req={"nonce":"nonce","context":{"source_sha256":"a"*64}}
    identity=require_plain_directory(tmp_path)
    _write_pdf_progress(tmp_path,req,1,1,2,"PAGE_VISITED")
    assert _pdf_progress(tmp_path,req,identity)["committed"] is False
    file=tmp_path/"pdf-progress.json"
    data=strict_json(file.read_bytes());data[key]=value;file.write_bytes(encode(data))
    assert _pdf_progress(tmp_path,req,identity) is None

def test_progress_label_does_not_claim_saved_pages():
    from src.application.services.project_readiness import SourceIntakeState,pdf_visit_info
    from src.ui.pages.documents_page import DocumentsPage
    event={"page":2,"visited":1,"total":3,"phase":"PAGE_STARTED","committed":False}
    visit=pdf_visit_info({"pdf_visit":event},"extracting")
    assert visit==(2,1,3)
    assert "not saved" in DocumentsPage._intake_status(SourceIntakeState("source.pdf","extracting",pdf_visit=visit))[0]
    assert "not saved" in DocumentsPage._intake_status(SourceIntakeState("source.pdf","failed",pdf_visit=visit))[0]
