"""A/B existing bid review vs consecutive issue skill on an actual mounted tender.

The independent oracle is frozen from publisher files/Poppler layout before
application intake. No model inference, procurement authorization or pricing.
Uses the existing mounted chat, required-item scoring and project restore.
"""
import argparse,hashlib,importlib.util,json,sqlite3,time
from pathlib import Path
from types import SimpleNamespace
from tools.run_successor_operation import score_required_items,sha
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.engineering_context import set_engineering_context
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.fact_source_review import fact_source_review
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.project_backup import create_backup,restore_backup
from src.application.services.bid_fact_review import CURRENT,PRIOR
from src.domain.facts.repository import FactRepository

def score(project,oracle_path,baseline_path,out):
    spec=json.loads(oracle_path.read_text())
    assert all(sha(project/r["file"])==r["sha256"] for r in spec["sources"])
    q='Review addendum impact for items 1, 18, 19, 47 and 97 "Original.pdf" "Addendum1.pdf" "Addendum2.pdf"'
    db=DatabaseManager(str(project/".serapeum"),project_id=project.name)
    try:
        set_engineering_context(db,project.name,role="Contractor",discipline="Civil / Infrastructure",stage="TENDER",substage="Bid preparation",reason="Historical tender source review")
        s=importlib.util.spec_from_file_location("prior_bid_skill",baseline_path)
        before=importlib.util.module_from_spec(s)
        s.loader.exec_module(before)
        try:before.snapshot_bid_review(db,project.name,q);baseline={"status":"unexpected success"}
        except ValueError as exc:baseline={"status":"HOLD","reason":str(exc),"complete_selected_items":0}
        assert baseline["status"]=="HOLD"
        ctl=SimpleNamespace(active_project_id=project.name,db=db,orchestrator=None,job_manager=None,project_root=project,workspace_chat_mode="REVIEW_ONLY")
        t=time.monotonic();reply=run_mounted_chat_query(ctl,q);duration=time.monotonic()-t
        work=reply["engineering_work_run"];result=work["result"]
        assert work["state"]=="PROPOSED" and result["can_govern_truth"] is False and result["approval_allowed"] is False,reply["answer"]
        assert [h["issue"] for h in result["issue_chain"]]==[0,1,2]
        assert any("Item 97:" in h for h in result["holds"])
        assert [v["item"] for v in result["items"]]==["1","18","19","47"]
        assert [v["same_unit_delta"] for v in result["items"]]==["0","0","0",None]
        assert [v["printed_price_terms_changed"] for v in result["items"]]==[False,True,True,False]
        observed=[];source_regions=[]
        def price(x):return None if x is None else "BLANK" if "_" in x else x
        def obs(item,issue,role,x):
            src=x["source"];source_regions.append(src["native_quote_region"]["status"])
            return {"id":f"{item}:{issue}:{role}","value":{"code":x["code"],"quantity":x["quantity"],"unit":x["unit"],
                "price":price(x["price_literal"]),"amount":price(x["amount_literal"]),"page":src["page_no"],"sha256":src["source_sha256"]}}
        for row in result["items"]:
            for h in row["revision_history"]:
                for role in ("proposal","contract_information"):
                    if h[role]:observed.append(obs(row["item"],h["issue"],role,h[role]))
        scores=score_required_items(spec["expected"],observed)
        assert scores["passed"] and scores["correct"]==20,scores
        facts=[dict(r) for r in db.execute("SELECT * FROM facts WHERE fact_type IN (?,?)",(CURRENT,PRIOR))]
        assert len(facts)==20 and all(r["status"]=="CANDIDATE" for r in facts)
        assert sum(f["fact_type"]==CURRENT for f in facts)==8
        assert not [r for r in db.get_open_conflicts(project.name) if r["fact_type"]==CURRENT]
        prior=next(f for f in facts if f["subject_id"].endswith("item 47") and json.loads(f["value_json"])["unit"]=="SY")
        current=next(f for f in facts if f["fact_type"]==CURRENT and f["subject_id"].endswith("item 47"))
        review=fact_source_review(db,prior["fact_id"])
        assert review["status"]=="REVIEW_ONLY" and review["current_conflict"] is False
        hist=[m for m in review["matches"] if m["relation"]=="HISTORICAL_BID_SOURCE_OBSERVATION"]
        assert len(hist)==1 and hist[0]["value"]=={"quantity":"824","unit":"SY"} and hist[0]["page_no"]==13
        assert all(m["value"]["unit"]=="SF" for m in review["matches"] if m["relation"]=="CURRENT_BID_SOURCE_OBSERVATION")
        assert not FactRepository(db).certify_fact(current["fact_id"])
        receipt=reply["artifact_receipt"];art=project/receipt["relative_path"]
        for name,h in receipt["sha256"].items():assert sha(art/name)==h
        from openpyxl import load_workbook
        from docx import Document
        ws=load_workbook(art/"review.xlsx")["Bid Impact"]
        assert ws["F1"].value=="Current information-only attachment" and ws.max_row==5
        assert "$1.00" in str(ws["I3"].value) and "Issue 1" in str(ws["I5"].value)
        note=Document(art/"bid_impact_note.docx")
        assert any("Item 97:" in p.text for p in note.paragraphs)
        currentness=saved_review_currentness(db,None,project.name,work["run_id"])
        assert currentness["can_export"] and not currentness["can_approve"] and not currentness["can_save_deliverables"]
        saved=current["value_json"]
        db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",('{"quantity":"999","unit":"SF"}',current["fact_id"]));db.commit()
        assert fact_source_review(db,current["fact_id"])["status"]=="HOLD"
        db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(saved,current["fact_id"]));db.commit()
        omitted=run_mounted_chat_query(ctl,'Review addendum impact for item 47 "Original.pdf" "Addendum2.pdf"')
        assert omitted["engineering_work_run"]["state"]=="HOLD"
        # Authorized test copy only: verify unregistered live change is held.
        live=project/"Addendum1.pdf";original=live.read_bytes()
        try:
            live.write_bytes(original+b"\nchanged test issue")
            assert fact_source_review(db,current["fact_id"])["status"]=="HOLD"
            assert not saved_review_currentness(db,None,project.name,work["run_id"])["can_export"]
        finally:live.write_bytes(original)
        assert saved_review_currentness(db,None,project.name,work["run_id"])["can_export"]
        db_path=db.db_path
    finally:db.close_all_connections()
    back=out/"backups";back.mkdir()
    backup=create_backup(project,db_path,back);displaced=out/"preserved";project.rename(displaced);restore_backup(backup,project)
    db=DatabaseManager(str(project/".serapeum"),project_id=project.name)
    try:
        assert db.execute("PRAGMA integrity_check").fetchone()[0]=="ok"
        assert db.execute("SELECT COUNT(*) FROM facts WHERE fact_type IN (?,?)",(CURRENT,PRIOR)).fetchone()[0]==20
        assert fact_source_review(db,prior["fact_id"])["matches"]==review["matches"]
        assert all(sha(project/r["file"])==r["sha256"] for r in spec["sources"])
        for name,h in receipt["sha256"].items():assert sha(project/receipt["relative_path"]/name)==h
    finally:db.close_all_connections()
    return {"oracle_sha256":sha(oracle_path),"before":baseline,"after":{"status":"PROPOSED","complete_selected_items":4,
        "requested_items":5,"held_items":[97],"observation_scores":scores,"native_quote_statuses":source_regions,"seconds":duration,
        "current_facts":8,"historical_facts":12,"current_conflicts":0,"independent_restore_exact":True,"draft_artifacts":receipt["sha256"],
        "historical_source_review":True,"tampered_fact_hold":True,"missing_predecessor_hold":True,"live_source_change_hold":True,"engineer_approval_allowed":False}}
if __name__=="__main__":
    parser=argparse.ArgumentParser()
    for k in ("project","oracle","baseline","output"):parser.add_argument(k,type=Path)
    a=parser.parse_args();a.output.mkdir()
    print(json.dumps(score(a.project,a.oracle,a.baseline,a.output),indent=2))
