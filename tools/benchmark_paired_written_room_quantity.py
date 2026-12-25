"""Actual published residential labels -> mounted U03 -> exact review drafts.

Selected literal rectangle-envelope arithmetic, not measured room area/BOQ.
The reference inputs are explicit disposable test choices, not user adoption.
"""
import argparse,copy,json,hashlib
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.drawing_quantity_inputs import selected_written_pair,written_dimension_facts
from src.application.services.fact_source_review import fact_source_review
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.engineering_quantity_workflow import review_quantity_workflow
from src.application.services.engineering_dossier import export_engineering_dossier
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository
from docx import Document
from openpyxl import load_workbook
from tools.run_successor_operation import sha

def main(oracle_path,root,global_root,result_path):
    from src.tests.test_drawing_quantity_workflow import mounted_controller_for
    oracle=json.loads(oracle_path.read_text())
    original=root/"floor.pdf";assert sha(original)==oracle["source_sha256"]
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    g=DatabaseManager(str(global_root),db_name="global.sqlite3")
    results=[];saved=[];facts=[]
    try:
        vid=db.execute("SELECT file_version_id FROM file_versions WHERE sha256=?",(oracle["source_sha256"],)).fetchone()[0]
        ctl=mounted_controller_for(db,g,root)
        assert ctl.project_chat_mode()=="REVIEW_ONLY"
        def select(box):
            return selected_written_pair(db,"offline",{"file_version_id":vid,"page":1,"region_user_points":box})
        def run(pairs):
            return run_mounted_chat_query(ctl,"Calculate rectangle area from the selected paired written drawing sizes.",drawing_inputs=pairs)["engineering_work_run"]
        for witness in oracle["witnesses"]:
            pairs=select(witness["region"])
            assert pairs["length"]["named_note"]["labels"][0]["literal"]==witness["room"]
            for key in ("length","width"):
                assert pairs[key]["number"]["literal"]==witness[key]["literal"]
                assert Decimal(pairs[key]["length_mm"])==Decimal(witness[key]["mm"])
            work=run(pairs)
            assert work["state"]=="PROPOSED",work.get("reason")
            expected=Decimal(witness["length"]["mm"])*Decimal(witness["width"]["mm"])/Decimal(1000000)
            assert Decimal(work["result"]["computed_result"])==expected
            assert not work["can_govern_truth"] and work["model_proposal"] is None and len(work["tool_results"])==3
            current=saved_review_currentness(db,g,"offline",work["run_id"])
            assert current["can_export"] and not current["can_approve"] and not current["can_save_deliverables"],current
            try:review_quantity_workflow(db,g,"offline",work["run_id"],"APPROVE","Test control");raise AssertionError("Envelope approved")
            except ValueError:pass
            fs=list(written_dimension_facts(db,"offline",work["inputs"]));assert len(fs)==2
            for f in fs:
                assert fact_source_review(db,f.fact_id)["status"]=="REVIEW_ONLY"
                assert not FactRepository(db).certify_fact(f.fact_id)
                facts.append(f.fact_id)
            artifact=export_engineering_dossier(db,g,"offline",work["run_id"],project_output="Working")
            folder=root/artifact["relative_path"]
            assert all(sha(folder/n)==v for n,v in artifact["sha256"].items())
            doc=Document(folder/"review.docx")
            dum=" ".join([p.text for p in doc.paragraphs]+[c.text for t in doc.tables for row in t.rows for c in row.cells])
            assert witness["room"] in dum and work["result"]["computed_result"] in dum
            book=load_workbook(folder/"review.xlsx",read_only=True)
            assert any(work["result"]["computed_result"] in str(x) for sh in book for row in sh.values for x in row);book.close()
            saved.append((work["run_id"],artifact))
            results.append({"room":witness["room"],"source_region":witness["region"],"run_id":work["run_id"],"facts":[f.fact_id for f in fs],
                "literal_sides":[pairs[k]["number"] for k in ("length","width")],"exact_m2":work["result"]["computed_result"],
                "independent_expected_m2":str(expected),"tool_calls":3,"draft_receipt":artifact,"approval_held":True})
            print(witness["room"],work["result"]["computed_result"],"m2, draft only",flush=True)
        # Same printed size in two separate notes: cannot mix length/width.
        p0=select(oracle["witnesses"][0]["region"]);p1=select(oracle["duplicate_room_region"])
        assert p0["length"]["number"]["source_char_range"]!=p1["length"]["number"]["source_char_range"]
        mixed={"length":p0["length"],"width":p1["width"]}
        bad=run(mixed);assert bad["state"]=="HOLD" and not bad["tool_results"]
        forged=copy.deepcopy(p0);forged["width"]["length_mm"]="999"
        bad=run(forged);assert bad["state"]=="HOLD" and not bad["tool_results"]
        for badbox in oracle["held_regions"]:
            try:select(badbox);raise AssertionError("Ambiguous or unnamed selection accepted")
            except ValueError:pass
        raw=original.read_bytes()
        try:
            original.write_bytes(raw+b" ")
            assert fact_source_review(db,facts[0])["status"]=="HOLD"
            assert not saved_review_currentness(db,g,"offline",saved[0][0])["can_export"]
        finally:original.write_bytes(raw)
        old=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(facts[0],)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(facts[0],));db.commit()
            assert fact_source_review(db,facts[0])["status"]=="HOLD"
            assert not saved_review_currentness(db,g,"offline",saved[0][0])["can_export"]
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(old,facts[0]));db.commit()
        backup=create_backup(root,db.db_path,root.parent)
        db.close_all_connections();root.rename(root.with_name(root.name+"-before-restore-"+uuid4().hex[:8]))
        restore_backup(backup,root);db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        for run_id,receipt in saved:
            current=saved_review_currentness(db,g,"offline",run_id)
            assert current["can_export"] and not current["can_approve"]
            folder=root/receipt["relative_path"]
            assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
        assert all(fact_source_review(db,f)["status"]=="REVIEW_ONLY" for f in facts)
        result={"scope":"Explicit named written sizes; gross rectangle arithmetic envelope only. No measured net area or scope certification.",
            "source_sha256":oracle["source_sha256"],"rooms":results,"controls":["two simultaneous room labels held","unnamed note held","mixed identical dimensions across rooms held","altered receipt held","changed live original held","tampered fact held","certification and run approval refused"],"restore_exact":True,"real_mount":{"mode":ctl.project_chat_mode(),"inventory":[Path(p).name for p in ctl._last_intake_result["inventory"]]}}
        result_path.write_text(json.dumps(result,indent=2)+"\n")
        print("All draft, source mutation, fact mutation and restore controls passed.")
    finally:db.close_all_connections();g.close_all_connections()

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for name in ("oracle","project","global_root","result"):p.add_argument(name,type=Path)
    a=p.parse_args();main(a.oracle,a.project,a.global_root,a.result)
