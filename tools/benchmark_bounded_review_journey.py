"""One actual partially read clinic project, natural requests and exact source oracles.
Reuses EV336/337/341 expected source rows, currentness and fact contracts.
No model inference, no new project-wide truth."""
import argparse,json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from tools.run_successor_operation import sha
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.cobie_space_review import facts as identity_facts,verify_facts as verify_identity
from src.application.services.quantity_register_review import facts as quantity_facts,verify_facts as verify_quantity
from src.application.services.fact_source_review import fact_source_review
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository

def compare_spaces(result,ref):
    for a,b in zip(result["row_register"],ref["rows"]):
        n=a["native"];v=a["values"];e=b["native"]
        assert (a["row"],v["Name"],v["FloorName"],v["Description"],v["ExtObject"],v["ExtIdentifier"],a["state"],a["field_checks"])==(b["row"],b["name"],b["floor"],b["description"],b["class"],b["guid"],b["state"],b["field_checks"])
        assert ({k:n[k] for k in ("step_id","guid","name","long_name")} if n else None)==({k:e[k] for k in ("step_id","guid","name","long_name")} if e else None)
        assert ([{"relationship_step":x["relationship_step"],"parent_step":x["parent_step"],"parent_guid":x["parent_guid"]} for x in n["parents"]] if n else [])==[{"relationship_step":x["relationship_step"],"parent_step":x["parent_step"],"parent_guid":x["storey"]["guid"] if x["storey"] else None} for x in b["parents"]]

def compare_doors(result,ref):
    for a,b in zip(result["row_register"],ref["rows"]):
        n=a["native"]
        val={"row":a["row"],"values":a["values"],"state":a["state"],"field_checks":a["field_checks"],
             "native":{"step":n["step_id"],"guid":n["guid"],"name":n["name"],**{k:[{"relationship":t["relationship_step"],"target":{"step":t["target_step"],"class":t["target_class"].upper(),"guid":t["target_guid"],"name":t["target_name"]}} for t in n[k]] for k in ("type","container","boundary")}} if n else None}
        assert val==b

def compare_quantities(result,ref):
    for a,b in zip(result["row_register"],ref["rows"]):
        assert all(a[k]==b[k] for k in ("row","guid","quantity","state"))
        if a["native"]:
            step,qty,value=b["native"];n=a["native"]
            assert a["model_step"]==step and n["quantity_step"]==qty
            assert abs(Decimal(n["normalized_value"])-Decimal(value))<Decimal("0.000000001")
    assert result["counts"]==ref["counts"] and result["unlisted_model_ids"]==ref["not_listed"] and result["totals"]["complete_scope"] is False

def score(root,global_path,run_dir,oracle_dir,out):
    db=DatabaseManager(str(root/".serapeum"),project_id="offline");g=DatabaseManager(str(global_path),db_name="global.sqlite3")
    reports=[];facts=[];work_ids=[]
    try:
        for name,oracle,compare,worksheet in [
            ("rooms","COBIE_SPACE_EV336_EXPECTED.json",compare_spaces,"COBie spaces"),
            ("doors","COBIE_DOOR_EV337_EXPECTED.json",compare_doors,"COBie doors"),
            ("areas","QUANTITY_REGISTER_EV341_EXPECTED.json",compare_quantities,"Quantity register")]:
            ref=json.loads((oracle_dir/oracle).read_text());assert all(sha(root/s["file"])==s["sha256"] for s in ref["sources"])
            r=json.loads((run_dir/(name+".json")).read_text());w=r["engineering_work_run"];res=w["result"];interp=r["task_interpretation"]
            assert r["mode"]=="answered" and w["state"]=="PROPOSED" and not w["can_govern_truth"] and res["approval_allowed"] is False
            assert interp["basis"]=="EXPLICIT_BOUNDED_SOURCE_REVIEW" and w["request_envelope"]["task_interpretation"]==interp
            assert set(interp["selection"]["file_version_ids"])=={i["file_version_id"] for i in w["inputs"]}
            assert len(res["row_register"])==len(ref["rows"]);compare(res,ref)
            q=interp["canonical_request"];fn=quantity_facts if name=="areas" else identity_facts
            verify=verify_quantity if name=="areas" else verify_identity
            verify(db,"offline",q,res,w["inputs"])
            fs=list(fn(db,"offline",q,res,w["inputs"]));assert len(fs)==len(ref["rows"])
            f=next(x for x in fs if "DIFFERS" in json.dumps(x.value) or "HOLD" in json.dumps(x.value))
            assert fact_source_review(db,f.fact_id)["status"]=="REVIEW_ONLY" and not FactRepository(db).certify_fact(f.fact_id)
            facts.append(f);work_ids.append(w["run_id"])
            receipt=r["artifact_receipt"];folder=root/receipt["relative_path"]
            assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
            from openpyxl import load_workbook
            book=load_workbook(folder/"review.xlsx",read_only=True);assert book[worksheet].max_row==len(fs)+1;book.close()
            cur=saved_review_currentness(db,g,"offline",w["run_id"]);assert cur["can_export"] and not cur["can_approve"] and not cur["can_save_deliverables"]
            reports.append({"task":name,"query":interp["original_query"],"canonical":q,"oracle":oracle,"oracle_sha":sha(oracle_dir/oracle),
                "rows_verified":len(fs),"counts":res["counts"],"recipe":r["artifact_receipt"],"authority":"review only"})
            print(name,"verified",len(fs),flush=True)
        export=json.loads((run_dir/"export.json").read_text())
        assert export["mode"]=="answered" and export["artifact_receipt"]["sha256"]==reports[-1]["recipe"]["sha256"]
        for name in ("wrong-source","extra-action","areas-clarify"):
            r=json.loads((run_dir/(name+".json")).read_text());assert r["mode"]=="refused" and "engineering_work_run" not in r and r["compliance_status"]=="CONSEQUENTIAL_CLARIFICATION_REQUIRED"
        for name in ("guidance","scope"):
            r=json.loads((run_dir/(name+".json")).read_text());assert r["mode"]=="informational" and "cannot establish whole-project scope" in r["answer"]
        f=facts[-1]
        p=root/"Clinic_Architectural.ifc";raw=p.read_bytes()
        try:
            p.write_bytes(raw+b" ")
            assert fact_source_review(db,f.fact_id)["status"]=="HOLD" and not saved_review_currentness(db,g,"offline",work_ids[-1])["can_export"]
            from src.application.services.task_interpretation import interpret_bounded_review_request
            q=reports[0]["query"];assert interpret_bounded_review_request(db,"offline",q,review_only=True)["status"]=="CLARIFICATION_REQUIRED"
        finally:p.write_bytes(raw)
        old=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(f.fact_id,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(f.fact_id,));db.commit()
            assert fact_source_review(db,f.fact_id)["status"]=="HOLD" and not saved_review_currentness(db,g,"offline",work_ids[-1])["can_export"]
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(old,f.fact_id));db.commit()
        backup=create_backup(root,db.db_path,root.parent);db.close_all_connections()
        root.rename(root.with_name(root.name+"-before-bounded-journey-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        for r in reports:assert all(sha(root/r["recipe"]["relative_path"]/n)==v for n,v in r["recipe"]["sha256"].items())
        assert fact_source_review(db,f.fact_id)["status"]=="REVIEW_ONLY" and saved_review_currentness(db,g,"offline",work_ids[-1])["can_export"]
        result={"source_attribution":"BSI (2020) Medical-Dental Test Files, buildingSMART International, CC BY 4.0","sources":ref["sources"],"baseline":json.loads((run_dir/"baseline.json").read_text()),"reports":reports,"verified_rows":sum(r["rows_verified"] for r in reports),
                "new_engineering_certifications":0,"export_same_latest_sha":True,"controls":["unknown source","extra approval request","missing quantity basis","whole-project scope held","source changed before intake","candidate tamper","not certifiable"],"restore":"all three dossier artifact sets exact; latest fact and review revalidated","model_used":False}
        out.write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n");print("verified",result["verified_rows"],flush=True)
    finally:db.close_all_connections();g.close_all_connections()
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("global_path",type=Path);p.add_argument("run_dir",type=Path);p.add_argument("oracle_dir",type=Path);p.add_argument("out",type=Path);a=p.parse_args();score(a.root,a.global_path,a.run_dir,a.oracle_dir,a.out)
