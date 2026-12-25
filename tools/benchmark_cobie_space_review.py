"""Independent typed COBie space oracle against the mounted engineer's actual saved review."""
import argparse,json,re,time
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

def score(root,oracle,baseline,out):
    ref=json.loads(oracle.read_text());assert all(sha(root/r["file"])==r["sha256"] for r in ref["sources"])
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    try:
        row=db.execute("SELECT query,payload_json FROM engineering_work_runs WHERE project_id='offline' AND state='PROPOSED' ORDER BY rowid DESC LIMIT 1").fetchone()
        query,w=row[0],json.loads(row[1]);result=w["result"]
        assert result["comparison_scope"]=="cobie_space_exact_identity_review_v1" and not result["can_govern_truth"] and not result["approval_allowed"]
        def evalue(x):
            n=x["native"]
            return {"row":x["row"],"name":x["name"],"floor":x["floor"],"description":x["description"],"class":x["class"],"guid":x["guid"],"state":x["state"],"field_checks":x["field_checks"],
                "native":{k:n[k] for k in ("step_id","guid","name","long_name")} if n else None,
                "parents":[{"relationship_step":t["relationship_step"],"parent_step":t["parent_step"],"parent_guid":t["storey"]["guid"] if t["storey"] else None} for t in x["parents"]]}
        def ovalue(x):
            n=x["native"];v=x["values"]
            return {"row":x["row"],"name":v["Name"],"floor":v["FloorName"],"description":v["Description"],"class":v["ExtObject"],"guid":v["ExtIdentifier"],"state":x["state"],"field_checks":x["field_checks"],
                "native":{k:n[k] for k in ("step_id","guid","name","long_name")} if n else None,
                "parents":[{"relationship_step":t["relationship_step"],"parent_step":t["parent_step"],"parent_guid":t["parent_guid"]} for t in n["parents"]] if n else []}
        score=score_required_items([{"id":str(x["row"]),"value":evalue(x),"critical":True} for x in ref["rows"]],
                                   [{"id":str(x["row"]),"value":ovalue(x)} for x in result["row_register"]])
        assert score["passed"] and score["correct"]==269,score
        literal=(root/"Clinic_Architectural.ifc").read_bytes()
        for row in result["row_register"]:
            if row["native"]:
                n=row["native"];assert n["raw_space"].encode() in literal
                for p in n["parents"]:assert p["relationship_raw"].encode() in literal and p["parent_raw"].encode() in literal
        assert result["counts"]=={"states":{"EXACT_GUID_CANDIDATE":267,"HOLD_NO_MODEL_GUID":2},"field_checks":{"name":{"AGREES":257,"DIFFERS":10,"HOLD":0},"description":{"AGREES":260,"DIFFERS":7,"HOLD":0},"floor":{"AGREES":267,"DIFFERS":0,"HOLD":0}}}
        fs=list(facts(db,"offline",query,result,w["inputs"]));assert len(fs)==269
        reviewed=next(x for x in fs if x.subject_id=="133")
        checked=fact_source_review(db,reviewed.fact_id)
        assert checked["status"]=="REVIEW_ONLY" and "1E15-A" in checked["matches"][1]["literal"],checked.get("reason")
        assert not FactRepository(db).certify_fact(reviewed.fact_id)
        missing=next(x for x in fs if x.subject_id=="155")
        checked=fact_source_review(db,missing.fact_id);assert checked["status"]=="REVIEW_ONLY" and "HOLD_NO_MODEL_GUID" in checked["matches"][1]["literal"]
        run_id=w["run_id"];current=saved_review_currentness(db,None,"offline",run_id)
        assert current["can_export"] and not current["can_approve"] and not current["can_save_deliverables"]
        receipt=export_engineering_dossier(db,None,"offline",run_id,project_output="Working")
        folder=root/receipt["relative_path"]
        from openpyxl import load_workbook
        from docx import Document
        ws=load_workbook(folder/"review.xlsx",read_only=True)["COBie spaces"]
        assert ws.max_row==270 and ws["B133"].value=="1E15A"
        note=Document(folder/"cobie_space_review.docx");assert any("267" in p.text for p in note.paragraphs)
        assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
        for p in (root/r["file"] for r in ref["sources"]):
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
        db.close_all_connections();root.rename(root.with_name(root.name+"-before-cobie-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert fact_source_review(db,reviewed.fact_id)["status"]=="REVIEW_ONLY"
        assert saved_review_currentness(db,None,"offline",run_id)["can_export"]
        assert all(sha(root/receipt["relative_path"]/n)==v for n,v in receipt["sha256"].items())
        data={"baseline":baseline.read_text().strip(),"mounted_review_score":score,"scope":"All 269 COBie Space worksheet data rows, 801 field checks on 267 exact GUID candidates; not asset identity certification.","counts":result["counts"],"worksheet_receipts":result["worksheet_receipts"],"native_space_count":result["native_space_count"],"source":ref["sources"],
            "oracle_sha256":sha(oracle),"candidate_facts":len(fs),"accepted_engineering_facts":0,"negative_controls":["changed workbook","changed IFC","tampered candidate","no certification"],"artifact_hashes":receipt["sha256"],"report":receipt["relative_path"],
            "limits":["IFC authored graph storage budget held; exact compact source identity verified with existing parser","Workbook printer settings held","Selected architectural model; no full facility/component or physical operational acceptance","No name or description normalization beyond exact literal"]}
        out.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n");print(data,flush=True)
    finally:db.close_all_connections()

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("oracle",type=Path);p.add_argument("baseline",type=Path);p.add_argument("out",type=Path);a=p.parse_args();score(a.root,a.oracle,a.baseline,a.out)
