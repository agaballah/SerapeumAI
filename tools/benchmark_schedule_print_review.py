"""Score actual mounted printed/native programme against independent Poppler/XML oracle."""
import argparse,json,hashlib,time
from pathlib import Path
from types import SimpleNamespace
from tools.run_successor_operation import score_required_items,sha
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.engineering_context import set_engineering_context
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.fact_source_review import fact_source_review
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository
from src.application.services.schedule_print_review import FACT_TYPE

def score(root,oracle,baseline,out):
    expected=json.loads(oracle.read_text())
    assert all(sha(root/r["file"])==r["sha256"] for r in expected["sources"])
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    query='Compare printed programme "Programme.pdf" page 1 with native programme "Programme.xml"'
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Civil / Infrastructure",stage="CONSTRUCTION",substage="Construction planning",reason="Published programme documents")
        ctl=SimpleNamespace(active_project_id="offline",db=db,project_root=root,workspace_chat_mode="REVIEW_ONLY",orchestrator=None,job_manager=None)
        start=time.monotonic();reply=run_mounted_chat_query(ctl,query);elapsed=time.monotonic()-start
        w=reply["engineering_work_run"];r=w["result"]
        assert w["state"]=="PROPOSED" and not r["can_govern_truth"] and not r["approval_allowed"],reply["answer"]
        value=lambda row:{k:row[k] for k in ("printed_label","state","candidates")}
        score=score_required_items([{"id":str(x["row"]),"value":value(x),"critical":True} for x in expected["rows"]],
                                   [{"id":str(x["row"]),"value":value(x)} for x in r["printed_rows"]])
        assert score["passed"] and score["correct"]==78,score
        assert r["counts"]=={"UNIQUE_NAME_CANDIDATE":43,"HOLD_AMBIGUOUS_NAME":34,"HOLD_NO_EXACT_NAME":1}
        # The XML task ID is not the printed row number.
        assert r["printed_rows"][1]["candidates"][0]["id"]=="5" and r["printed_rows"][1]["row"]==2
        fact_count=db.execute("SELECT COUNT(*) FROM facts WHERE project_id='offline' AND fact_type=?",(FACT_TYPE,)).fetchone()[0]
        # Use exact current candidate IDs, because a historical attempt can coexist after a reviewed improvement.
        from src.application.services.schedule_print_review import _facts
        facts=list(_facts(db,"offline",query,r,w["inputs"]))
        assert len(facts)==78
        f=facts[1]
        checked=fact_source_review(db,f.fact_id)
        assert checked["status"]=="REVIEW_ONLY" and checked["matches"][0]["literal"]=="NUTS aanslutingen"
        assert checked["matches"][1]["candidates"][0]["uid"]=="9"
        assert not FactRepository(db).certify_fact(f.fact_id)
        res=saved_review_currentness(db,None,"offline",w["run_id"])
        assert res["can_export"] and not res["can_approve"] and not res["can_save_deliverables"]
        receipt=reply["artifact_receipt"];folder=root/receipt["relative_path"]
        from openpyxl import load_workbook
        book=load_workbook(folder/"review.xlsx",read_only=True)
        ws=book["Printed programme"];assert ws.max_row==79 and ws["B3"].value=="NUTS aanslutingen"
        book.close()
        from docx import Document
        note=Document(folder/"programme_source_review.docx")
        assert "43" in " ".join(x.text for x in note.paragraphs)
        assert all(sha(folder/n)==d for n,d in receipt["sha256"].items())
        # Changing either current project source invalidates the saved review without touching the archive.
        for file in ("Programme.pdf","Programme.xml"):
            p=root/file;raw=p.read_bytes()
            try:
                p.write_bytes(raw+b" ")
                assert fact_source_review(db,f.fact_id)["status"]=="HOLD"
                assert not saved_review_currentness(db,None,"offline",w["run_id"])["can_export"]
            finally:p.write_bytes(raw)
        previous=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(f.fact_id,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(f.fact_id,));db.commit()
            assert fact_source_review(db,f.fact_id)["status"]=="HOLD"
        finally:
            db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(previous,f.fact_id));db.commit()
        backup=create_backup(root,db.db_path,root.parent)
        db.close_all_connections()
        from uuid import uuid4
        moved=root.with_name(root.name+"-before-restore-"+uuid4().hex[:8])
        root.rename(moved);restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert fact_source_review(db,f.fact_id)["status"]=="REVIEW_ONLY"
        assert saved_review_currentness(db,None,"offline",w["run_id"])["can_export"]
        assert all(sha(root/receipt["relative_path"]/n)==d for n,d in receipt["sha256"].items())
        data={"baseline":baseline.read_text().strip(),"comparison":score,"score_scope":"Exact row labels and candidate/hold dispositions; no task identity or engineering acceptance","engineering_accepted":0,"counts":r["counts"],"native_task_count":r["native_task_count"],
              "candidate_fact_count_current":len(facts),"all_persisted_candidates_including_test_attempts":fact_count,
              "inputs":expected["sources"],"oracle_sha256":sha(oracle),"elapsed_seconds":elapsed,"negative_controls":["Changed PDF","Changed XML","Tampered candidate","No certification"],"restored_artifact_hashes":receipt["sha256"],"limitations":["No printed date/bar or calendar comparison","No task ID equivalence; 43 unique names remain candidates","34 ambiguous names and 1 no exact name held","Only this selected printed page"]}
        out.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n");print(data)
    finally:db.close_all_connections()

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("oracle",type=Path);p.add_argument("baseline",type=Path);p.add_argument("out",type=Path);a=p.parse_args();score(a.root,a.oracle,a.baseline,a.out)
