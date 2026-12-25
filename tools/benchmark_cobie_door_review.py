"""Independent literal STEP/workbook oracle for the mounted O&M door review."""
import argparse,json
from pathlib import Path
from uuid import uuid4
from tools.run_successor_operation import score_required_items,sha
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.cobie_space_review import facts
from src.application.services.fact_source_review import fact_source_review
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.engineering_dossier import export_engineering_dossier
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository

def score(root,oracle,out):
    ref=json.loads(oracle.read_text())
    assert all(sha(root/s["file"])==s["sha256"] for s in ref["sources"])
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    try:
        query,w=db.execute("SELECT query,payload_json FROM engineering_work_runs WHERE project_id='offline' AND state='PROPOSED' ORDER BY rowid DESC LIMIT 1").fetchone()
        w=json.loads(w);result=w["result"];assert result["comparison_scope"]=="cobie_door_exact_identity_review_v1" and not result["can_govern_truth"] and not result["approval_allowed"]
        def value(x):
            n=x["native"]
            return {"row":x["row"],"values":x["values"],"state":x["state"],"field_checks":x["field_checks"],
                "native":{"step":n["step_id"],"guid":n["guid"],"name":n["name"],**{k:[{"relationship":t["relationship_step"],"target":{"step":t["target_step"],"class":t["target_class"].upper(),"guid":t["target_guid"],"name":t["target_name"]}} for t in n[k]] for k in ("type","container","boundary")}} if n else None}
        sc=score_required_items([{"id":str(x["row"]),"value":x,"critical":True} for x in ref["rows"]],
            [{"id":str(x["row"]),"value":value(x)} for x in result["row_register"]])
        assert sc["passed"] and sc["correct"]==len(ref["rows"]),sc
        literal=(root/"Clinic_Architectural.ifc").read_bytes()
        for r in result["row_register"]:
            n=r["native"]
            if n:
                assert n["raw_door"].encode() in literal
                for k in ("type","container","boundary"):
                    for t in n[k]:assert t["relationship_raw"].encode() in literal and t["target_raw"].encode() in literal
        assert result["worksheet_receipts"][0]["source_data_rows"]==ref["component_rows"] and result["native_door_count"]==ref["native_door_count"]
        fs=list(facts(db,"offline",query,result,w["inputs"]));assert len(fs)==len(ref["rows"])
        reviewed=next(x for x in fs if x.subject_id=="318"); checked=fact_source_review(db,reviewed.fact_id)
        assert checked["status"]=="REVIEW_ONLY" and "DIFFERS" in checked["matches"][1]["literal"]
        assert not FactRepository(db).certify_fact(reviewed.fact_id)
        run_id=w["run_id"];cur=saved_review_currentness(db,None,"offline",run_id)
        assert cur["can_export"] and not cur["can_approve"] and not cur["can_save_deliverables"]
        receipt=export_engineering_dossier(db,None,"offline",run_id,project_output="Working")
        folder=root/receipt["relative_path"]
        from openpyxl import load_workbook
        from docx import Document
        ws=load_workbook(folder/"review.xlsx",read_only=True)["COBie doors"]
        assert ws.max_row==len(fs)+1 and ws["B2"].value=="Door 14B11"
        assert any("248" in p.text for p in Document(folder/"cobie_space_review.docx").paragraphs)
        assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
        for p in (root/s["file"] for s in ref["sources"]):
            raw=p.read_bytes()
            try:
                p.write_bytes(raw+b" ")
                assert fact_source_review(db,reviewed.fact_id)["status"]=="HOLD"
                assert not saved_review_currentness(db,None,"offline",run_id)["can_export"]
            finally:p.write_bytes(raw)
        prev=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(reviewed.fact_id,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(reviewed.fact_id,));db.commit()
            assert fact_source_review(db,reviewed.fact_id)["status"]=="HOLD"
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(prev,reviewed.fact_id));db.commit()
        backup=create_backup(root,db.db_path,root.parent)
        db.close_all_connections();root.rename(root.with_name(root.name+"-before-door-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert fact_source_review(db,reviewed.fact_id)["status"]=="REVIEW_ONLY"
        assert saved_review_currentness(db,None,"offline",run_id)["can_export"]
        assert all(sha(root/receipt["relative_path"]/n)==v for n,v in receipt["sha256"].items())
        data={"mounted_review_score":sc,"counts":result["counts"],"worksheet_receipts":result["worksheet_receipts"],"native_door_count":result["native_door_count"],"sources":ref["sources"],"source_attribution":ref["source_attribution"],"oracle_sha256":sha(oracle),"candidate_facts":len(fs),"accepted_engineering_facts":0,"negative_controls":["changed sources","tampered candidate","no certification"],"artifact_hashes":receipt["sha256"],"report":receipt["relative_path"],"limits":["Selected architectural IFC only; no asset acceptance","IFC authored graph held, literal direct type/space-boundary evidence independently verified","COBie Name vs IFC Name is a literal observation; different naming conventions are not defects","No inference from storey containment to room assignment"]}
        out.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n");print(data,flush=True)
    finally:db.close_all_connections()
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("oracle",type=Path);p.add_argument("out",type=Path);a=p.parse_args();score(a.root,a.oracle,a.out)
