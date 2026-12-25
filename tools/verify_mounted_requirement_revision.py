"""Verify existing U01/U02 actual scope of use through real intake/readiness.
Use already ingested exact public source fixtures and historical independent
EV338/EV340 oracles; no new source meaning or reference adoption inferred.
"""
import argparse,json
from pathlib import Path
from unittest.mock import patch
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.engineering_context import set_engineering_context
from src.tests.test_drawing_quantity_workflow import mounted_controller_for
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.procedure_catalog import adopt
from src.reference_service.reference_manager import ReferenceManager
from src.compliance.standards_db import StandardsDatabase
from tools.run_successor_operation import sha

def check(root,oracle,out,*,refs=None,ethics=None):
    oracle=json.loads(oracle.read_text())
    site=root.parent/"global"
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    g=DatabaseManager(str(site),db_name="global.sqlite3")
    try:
        set_engineering_context(db,"offline",role="Contractor",discipline="Arch" if refs else "Civil / Infrastructure",
            stage="TENDER",substage="Exact requirement" if refs else "Revision review",reason="Disposable native source gate verification")
        ctl=mounted_controller_for(db,g,root);assert ctl.project_chat_mode()=="REVIEW_ONLY"
        if refs:
            refs=Path(refs)
            manager=ReferenceManager(db);selected=manager.create_set("Disposable written limit review",meta={"project_id":"offline"})
            def pin(path,code,edition,kind,page,digest):
                assert sha(path)==digest
                r=StandardsDatabase(g.db_path).import_reference_document(path,code=code,edition=edition,region="United States",
                    publisher="US Access Board" if kind!="ETHICS" else "National Society of Professional Engineers",source_type=kind,
                    share_confirmed=True,selected_native_pages=[page])
                sid=r["standard_id"];manager.pin_standard("offline",selected["id"],g,sid)
                loc=g.execute("SELECT path FROM clauses WHERE standard_id=?",(sid,)).fetchone()[0]
                return {"standard_id":sid,"path":loc}
            selected_method=pin(refs/"ADA-Guide.pdf","Access Board ADA Guide Chapters 1–5","Published PDF","PRACTICE",101,oracle["sources"][2]["sha256"])
            governing=pin(refs/"ADA-Standards.pdf","2010 ADA Standards","2010","STANDARD",118,oracle["sources"][1]["sha256"])
            e=pin(ethics,"NSPE Code of Ethics 1102","July 2019","ETHICS",1,"62847da5598046bbcd24bab7072849dffbb46709b246eb06afbb1110ff8b090a")
            for target,ref in (("ETHICS",e),("PRACTICE",selected_method),("U01",selected_method)):
                adopt(db,g,"offline",target,ref["standard_id"],ref["path"],reason="Disposable same-criterion test; no project or owner adoption",confirmed=True)
            manager.set_governing_reference("offline",governing["standard_id"],governing["path"])
            v=oracle["expected"]
            query=f'Check applicable requirement limit "{v["criterion"]}" in "Iowa.pdf" page 3 [{v["project_quote"]}] using [{v["project_literal"]}] against selected code [{v["reference_quote"]}] using [{v["reference_literal"]}]; same criterion and basis confirmed.'
            from src.ui.pages.chat_page import capture_governing_reference
            choice=capture_governing_reference(ctl,"offline",True)
            assert choice==governing
            resp=run_mounted_chat_query(ctl,query,governing_reference=choice)
        else:
            query='Compare prior revision "MassDOT_E-24-001.pdf" with current revision "MassDOT_E-25-003.pdf" as native text.'
            with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
                resp=run_mounted_chat_query(ctl,query)
        w=resp["engineering_work_run"];assert w["state"]=="PROPOSED",resp["answer"]
        assert not w["can_govern_truth"]
        print("Actual computed REVIEW_ONLY mount; "+w["request_envelope"]["journey"]+" ran",flush=True)
    finally:db.close_all_connections();g.close_all_connections()
    # Existing independent verify scripts recheck exact results/artifacts and
    # stale source controls; they do not manufacture the proposed run.
    if refs:
        from tools.benchmark_written_limit import verify
    else:
        from tools.benchmark_explicit_revision_pair import verify
    return verify

if __name__=="__main__":
    ap=argparse.ArgumentParser();ap.add_argument("root",type=Path);ap.add_argument("oracle",type=Path);ap.add_argument("out",type=Path)
    ap.add_argument("--refs",type=Path);ap.add_argument("--ethics",type=Path);a=ap.parse_args()
    verify=check(a.root,a.oracle,a.out,refs=a.refs,ethics=a.ethics)
    verify(a.root,a.oracle,a.out)
    result=json.loads(a.out.read_text());result["actual_mount"]={"mode":"REVIEW_ONLY","inventory":"Actual ProjectIntake scan; MainApp.project_chat_mode; exact original and context"};a.out.write_text(json.dumps(result,indent=2)+"\n")
