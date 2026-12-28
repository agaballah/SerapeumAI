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
            from src.application.services.bid_fact_review import CURRENT,PRIOR
            from src.application.services.fact_source_review import fact_source_review,answer_project_assertions
            from src.domain.facts.repository import FactRepository
            from src.application.services.pdfium_raw_text_review import render_native_quote_crop
            facts=[dict(x) for x in db.execute("SELECT * FROM facts WHERE fact_type IN (?,?)",(CURRENT,PRIOR))]
            assert len(facts)==6
            conflicts=[x for x in db.get_open_conflicts(tmp_path.name) if x["fact_type"]==CURRENT]
            assert len(conflicts)==1 and conflicts[0]["subject_id"].endswith("item 7")
            assert {v["value"]["unit"] for v in conflicts[0]["values_parsed"]}=={"EA","LS"}
            selected=next(x for x in facts if x["fact_type"]==CURRENT and x["subject_id"].endswith("item 7"))
            viewed=fact_source_review(db,selected["fact_id"])
            assert viewed["status"]=="REVIEW_ONLY" and viewed["current_conflict"]
            assert not FactRepository(db).certify_fact(selected["fact_id"])
            assert not db.resolve_conflict(conflicts[0]["conflict_id"],selected["fact_id"])
            match=next(x for x in viewed["matches"] if x["native_quote_region"]["status"]=="EXACT_NATIVE_QUOTE")
            img,receipt=render_native_quote_crop(db,match["file_version_id"],match["page_no"],match["literal"],match["native_quote_region"])
            assert img.width>0 and len(receipt["crop_sha256"])==64
            assert "conflicting current pay" in answer_project_assertions(db,tmp_path.name,"show conflicts")["answer"]
            assert "bid_impact_note.docx" in r["artifact_receipt"]["sha256"]
            saved=selected["value_json"]
            db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",('{"quantity":"999","unit":"EA"}', selected["fact_id"]));db.commit()
            assert fact_source_review(db,selected["fact_id"])["status"]=="HOLD"
            assert not [x for x in db.get_open_conflicts(tmp_path.name) if x["fact_type"]==CURRENT]
            db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(saved, selected["fact_id"]));db.commit()
            from src.application.services.bid_addendum_review import snapshot_bid_review
            from src.application.services.bid_fact_review import persist_bid_assertions
            named=q+' "Original.pdf" "IssuedAddendum.pdf"'
            _,named_result=snapshot_bid_review(db,tmp_path.name,named)
            persist_bid_assertions(db,tmp_path.name,named,named_result)
            assert db.execute("SELECT COUNT(*) FROM facts WHERE fact_type IN (?,?)",(CURRENT,PRIOR)).fetchone()[0]==6

            cur=saved_review_currentness(db,None,tmp_path.name,w["run_id"])
            assert cur["can_export"] and not cur["can_approve"] and not cur["can_save_deliverables"]
            import pytest
            with pytest.raises(ValueError,match="approval held"):
                review_revision_workflow(db,tmp_path.name,w["run_id"],"APPROVE","Test-only")
            _pdf(amend,[["Changed issue"]])
            assert not saved_review_currentness(db,None,tmp_path.name,w["run_id"])["can_export"]
            assert fact_source_review(db,selected["fact_id"])["status"]=="HOLD"
            assert not [x for x in db.get_open_conflicts(tmp_path.name) if x["fact_type"]==CURRENT]
        finally:s.close();m.stop();db.close_all_connections()


def test_complete_issue_chain_preserves_historical_unit_and_current_conflict(tmp_path,monkeypatch):
    import json
    import pytest
    from src.application.services.bid_addendum_review import snapshot_bid_review
    from src.application.services.bid_fact_review import CURRENT,PRIOR
    from src.application.services.fact_source_review import fact_source_review
    from src.application.services.bid_issue_chain import CLAUSES
    proposal="PROPOSAL ATTACHMENT: PART C - BID ITEMS, QUANTITIES AND PRICES"
    contract="CONTRACT ATTACHMENT: ITEM 2 - BID ITEMS, QUANTITIES AND PRICES"
    def clause(label,issue):
        earlier=f", REVISED PER ADDENDUM {issue-1}" if issue>1 else ""
        return [f"Delete in its entirety {label}{earlier},",
                "Page 1 of 1 through Page 1 of 1.",
                f"Replace with {label}, REVISED PER ADDENDUM {issue},",
                "Page 1 of 1 through Page 1 of 1, attached herein."]
    def doc(issue,unit,cunit=None):
        pages=[]
        revision=f"REVISED PER ADDENDUM NO. {issue}"
        if issue:pages.append(["Activity ID 06-2024-016",*clause(proposal,issue),*clause(contract,issue)])
        pages.append([proposal+": 1 of 1","Activity ID 06-2024-016",*([revision] if issue else []),
                      f"0047 2511-7528101 DETECTABLE WARNINGS {unit} 824.00 $___ $___"])
        if issue:pages.append(["FOR INFORMATION ONLY",contract+": 1 of 1","Activity ID 06-2024-016",revision,
                               f"0047 2511-7528101 DETECTABLE WARNINGS {cunit or unit} 824.00"])
        _pdf(tmp_path/("Original.pdf" if not issue else f"Addendum{issue}.pdf"),pages)
    assert CLAUSES["PROPOSAL"].search("\n".join(clause(proposal,2))).groups()==("1","1","2","1")
    doc(0,"SY");doc(1,"SF");doc(2,"SF","LS")
    monkeypatch.setattr("src.infra.config.pdf_backend.application_pdf_backend",lambda:"pdfium")
    db,m,s=mount(tmp_path)
    try:
        s.scan()
        deadline=time.monotonic()+35
        while db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status IN ('SUCCESS','PARTIAL')").fetchone()[0]<3 or db.execute("SELECT 1 FROM job_queue WHERE status IN ('PENDING','RUNNING')").fetchone():
            if time.monotonic()>deadline:pytest.fail("Source intake did not complete")
            time.sleep(.1)
        set_engineering_context(db,tmp_path.name,role="Contractor",discipline="Civil / Infrastructure",stage="TENDER",substage="Tender review",reason="Test")
        ctl=SimpleNamespace(active_project_id=tmp_path.name,db=db,orchestrator=None,project_root=tmp_path,workspace_chat_mode="REVIEW_ONLY")
        class Planner:
            def chat_json(self,**kwargs):
                assert kwargs["schema"]["properties"]["scenario"]["enum"]==["ISSUER_BOQ_CHAIN","CLARIFY"]
                return {"scenario":"ISSUER_BOQ_CHAIN","source":"S1"}
        ctl.orchestrator=SimpleNamespace(llm=Planner())
        query='Prepare a BOQ issue review for item 47 from "Original.pdf", "Addendum1.pdf" and "Addendum2.pdf".'
        r=run_mounted_chat_query(ctl,query)
        assert r["task_interpretation"]["basis"]=="MODEL_SELECTED_APPROVED_BID_CHAIN_SCENARIO"
        assert r["engineering_work_run"]["state"]=="PROPOSED",r["answer"]
        row=r["engineering_work_run"]["result"]["items"][0]
        assert row["same_unit_delta"] is None and row["current_unit_quantity_conflict"]
        facts=[dict(x) for x in db.execute("SELECT * FROM facts WHERE fact_type IN (?,?)",(CURRENT,PRIOR))]
        assert len(facts)==5 and sum(f["fact_type"]==PRIOR for f in facts)==3
        conflicts=[x for x in db.get_open_conflicts(tmp_path.name) if x["fact_type"]==CURRENT]
        assert len(conflicts)==1 and {v["value"]["unit"] for v in conflicts[0]["values_parsed"]}=={"SF","LS"}
        old=next(f for f in facts if f["fact_type"]==PRIOR and json.loads(f["value_json"])["unit"]=="SY")
        review=fact_source_review(db,old["fact_id"])
        assert review["status"]=="REVIEW_ONLY" and review["current_conflict"]
        assert any(x["relation"]=="HISTORICAL_BID_SOURCE_OBSERVATION" and x["value"]["unit"]=="SY" for x in review["matches"])
        with pytest.raises(ValueError,match="Complete consecutive"):
            snapshot_bid_review(db,tmp_path.name,'Review addendum impact for item 47 "Original.pdf" "Addendum2.pdf"')
    finally:s.close();m.stop();db.close_all_connections()
