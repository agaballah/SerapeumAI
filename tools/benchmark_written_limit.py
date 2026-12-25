"""Independent actual source selected limit verification, with no compliance claim."""
import argparse,json,re,subprocess
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from tools.run_successor_operation import score_required_items,sha

PROJECT_QUOTE="DOORS SHALL PROVIDE MINIMUM CLEAR WIDTH OF 32 INCHES"
REFERENCE_QUOTE="Door openings shall provide a clear width of 32 inches (815 mm) minimum."
METHOD_QUOTE="The clear width is measured from the stop to the face of doors or gates open"
SOURCES=[
 ("Iowa.pdf",3,"https://bidopportunities.iowa.gov/Home/DownloadBidOpportunityDocument/e38f0d42-bc43-4bed-a05f-f9dceed23626","4d3545f5b87ebbba810fb3cf28c017b7c1f50397ddc7b66c70545e1284762064"),
 ("ADA-Standards.pdf",118,"https://www.access-board.gov/files/ada/ADA-Standards.pdf","503df87a090a7b6fc3dbe8f9138d3ddc04781e55c1187c97770fb77b96225c20"),
 ("ADA-Guide.pdf",101,"https://www.access-board.gov/files/ada/guides/ADA-Standards-Guide_Chapters1-5.pdf","e224428b2f14efabcb9aa3018d619bfc0fdf5fcf3dc8fcdc5d65b3ad2bbdf791")]

def freeze(root,oracle):
    source=[]
    for (name,page,url,digest),quote in zip(SOURCES,(PROJECT_QUOTE,REFERENCE_QUOTE,METHOD_QUOTE)):
        p=root/name;assert sha(p)==digest
        text=" ".join(subprocess.check_output(["pdftotext","-f",str(page),"-l",str(page),"-raw",str(p),"-"]).decode("utf-8").split())
        assert quote in text,(name,quote);source.append({"file":name,"page":page,"url":url,"sha256":digest,"selected_quote":quote})
    # Independent simple exact SI length computation (one inch = 0.0254 m).
    a=Decimal("32")*Decimal("0.0254")
    expected={"criterion":"clear width","project_direction":"MINIMUM","reference_direction":"MINIMUM",
        "project_literal":"32 INCHES","reference_literal":"32 inches","base_unit":"m","physical_dimension":"length",
        "project_base":str(a),"reference_base":str(a),"project_minus_reference":"0","relation":"WITHIN_SELECTED_NUMERICAL_BOUND",
        "project_quote":PROJECT_QUOTE,"reference_quote":REFERENCE_QUOTE,"reference_secondary_uncompared":["815 mm"],
        "can_govern_truth":False,"approval_allowed":False}
    oracle.write_text(json.dumps({"sources":source,"expected":expected,"scope":"Two selected written clear-width statements; the drawing's actual door clear opening and ADA applicability are not established."},indent=2)+"\n")

def verify(root,oracle,out):
    from src.infra.persistence.database_manager import DatabaseManager
    from src.application.services.requirement_limit_review import project_fact
    from src.application.services.engineering_review_state import saved_review_currentness
    from src.application.services.engineering_dossier import export_engineering_dossier
    from src.application.services.fact_source_review import fact_source_review
    from src.application.services.project_backup import create_backup,restore_backup
    from src.domain.facts.repository import FactRepository
    from src.application.services.mounted_chat_runtime import run_mounted_chat_query
    from src.application.orchestrators.agent_orchestrator import AgentOrchestrator
    from src.application.services.rag_service import RAGService
    from types import SimpleNamespace
    ref=json.loads(oracle.read_text())
    assert sha(root/"Iowa.pdf")==ref["sources"][0]["sha256"]
    db=DatabaseManager(str(root/".serapeum"),project_id="offline");g=DatabaseManager(str(root.parent/"global"),db_name="global.sqlite3")
    try:
        q,raw=db.execute("SELECT query,payload_json FROM engineering_work_runs WHERE project_id='offline' AND state='PROPOSED' ORDER BY rowid DESC LIMIT 1").fetchone()
        w=json.loads(raw);r=w["result"]
        score=score_required_items([{"id":k,"value":v,"critical":True} for k,v in ref["expected"].items()],[{"id":k,"value":r[k]} for k in ref["expected"]]);assert score["passed"],score
        assert len(w["tool_results"])==3 and all(t["audit_accepted"] for t in w["tool_results"])
        assert w["inputs"][0]["native_quote"]["status"]=="EXACT_NATIVE_QUOTE" and w["inputs"][0]["native_quote"]["page_no"]==3
        for key,record in zip(("governing","method"),ref["sources"][1:]):
            assert w["reference_roles"][key]["source_sha256"]==record["sha256"] and record["selected_quote"] in " ".join(w["reference_roles"][key]["excerpt"].split())
        f=project_fact(db,"offline",q,w["selection"],w["inputs"][0])
        assert fact_source_review(db,f.fact_id)["status"]=="REVIEW_ONLY" and not FactRepository(db).certify_fact(f.fact_id)
        run_id=w["run_id"];cur=saved_review_currentness(db,g,"offline",run_id);assert cur["can_export"] and not cur["can_approve"] and not cur["can_save_deliverables"]
        receipt=export_engineering_dossier(db,g,"offline",run_id,project_output="Working");folder=root/receipt["relative_path"]
        from openpyxl import load_workbook
        from docx import Document
        wb=load_workbook(folder/"review.xlsx",read_only=True);ws=wb["Written limit"];assert ws["D2"].value=="32 INCHES" and ws["L2"].value=="WITHIN_SELECTED_NUMERICAL_BOUND";wb.close()
        assert any(REFERENCE_QUOTE in c.text for t in Document(folder/"review.docx").tables for row in t.rows for c in row.cells)
        assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
        controller=SimpleNamespace(active_project_id="offline",db=db,global_db=g,orchestrator=AgentOrchestrator(db=db,llm=None,rag=RAGService(db,g),global_db=g),job_manager=None,workspace_chat_mode="REVIEW_ONLY",project_root=str(root))
        gr=w["reference_roles"]["governing"];choice={"standard_id":gr["standard_id"],"path":gr["locator"]}
        # Both negative cases use the actual archived source page, not altered fixtures.
        neg=[("dual_unit_rounding",q.replace("using [32 inches];","using [815 mm];")),
             ("different_physical_criterion",q.replace(PROJECT_QUOTE,"ALLOWABLE HEIGHT - 40 FT").replace("using [32 INCHES]","using [40 FT]"))]
        negative=[]
        for name,query in neg:
            response=run_mounted_chat_query(controller,query,governing_reference=choice)
            n=response["engineering_work_run"];assert n["state"]=="HOLD" and not n["tool_results"],response["answer"]
            negative.append({"case":name,"reason":n["reason"],"tool_calls":0})
        p=root/"Iowa.pdf";original=p.read_bytes()
        try:
            p.write_bytes(original+b" ");assert fact_source_review(db,f.fact_id)["status"]=="HOLD";assert not saved_review_currentness(db,g,"offline",run_id)["can_export"]
        finally:p.write_bytes(original)
        prev=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(f.fact_id,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(f.fact_id,));db.commit()
            assert fact_source_review(db,f.fact_id)["status"]=="HOLD" and not saved_review_currentness(db,g,"offline",run_id)["can_export"]
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(prev,f.fact_id));db.commit()
        for source in w["reference_roles"].values():
            cid,prior=g.execute("SELECT id,text FROM clauses WHERE standard_id=? AND path=?",(source["standard_id"],source["locator"])).fetchone()
            try:
                g.execute("UPDATE clauses SET text='tampered' WHERE id=?",(cid,));g.commit();assert not saved_review_currentness(db,g,"offline",run_id)["can_export"]
            finally:g.execute("UPDATE clauses SET text=? WHERE id=?",(prior,cid));g.commit()
        backup=create_backup(root,db.db_path,root.parent)
        db.close_all_connections();root.rename(root.with_name(root.name+"-before-written-limit-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert fact_source_review(db,f.fact_id)["status"]=="REVIEW_ONLY" and saved_review_currentness(db,g,"offline",run_id)["can_export"]
        assert all(sha(root/receipt["relative_path"]/n)==v for n,v in receipt["sha256"].items())
        out.write_text(json.dumps({"oracle_sha256":sha(oracle),"sources":ref["sources"],"score":score,"tool_calls":3,"source_quote_receipt":w["inputs"][0]["native_quote"],"candidate_facts":1,"accepted_engineering_facts":0,"negative_controls":negative+["changed live project source","tampered candidate","changed governing and method references","no certification","same-path recovery"],"artifact_hashes":receipt["sha256"],"scope":ref["scope"]},indent=2)+"\n")
        print(score,negative,flush=True)
    finally:db.close_all_connections();g.close_all_connections()
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("oracle",type=Path);p.add_argument("--out",type=Path);p.add_argument("--freeze",action="store_true");a=p.parse_args()
    if a.freeze:freeze(a.root,a.oracle)
    else:verify(a.root,a.oracle,a.out)
