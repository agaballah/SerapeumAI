"""Compare actual mounted U04 result against independent workbook/STEP oracle."""
import argparse,json
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from tools.run_successor_operation import sha
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.quantity_register_review import METHOD,facts
from src.application.services.fact_source_review import fact_source_review
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository

def score(root,oracle,global_path,out):
    ref=json.loads(oracle.read_text());assert all(sha(root/r["file"])==r["sha256"] for r in ref["sources"])
    g=DatabaseManager(str(global_path),db_name="global.sqlite3")
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    try:
        row=db.execute("SELECT query,payload_json FROM engineering_work_runs WHERE project_id='offline' AND state='PROPOSED' ORDER BY rowid DESC LIMIT 1").fetchone()
        q,w=row[0],json.loads(row[1]);result=w["result"]
        assert result["comparison_scope"]==METHOD and result["approval_allowed"] is False and result["can_govern_truth"] is False
        assert len(result["row_register"])==len(ref["rows"])
        for a,b in zip(result["row_register"],ref["rows"]):
            assert all(a[k]==b[k] for k in ("row","guid","quantity","state")),(a,b)
            if a["native"]:
                n=a["native"];step,qty,value=b["native"]
                assert a["model_step"]==step and n["quantity_step"]==qty
                assert abs(Decimal(n["normalized_value"])-Decimal(value))<Decimal("0.000000001")
        assert result["counts"]==ref["counts"] and result["unlisted_model_ids"]==ref["not_listed"]
        assert result["totals"]["complete_scope"] is False
        for k in ("workbook_subtotal","model_subtotal"):
            assert abs(Decimal(result["totals"][k])-Decimal(ref["totals"][k]))<Decimal("0.000000001")
        fs=list(facts(db,"offline",q,result,w["inputs"]));assert len(fs)==269
        f=fs[0];check=fact_source_review(db,f.fact_id);assert check["status"]=="REVIEW_ONLY",check
        assert not FactRepository(db).certify_fact(f.fact_id)
        current=saved_review_currentness(db,g,"offline",w["run_id"]);assert current["can_export"] and not current["can_approve"] and not current["can_save_deliverables"],current
        from src.application.services.engineering_dossier import export_engineering_dossier
        receipt=export_engineering_dossier(db,g,"offline",w["run_id"],project_output="Working")
        folder=root/receipt["relative_path"]
        from docx import Document
        from openpyxl import load_workbook
        ws=load_workbook(folder/"review.xlsx",read_only=True)["Quantity register"];assert ws.max_row==270 and ws["C2"].value=="19.767"
        assert any(result["summary"]==p.text for p in Document(folder/"quantity_register_review.docx").paragraphs)
        assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
        for r in ref["sources"]:
            p=root/r["file"];raw=p.read_bytes()
            try:
                p.write_bytes(raw+b" ")
                assert fact_source_review(db,f.fact_id)["status"]=="HOLD"
                assert not saved_review_currentness(db,g,"offline",w["run_id"])["can_export"]
            finally:p.write_bytes(raw)
        prev=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(f.fact_id,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(f.fact_id,));db.commit()
            assert fact_source_review(db,f.fact_id)["status"]=="HOLD"
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(prev,f.fact_id));db.commit()
        backup=create_backup(root,db.db_path,root.parent);db.close_all_connections()
        root.rename(root.with_name(root.name+"-before-qty-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert fact_source_review(db,f.fact_id)["status"]=="REVIEW_ONLY"
        assert saved_review_currentness(db,g,"offline",w["run_id"])["can_export"]
        assert all(sha(root/receipt["relative_path"]/n)==v for n,v in receipt["sha256"].items())
        output={"correct_rows":len(fs),"expected_rows":len(ref["rows"]),"counts":result["counts"],"totals":result["totals"],"unlisted":result["unlisted_model_ids"],
            "source":ref["sources"],"oracle_sha256":sha(oracle),"candidate_facts":len(fs),"certified_engineering_facts":0,"artifact_receipt":receipt,
            "negative_controls":["changed source workbook","changed IFC","tampered candidate","no certification"],"restore":"verified","scope":"Authored register-to-model quantity comparison only. Selected tolerance is a review parameter, not an accepted measurement rule."}
        out.write_text(json.dumps(output,indent=2,ensure_ascii=False)+"\n");print(output,flush=True)
    finally:db.close_all_connections();g.close_all_connections()
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("oracle",type=Path);p.add_argument("global_path",type=Path);p.add_argument("out",type=Path);a=p.parse_args();score(a.root,a.oracle,a.global_path,a.out)
