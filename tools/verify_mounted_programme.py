"""Run the existing native programme skill through computed MainApp readiness.
Reuses EV339 independent source graph and existing dossier verification.
"""
import argparse,json
from pathlib import Path
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.engineering_context import set_engineering_context
from src.application.services.procedure_catalog import adopt
from src.reference_service.reference_manager import ReferenceManager
from src.compliance.standards_db import StandardsDatabase
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.tests.test_drawing_quantity_workflow import mounted_controller_for
from tools.benchmark_schedule_logic import verify
from tools.run_successor_operation import sha

def main(root,oracle,reference,out):
    expected=json.loads(oracle.read_text())
    record=next(s for s in expected["sources"] if (root/s["file"]).is_file())
    assert sha(root/record["file"])==record["sha256"]
    assert sha(reference)==expected["reference"]["sha256"]
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    g=DatabaseManager(str(root.parent/"global"),db_name="global.sqlite3")
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Planning / Controls",stage="CONSTRUCTION",
            substage="Recorded programme review",reason="Disposable actual source graph check")
        manager=ReferenceManager(db)
        active=manager.create_set("Disposable native programme review",meta={"project_id":"offline"})
        ref=StandardsDatabase(g.db_path).import_reference_document(reference,code="GAO-16-89G",edition="December 2015",
            region="United States",publisher="U.S. Government Accountability Office",source_type="PRACTICE",
            share_confirmed=True,selected_native_pages=[61])
        sid=ref["standard_id"];manager.pin_standard("offline",active["id"],g,sid)
        locator=g.execute("select path from clauses where standard_id=?",(sid,)).fetchone()[0]
        for target in ("PRACTICE","U05"):
            adopt(db,g,"offline",target,sid,locator,reason="Disposable reference test; no owner adoption or project applicability",confirmed=True)
        ctl=mounted_controller_for(db,g,root)
        mode=ctl.project_chat_mode();assert mode in ("READY","REVIEW_ONLY")
        name=record["file"];query=f'Can you check the recorded programme "{name}" for missing dependencies?'
        r=run_mounted_chat_query(ctl,query)
        assert r.get("engineering_work_run",{}).get("state")=="PROPOSED",r["answer"]
        assert not r["engineering_work_run"]["can_govern_truth"]
        assert r["task_interpretation"]["selection"]["file_version_ids"]==[record["sha256"]],r.get("task_interpretation")
        assert run_mounted_chat_query(ctl,f'Review current programme "Other.{Path(name).suffix[1:]}".')["mode"]=="refused"
        print(name,mode,"actual computed mount positive",flush=True)
    finally:db.close_all_connections();g.close_all_connections()
    verify(root,oracle,out)
    result=json.loads(out.read_text());result["actual_mount"]={"mode":mode,"original_query":query,"canonical_source":name,"inventory":"Actual ProjectIntake scanner + MainApp readiness; unknown current source refused"}
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("root","oracle","reference","out"):p.add_argument(k,type=Path)
    a=p.parse_args();main(a.root,a.oracle,a.reference,a.out)
