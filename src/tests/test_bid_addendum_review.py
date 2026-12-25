"""Native PDF bid-addendum row skill and human review guard."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from reportlab.pdfgen import canvas
from src.application.services.bid_addendum_review import _drawing_schedule_rows,addendum_intent
from src.application.services.engineering_context import set_engineering_context
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.engineering_document_workflow import review_revision_workflow
from src.tests.test_project_intake import mount
import time

def _pdf(path,pages):
    c=canvas.Canvas(str(path))
    for lines in pages:
        t=c.beginText(40,790);t.setFont("Helvetica",10)
        for line in lines:t.textLine(line)
        c.drawText(t);c.showPage()
    c.save()

def test_drawing_schedule_does_not_count_later_notes():
    text="ESTIMATED PROJECT QUANTITIES\nITEM NO. ITEM CODE ITEM UNIT QUANTITY 1 1000-A PANEL EA 2\n2 1000-B CABLE LF 100\nESTIMATE REFERENCE INFORMATION\n1 1000-A PANEL CLASS 10"
    row={k:"fixture" for k in ("file_version_id","source_path","sha256","archive_relpath")}
    found=_drawing_schedule_rows(text,row,1,["1","2"]," ".join(text.split()))
    assert [(v["item"],v["unit"],v["quantity"]) for v in found]==[("1","EA","2"),("2","LF","100")]

def test_mounted_bid_changes_conflict_draft_and_revision_hold(tmp_path,monkeypatch):
    original=tmp_path/"Original.pdf";amend=tmp_path/"IssuedAddendum.pdf"
    _pdf(original,[["PROPOSAL ATTACHMENT: BID ITEMS","Activity ID 23-456","ITEM DESCRIPTION UNITS QUANTITY PRICE AMOUNT",
                   "7 PANEL EA 2 $___ $___","18 CABLE LF 50 $___ $___"]])
    _pdf(amend,[["Activity ID 23456","Replace with PROPOSAL ATTACHMENT: BID ITEMS, QUANTITIES AND PRICES",
                "Replace Bid Item 7 and Bid Item 18 with the following:", "ITEM NO. ITEM CODE ITEM UNIT QTY",
                "7 1000-A PANEL LS 1","18 1000-B CABLE LF 40"],
                ["PROPOSAL ATTACHMENT: BID ITEMS REVISED PER ADDENDUM NO. 1","Activity ID 23-456",
                "ITEM DESCRIPTION UNITS QUANTITY PRICE AMOUNT","7 PANEL EA 1 $___ $___","18 CABLE LF 40 $___ $___"]])
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path.parent/"global-test.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("No network")):
        db,m,s=mount(tmp_path)
        try:
            s.scan();end=time.monotonic()+45
            while time.monotonic()<end and db.execute("SELECT COUNT(*) FROM job_queue WHERE status IN ('PENDING','RUNNING')").fetchone()[0]:time.sleep(.1)
            set_engineering_context(db,tmp_path.name,role="Contractor",discipline="Quantity Surveying",stage="TENDER",substage="Bid review",reason="Synthetic generic test")
            ctl=SimpleNamespace(active_project_id=tmp_path.name,db=db,orchestrator=None,job_manager=None,project_root=tmp_path)
            q="Prepare an addendum impact review for items 7 and 18 and calculate changes."
            assert addendum_intent(q)
            r=run_mounted_chat_query(ctl,q)
            w=r["engineering_work_run"]
            assert w["state"]=="PROPOSED",r["answer"]
            assert [(x["item"],x["same_unit_delta"],x["current_unit_quantity_conflict"]) for x in w["result"]["items"]]==[("7",None,True),("18","-10",False)]
            assert r.get("artifact_receipt") and r["artifact_receipt"]["relative_path"].startswith("Working/")
            cur=saved_review_currentness(db,None,tmp_path.name,w["run_id"])
            assert cur["can_export"] and not cur["can_approve"] and not cur["can_save_deliverables"]
            import pytest
            with pytest.raises(ValueError,match="approval held"):
                review_revision_workflow(db,tmp_path.name,w["run_id"],"APPROVE","Test-only")
            _pdf(amend,[["Changed issue"]])
            assert not saved_review_currentness(db,None,tmp_path.name,w["run_id"])["can_export"]
        finally:s.close();m.stop();db.close_all_connections()
