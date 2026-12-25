"""Independent whole-scope weekly visual candidate review on mounted originals."""
import argparse,json,time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from tools.run_successor_operation import score_required_items,sha
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.schedule_print_review import _facts
from src.application.services.fact_source_review import fact_source_review
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository

QUERY='Compare printed programme "Programme.pdf" page 1 with native programme "Programme.xml"'
WEEK_QUERY=QUERY+' with printed week-band evidence'

def score(root,oracle,out):
    ref=json.loads(oracle.read_text());assert all(sha(root/r["file"])==r["sha256"] for r in ref["source"])
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    try:
        ctl=SimpleNamespace(active_project_id="offline",db=db,project_root=root,workspace_chat_mode="REVIEW_ONLY",orchestrator=None,job_manager=None)
        baseline=run_mounted_chat_query(ctl,QUERY)["engineering_work_run"]["result"]
        assert baseline["counts"]["HOLD_AMBIGUOUS_NAME"]==34 and "timeline_review" not in baseline
        start=time.monotonic();response=run_mounted_chat_query(ctl,WEEK_QUERY);elapsed=time.monotonic()-start
        w=response["engineering_work_run"];result=w["result"]
        assert w["state"]=="PROPOSED" and not result["approval_allowed"] and not result["can_govern_truth"],response.get("answer")
        e=[{"id":str(r["row"]),"value":{"spans":len(r["segments"]),"narrowed":r["unique"],"uids":[x[0] for x in r["candidate_ids_per_segment"]] if r["unique"] else []},"critical":True} for r in ref["rows"]]
        o=[{"id":str(r["row"]),"value":{"spans":len(r["timeline_review"]["spans"]),"narrowed":r["timeline_review"]["status"]=="WEEK_BAND_NAME_CANDIDATES","uids":r["timeline_review"]["candidate_uids"]}} for r in result["printed_rows"] if "timeline_review" in r]
        scores=score_required_items(e,o);assert scores["passed"] and scores["correct"]==34,scores
        assert result["timeline_review"]["narrowed_ambiguous_rows"]==21 and result["timeline_review"]["held_ambiguous_rows"]==13
        ev=result["timeline_review"]["evidence"];assert ev["axis"]["omitted_weeks"]==ref["missing_weeks"]
        facts=list(_facts(db,"offline",WEEK_QUERY,result,w["inputs"]));assert len(facts)==78
        fact=next(f for f in facts if f.subject_id=="32")
        assert fact.value["timeline_review"]["candidate_uids"]==["49","50","53"]
        checked=fact_source_review(db,fact.fact_id);assert checked["status"]=="REVIEW_ONLY" and checked["matches"][0]["timeline_review"]["candidate_uids"]==["49","50","53"]
        assert not FactRepository(db).certify_fact(fact.fact_id)
        run_id=w["run_id"];current=saved_review_currentness(db,None,"offline",run_id)
        assert current["can_export"] and not current["can_approve"] and not current["can_save_deliverables"]
        receipt=response["artifact_receipt"];folder=root/receipt["relative_path"]
        from openpyxl import load_workbook
        from docx import Document
        wb=load_workbook(folder/"review.xlsx",read_only=True);ws=wb["Week-band review"];assert ws.max_row==35
        assert wb["Week anchors"].max_row==len(ref["weeks"])+1;wb.close()
        note=Document(folder/"programme_source_review.docx");assert any("21" in p.text for p in note.paragraphs)
        assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
        for path in (root/"Programme.pdf",root/"Programme.xml"):
            raw=path.read_bytes()
            try:
                path.write_bytes(raw+b" ")
                assert fact_source_review(db,fact.fact_id)["status"]=="HOLD"
                assert not saved_review_currentness(db,None,"offline",run_id)["can_export"]
            finally:path.write_bytes(raw)
        original=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(fact.fact_id,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(fact.fact_id,));db.commit()
            assert fact_source_review(db,fact.fact_id)["status"]=="HOLD"
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(original,fact.fact_id));db.commit()
        backup=create_backup(root,db.db_path,root.parent)
        db.close_all_connections();root.rename(root.with_name(root.name+"-before-week-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert fact_source_review(db,fact.fact_id)["status"]=="REVIEW_ONLY"
        assert saved_review_currentness(db,None,"offline",run_id)["can_export"]
        assert all(sha(root/receipt["relative_path"]/n)==v for n,v in receipt["sha256"].items())
        data={"baseline":{"ambiguous_name_rows":34,"week_review_available":False},"review_dispositions_score":scores,
              "scope":"34 previously ambiguous printed rows; week-band candidate/hold and visible span count, NOT verified task identity or dates.",
              "narrowed_rows":21,"remaining_ambiguous_rows":13,"missing_name_rows":1,"accepted_engineering_facts":0,
              "narrowed_native_candidate_associations":sum(len(r["value"]["uids"]) for r in o),"native_weeks":len(ev["axis"]["weeks"]),
              "omitted_weeks":ev["axis"]["omitted_weeks"],"oracle_sha256":sha(oracle),"source":ref["source"],
              "render_sha256":ev["render_sha256"],"actual_seconds":elapsed,"negative_controls":["changed PDF","changed XML","tampered fact","no certification"],
              "restored_artifacts":receipt["sha256"],"relative_report":receipt["relative_path"],
              "limitations":["Visual week bands and legend-colored spans only","Vector path capture held due source budget","No daily time, schedule logic, calendar, duration or activity equivalence","All 78 observations remain candidates"]}
        out.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n");print(data)
    finally:db.close_all_connections()

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("oracle",type=Path);p.add_argument("out",type=Path);a=p.parse_args();score(a.root,a.oracle,a.out)
