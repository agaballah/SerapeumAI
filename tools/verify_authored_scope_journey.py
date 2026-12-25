"""Actual mounted scope question + existing draft workflow, exact independent
printed-text oracle from Poppler. No model, no contract-completeness claim."""
import argparse,hashlib,json,subprocess
from pathlib import Path
from types import SimpleNamespace
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.engineering_context import set_engineering_context
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.project_backup import create_backup,restore_backup
from src.application.services.engineering_dossier import export_engineering_dossier
from src.application.services.engineering_scope_workflow import review_scope_workflow

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def digest(text):return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()
def verify(root,expected,global_root,output):
    root=root.resolve()
    db=DatabaseManager(str(root/".serapeum"),project_id="offline")
    g=DatabaseManager(str(global_root),db_name="global.sqlite3") if global_root else None
    src=root/expected["filename"];assert sha(src)==expected["sha256"]
    original=subprocess.check_output(["pdftotext","-f",str(expected["page"]),"-l",str(expected["page"]),"-layout",str(src),"-"]).decode()
    literal=original[original.index(expected["heading"]):original.index(expected["next_heading"])]
    assert digest(literal)==expected["normalized_scope_sha256"]
    def controller(mount):
        return SimpleNamespace(active_project_id="offline",db=mount,global_db=g,project_root=str(root),
            workspace_chat_mode="REVIEW_ONLY",orchestrator=SimpleNamespace(answer_question=lambda **k:(_ for _ in ()).throw(AssertionError("Model must not infer scope"))))
    try:
        ctl=controller(db)
        set_engineering_context(db,"offline",role="Contractor",discipline="Civil / Infrastructure",stage="TENDER",substage="Preliminary scope",reason="Disposable public bid document verification")
        result=run_mounted_chat_query(ctl,"What is the scope of this project?")
        assert result["mode"]=="answered",result
        scope=result["scope_review"];assert scope["selected_statement_count"]==1 and not scope["can_govern_truth"]
        assert digest(scope["statements"][0]["statement"])==expected["normalized_scope_sha256"]
        assert result["citations"][0]["page_no"]==expected["page"]
        assert len(scope["coverage"])==expected["registered_sources"]
        assert any(x["intake_status"]=="PARTIAL" for x in scope["coverage"])
        if expected.get("held"):
            assert any(c["source"]==expected["held"] and c["scope_evidence"]=="NOT_ESTABLISHED" for c in scope["coverage"])
        report=run_mounted_chat_query(ctl,"Create project scope report as Word and Excel.")
        work=report["engineering_work_run"];assert work["state"]=="PROPOSED",work
        assert work["result"]==scope
        artifact=report["artifact_receipt"];folder=root/artifact["relative_path"]
        assert all(sha(folder/n)==h for n,h in artifact["sha256"].items())
        from docx import Document
        from openpyxl import load_workbook
        assert Document(folder/"review.docx").paragraphs
        wb=load_workbook(folder/"review.xlsx",read_only=True)
        assert digest(wb["Scope register"].cell(2,5).value)==expected["normalized_scope_sha256"]
        assert wb["Scope coverage"].max_row==expected["registered_sources"]+1
        wb.close()
        assert any(digest(p.text)==expected["normalized_scope_sha256"] for p in Document(folder/"scope_review.docx").paragraphs)
        assert result["answer_presentation"]["sections"][0]["items"][0]["page_no"]==expected["page"]
        status=saved_review_currentness(db,g,"offline",work["run_id"])
        assert status["can_export"] and not status["can_approve"] and not status["can_save_deliverables"],status
        try:review_scope_workflow(db,g,"offline",work["run_id"],"APPROVE","disposable");raise AssertionError("Approval allowed")
        except ValueError:pass
        try:export_engineering_dossier(db,g,"offline",work["run_id"],project_output="Deliverables");raise AssertionError("Deliverables allowed")
        except ValueError:pass
        raw=src.read_bytes()
        try:
            src.write_bytes(raw+b" ")
            assert not saved_review_currentness(db,g,"offline",work["run_id"])["can_export"]
            held=run_mounted_chat_query(ctl,"What is the scope of this project?")
            assert "scope_review" not in held
        finally:src.write_bytes(raw)
        assert sha(src)==expected["sha256"]
        backup=create_backup(root,db.db_path,root.parent)
        db.close_all_connections()
        from uuid import uuid4
        root.rename(root.with_name(root.name+"-before-scope-"+uuid4().hex[:8]))
        restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert saved_review_currentness(db,g,"offline",work["run_id"])["can_export"]
        assert all(sha(root/artifact["relative_path"]/n)==h for n,h in artifact["sha256"].items())
        out={"source":expected,"section_chars":len(scope["statements"][0]["statement"]),
             "normalized_scope_sha256":digest(scope["statements"][0]["statement"]),"coverage":scope["coverage"],
             "run_id":work["run_id"],"artifact":artifact,"no_approval_or_deliverables":True,"changed_live_held":True,
             "restore_exact":True,"model_used":False}
        output.write_text(json.dumps(out,indent=2)+"\n")
        print("Verified",expected["filename"],flush=True)
    finally:
        db.close_all_connections()
        if g:g.close_all_connections()
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path);p.add_argument("expected",type=Path);p.add_argument("result",type=Path)
    p.add_argument("--global-root",type=Path);a=p.parse_args()
    verify(a.root,json.loads(a.expected.read_text()),a.global_root,a.result)
