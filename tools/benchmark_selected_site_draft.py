"""Real project pre-pour requirement -> U06/U07 source-bound unissued drafts.

Only exact current source passage and specifically selected method reference
are qualified, not project-wide completeness, readiness, or authority.
"""
import argparse,json,hashlib
from pathlib import Path
from uuid import uuid4
from docx import Document
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.engineering_context import set_engineering_context
from src.application.services.engineering_site_draft_workflow import review_site_draft
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.engineering_dossier import export_engineering_dossier
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.project_backup import create_backup,restore_backup
from src.application.services.procedure_catalog import adopt
from src.reference_service.reference_manager import ReferenceManager
from src.compliance.standards_db import StandardsDatabase
from tools.run_successor_operation import sha

def main(expected,root,global_root,refs,result,baseline_path=None):
    oracle=json.loads(expected.read_text());original=root/oracle["source_file"]
    assert sha(original)==oracle["source_sha256"]
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    g=DatabaseManager(str(global_root),db_name="global.sqlite3")
    from src.tests.test_drawing_quantity_workflow import mounted_controller_for
    from src.application.services.mounted_chat_runtime import capture_mounted_controller
    results=[];saved=[]
    try:
        selected=ReferenceManager(db).get_active("offline")
        if not selected or not selected.get("id"):
            selected=ReferenceManager(db).create_set("Disposable inspection method comparison",meta={"project_id":"offline"})
        manager=ReferenceManager(db)
        # Source references are actual publications; fixture selection only.
        def bind(target):
            x=oracle["refs"][target];p=refs/x["filename"];assert sha(p)==x["sha256"]
            r=StandardsDatabase(g.db_path).import_reference_document(p,code=x["code"],edition=x["edition"],region=x["region"],
                 publisher=x["publisher"],source_type=x["source_type"],share_confirmed=True,selected_native_pages=[x["page"]])
            sid=r["standard_id"];manager.pin_standard("offline",selected["id"],g,sid)
            loc=g.execute("SELECT path FROM clauses WHERE standard_id=?",(sid,)).fetchone()[0]
            adopt(db,g,"offline",target,sid,loc,reason="Disposable test-only publication comparison; contract, edition and site applicability remain held",confirmed=True)
        def context(stage):set_engineering_context(db,"offline",role="Contractor",discipline="Civil / Infrastructure",stage=stage,
             substage="Pre-pour draft review",reason="Disposable source-only verification")
        context("CONSTRUCTION")
        for target in ("ETHICS","PRACTICE","U06"):bind(target)
        context("DESIGN")
        ctl=mounted_controller_for(db,g,root)
        assert ctl.project_chat_mode()=="REVIEW_ONLY"
        baseline=[]
        def run(q):return run_mounted_chat_query(ctl,q)
        ir=oracle["query_u06"];ms=oracle["query_u07"]
        def held(q):
            r=run(q);w=r.get("engineering_work_run") or {}
            assert r["mode"]=="refused" and not r.get("artifact_receipt") and (not w or w.get("state")=="HOLD"),r
            return w.get("reason",r["answer"])
        controls=[{"case":"wrong_stage","reason":held(ir)}]
        context("CONSTRUCTION")
        # Context revision intentionally invalidates prior choices.
        for target in ("ETHICS","PRACTICE","U06"):bind(target)
        controls.append({"case":"no_selected_passage_on_partial_source","reason":held(oracle["query_unselected"])})
        controls.append({"case":"wrong_page","reason":held(ir.replace("page 18","page 17"))})
        controls.append({"case":"dropped_negation_or_partial_sentence","reason":held(ir.replace("No concrete shall","concrete shall",1))})
        controls.append({"case":"item_not_in_selected_passage","reason":held(ir.replace('"curb and gutter"','"asphalt overlay"',1))})
        controls.append({"case":"U07_method_not_current_or_adopted","reason":held(ms)})
        bind("U07")
        if baseline_path:
            import importlib.util
            spec=importlib.util.spec_from_file_location("baseline_runtime",str(baseline_path))
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            for kind,q in (("U06",ir),("U07",ms)):
                prior=module.run_mounted_chat_query(capture_mounted_controller(ctl),q)
                assert prior["compliance_status"]=="PROJECT_SOURCE_NOT_READY" and not prior.get("artifact_receipt"),prior
                baseline.append({"route":kind,"status":prior["compliance_status"]})
        controls.append({"case":"unknown_named_pdf","reason":held(ir.replace("DH00133.pdf","Missing.pdf"))})
        controls.append({"case":"issue_not_draft","reason":held(ir.replace("Draft inspection","Issue inspection"))})
        controls.append({"case":"general_unreviewed_quantity","reason":held("Calculate concrete volume from DH00133.pdf")})
        for target,q,filename in (("U06",ir,"inspection_request"),("U07",ms,"method_statement")):
            r=run(q);w=r["engineering_work_run"]
            assert w["state"]=="PROPOSED",w
            assert w["request_envelope"]["journey"]==target and not w["can_govern_truth"] and not w["tool_results"]
            assert w["result"]["comparison_scope"]=="SELECTED_NATIVE_PDF_SITE_DRAFT"
            assert len(w["inputs"])==1 and len(w["references"])==1
            s=w["inputs"][0];assert s["source_sha256"]==oracle["source_sha256"] and s["extraction_status"]=="PARTIAL"
            assert s["source_locator"]["char_start"]==oracle["expected_char_range"][0] and s["source_locator"]["char_end_exclusive"]==oracle["expected_char_range"][1]
            assert " ".join(s["quote"].split())==oracle["quote"]
            assert w["references"][0]["source_sha256"]==oracle["refs"][target]["sha256"]
            assert w["result"]["location_authority"]=="ENGINEER_INPUT_UNVERIFIED"
            receipt=r["artifact_receipt"];assert receipt["relative_path"].startswith("Working/")
            folder=root/receipt["relative_path"]
            assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
            text=(folder/(filename+".txt")).read_text()
            assert " ".join(s["quote"].split()) in " ".join(text.split())
            assert all(x+" [NOT VERIFIED]" in text for x in w["result"]["unverified_fields"])
            assert "No instruction to proceed" in text
            assert [p.text for p in Document(folder/(filename+".docx")).paragraphs]==text.splitlines()
            assert all(x in text for x in w["result"]["unverified_fields"])
            current=saved_review_currentness(db,g,"offline",w["run_id"])
            assert current["can_export"] and not current["can_approve"] and not current["can_save_deliverables"]
            for action in (lambda:review_site_draft(db,g,"offline",w["run_id"],"APPROVE","Test control"),
                           lambda:export_engineering_dossier(db,g,"offline",w["run_id"],project_output="Deliverables")):
                try:action();raise AssertionError("Selected incomplete draft authorized")
                except ValueError:pass
            saved.append((w["run_id"],receipt))
            results.append({"journey":target,"run_id":w["run_id"],"source_sha256":s["source_sha256"],
                "source_char_range":[s["source_locator"]["char_start"],s["source_locator"]["char_end_exclusive"]],
                "reference_sha256":w["references"][0]["source_sha256"],"reference_locator":w["references"][0]["locator"],
                "unverified_fields":w["result"]["unverified_fields"],"artifact":receipt,"approval_and_deliverables_held":True})
            print(target,"verified source, reference and separate unissued draft",flush=True)
        raw=original.read_bytes()
        try:
            original.write_bytes(raw+b" ")
            for rid,_ in saved:
                assert not saved_review_currentness(db,g,"offline",rid)["can_export"]
        finally:original.write_bytes(raw)
        rid=saved[0][0];stored=db.execute("SELECT payload_json FROM engineering_work_runs WHERE run_id=?",(rid,)).fetchone()[0]
        tampered=json.loads(stored);tampered["inputs"][0]["quote"]="fabricated"
        try:
            db.execute("UPDATE engineering_work_runs SET payload_json=? WHERE run_id=?",(json.dumps(tampered),rid));db.commit()
            assert not saved_review_currentness(db,g,"offline",rid)["can_export"]
        finally:db.execute("UPDATE engineering_work_runs SET payload_json=? WHERE run_id=?",(stored,rid));db.commit()
        backup=create_backup(root,db.db_path,root.parent);db.close_all_connections()
        root.rename(root.with_name(root.name+"-before-draft-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        for rid,art in saved:
            current=saved_review_currentness(db,g,"offline",rid)
            assert current["can_export"] and not current["can_approve"]
            assert all(sha(root/art["relative_path"]/n)==v for n,v in art["sha256"].items())
        out={"scope":"Exact selected partial PDF passage, disposable source/method/reference selections, unissued drafts; no governing applicability or site readiness.","results":results,"negative_controls":controls,
             "changed_source_held":True,"altered_saved_quote_held":True,"restored_exact":True,
             "real_mount":{"mode":ctl.project_chat_mode(),"inventory":[Path(p).name for p in ctl._last_intake_result["inventory"]],"baseline":baseline}}
        result.write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n")
        print("All source/reference bindings, negative controls, and restored draft receipts verified.")
    finally:db.close_all_connections();g.close_all_connections()
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for k in ("expected","project","global_root","refs","result"):p.add_argument(k,type=Path)
    p.add_argument("--baseline",type=Path)
    a=p.parse_args();main(a.expected,a.project,a.global_root,a.refs,a.result,a.baseline)
