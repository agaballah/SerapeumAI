"""Independent, fixture-scoped source graph oracle and mounted GAO checklist review."""
import argparse,collections,json,hashlib
from pathlib import Path
from xml.etree import ElementTree as ET
from decimal import Decimal
from uuid import uuid4
from tools.run_successor_operation import score_required_items,sha

SOURCES={
 "Programme.xml":("https://raw.githubusercontent.com/buildingsmart-community/Community-Sample-Test-Files/main/IFC%202.3.0.1%20%28IFC%202x3%29/Schependomlaan/Planning/XML/Uitvoering%20Schependomlaan%2018-02-2015.xml","8b65b4661b1399e1afa17cea444b51c85d8192c40e9ceb73a862a1bf2b2b5122"),
 "Construction.xer":("https://raw.githubusercontent.com/bhatticoder/XER-Parser/c195840ef4dd48e419f2384a2e35abf779f058cc/Files/CONSRTRUCTION.xer","e9a3d45112293bd5378e8168897a5596e932d2b2286c861c6cdf626d909d24b1")}

def freeze(root,path):
    expected=[]
    for name,(url,digest) in SOURCES.items():
        p=root/name;assert sha(p)==digest
        nodes={};edges=[]
        if p.suffix==".xml":
            xml=ET.parse(p).getroot();ns={"m":xml.tag.split("}")[0].lstrip("{")}
            for task in xml.findall("m:Tasks/m:Task",ns):
                read=lambda f:task.findtext("m:"+f,namespaces=ns)
                uid=read("UID");assert read("Summary")=="0" and read("Milestone")=="0" and read("Active") is None
                nodes[uid]="MSPDI Task UID "+uid
                for local,link in enumerate(task.findall("m:PredecessorLink",ns),1):
                    v=lambda f:link.findtext("m:"+f,namespaces=ns)
                    assert v("CrossProject") in (None,"0","false")
                    edges.append((v("PredecessorUID"),uid,("FF","FS","SF","SS")[int(v("Type"))],v("LinkLag"),f"MSPDI Task UID {uid} / PredecessorLink {local}"))
        else:
            tabs=collections.defaultdict(list);table=None
            for line,raw in enumerate(p.read_bytes().decode("latin1").splitlines(),1):
                tag,*fields=raw.split("\t")
                if tag=="%T":table=fields[0]
                elif tag=="%F":cols=fields
                elif tag=="%R":tabs[table].append((line,dict(zip(cols,fields))))
            [(_,pr)]=tabs["PROJECT"];pid=pr["proj_id"]
            for line,t in tabs["TASK"]:
                assert t["task_type"]=="TT_Task" and t["proj_id"]==pid
                nodes[t["task_id"]]="XER TASK source line "+str(line)
            for line,e in tabs["TASKPRED"]:
                assert e["proj_id"]==e["pred_proj_id"]==pid
                edges.append((e["pred_task_id"],e["task_id"],e["pred_type"].split("_")[1],e["lag_hr_cnt"],f"XER TASKPRED source line {line}"))
        assert all(a in nodes and b in nodes and a!=b for a,b,*_ in edges)
        items=[]
        # Set algebra on the source graph, independent of app's row evaluator.
        pred={b for a,b,t,lag,l in edges};succ={a for a,b,t,lag,l in edges}
        driven={b for a,b,t,lag,l in edges if t in ("FS","SS")};driving={a for a,b,t,lag,l in edges if t in ("FS","FF")}
        for uid,loc in nodes.items():
            val={"uid":uid,"location":loc,"class":"DETAIL",
                 "predecessor":"RECORDED" if uid in pred else "MISSING_REQUIRES_JUSTIFICATION",
                 "successor":"RECORDED" if uid in succ else "MISSING_REQUIRES_JUSTIFICATION",
                 "start_logic":"RECORDED" if uid in driven else "DANGLING_REVIEW" if uid in pred else "NOT_EVALUATED_MISSING_LINK",
                 "finish_logic":"RECORDED" if uid in driving else "DANGLING_REVIEW" if uid in succ else "NOT_EVALUATED_MISSING_LINK"}
            items.append({"id":"task:"+uid,"value":val,"critical":True})
        for i,(a,b,t,lag,loc) in enumerate(edges,1):
            flags=[]
            if t=="SF":flags.append("START_TO_FINISH_REVIEW")
            if Decimal(lag)!=0:flags.append("LEAD_REQUIRES_JUSTIFICATION" if Decimal(lag)<0 else "LAG_REQUIRES_JUSTIFICATION")
            val={"occurrence":i,"source_location":loc,"predecessor_uid":a,"successor_uid":b,
                 "relationship_type":t,"lag_raw":lag,"state":"RECORDED_DETAIL_LINK","flags":flags}
            items.append({"id":"link:"+str(i),"value":val,"critical":True})
        expected.append({"file":name,"url":url,"sha256":digest,"tasks":len(nodes),"links":len(edges),"items":items})
    path.write_text(json.dumps({"reference":{"url":"https://www.gao.gov/assets/gao-16-89g.pdf","sha256":sha(root/"GAO.pdf"),"physical_page":61},"sources":expected},indent=2,ensure_ascii=False)+"\n")

def verify(root,oracle,out):
    from src.infra.persistence.database_manager import DatabaseManager
    from src.application.services.authoritative_schedule_skill import logic_facts,LOGIC_RULE
    from src.application.services.engineering_review_state import saved_review_currentness
    from src.application.services.engineering_dossier import export_engineering_dossier
    from src.application.services.fact_source_review import fact_source_review
    from src.application.services.project_backup import create_backup,restore_backup
    from src.domain.facts.repository import FactRepository
    reference=json.loads(oracle.read_text());fname=next(p.name for p in root.iterdir() if p.suffix in (".xml",".xer"))
    expected=next(x for x in reference["sources"] if x["file"]==fname);assert sha(root/fname)==expected["sha256"]
    db=DatabaseManager(str(root/".serapeum"),project_id="offline");g=DatabaseManager(str(root.parent/"global"),db_name="global.sqlite3")
    try:
        q,raw=db.execute("SELECT query,payload_json FROM engineering_work_runs WHERE project_id='offline' AND state='PROPOSED' ORDER BY rowid DESC LIMIT 1").fetchone()
        w=json.loads(raw);r=w["result"];skill=r["selected_method_screening"];assert skill["skill_id"]==LOGIC_RULE and not skill["can_certify"]
        obs=skill["observations"];actual=[]
        for t in obs["task_register"]:
            keys=("uid","location","class","predecessor","successor","start_logic","finish_logic")
            actual.append({"id":"task:"+t["uid"],"value":{k:t[k] for k in keys}})
        for e in obs["link_register"]:
            keys=("occurrence","source_location","predecessor_uid","successor_uid","relationship_type","lag_raw","state","flags")
            data={k:e[k] for k in keys};data["lag_raw"]=str(data["lag_raw"])
            actual.append({"id":"link:"+str(e["occurrence"]),"value":data})
        score=score_required_items(expected["items"],actual);assert score["passed"],score
        fs=list(logic_facts(db,"offline",q,w["inputs"][0],obs));assert len(fs)==expected["tasks"]+expected["links"]
        picked=next(f for f in fs if f.subject_kind=="schedule_logic_task");edge=next(f for f in fs if f.subject_kind=="schedule_logic_link")
        for f in (picked,edge):
            assert fact_source_review(db,f.fact_id)["status"]=="REVIEW_ONLY"
            assert not FactRepository(db).certify_fact(f.fact_id)
        run_id=w["run_id"];cur=saved_review_currentness(db,g,"offline",run_id)
        assert cur["can_export"] and not cur["can_approve"] and not cur["can_save_deliverables"]
        receipt=export_engineering_dossier(db,g,"offline",run_id,project_output="Working");folder=root/receipt["relative_path"]
        from openpyxl import load_workbook
        from docx import Document
        wb=load_workbook(folder/"review.xlsx",read_only=True);assert wb["Schedule logic tasks"].max_row==expected["tasks"]+1 and wb["Schedule logic links"].max_row==expected["links"]+1;wb.close()
        assert any("GAO_16_89G_BP2_LOGIC_REVIEW_V1" in c.text for t in Document(folder/"review.docx").tables for row in t.rows for c in row.cells)
        assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
        p=root/fname;raw=p.read_bytes()
        try:
            p.write_bytes(raw+b" ");assert fact_source_review(db,picked.fact_id)["status"]=="HOLD";assert not saved_review_currentness(db,g,"offline",run_id)["can_export"]
        finally:p.write_bytes(raw)
        prev=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(picked.fact_id,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(picked.fact_id,));db.commit()
            assert fact_source_review(db,picked.fact_id)["status"]=="HOLD";assert not saved_review_currentness(db,g,"offline",run_id)["can_export"]
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(prev,picked.fact_id));db.commit()
        # Selected page text mutation invalidates method-dependent dossier, even though raw topology still exists.
        cid,prior=g.execute("SELECT id,text FROM clauses WHERE standard_id=? AND path=?",(skill["source_reference"]["standard_id"],skill["source_reference"]["locator"])).fetchone()
        try:
            g.execute("UPDATE clauses SET text='tampered' WHERE id=?",(cid,));g.commit();assert not saved_review_currentness(db,g,"offline",run_id)["can_export"]
        finally:g.execute("UPDATE clauses SET text=? WHERE id=?",(prior,cid));g.commit()
        backup=create_backup(root,db.db_path,root.parent)
        db.close_all_connections();root.rename(root.with_name(root.name+"-before-logic-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert fact_source_review(db,picked.fact_id)["status"]=="REVIEW_ONLY" and saved_review_currentness(db,g,"offline",run_id)["can_export"]
        assert all(sha(root/receipt["relative_path"]/n)==v for n,v in receipt["sha256"].items())
        out.write_text(json.dumps({"source":{k:expected[k] for k in ("file","url","sha256","tasks","links")},"oracle_sha256":sha(oracle),"score":score,"counts":obs["counts"],"candidate_facts":len(fs),"accepted_engineering_facts":0,"method":skill["source_reference"],"method_policy_state":skill["method_policy_state"],"artifact_hashes":receipt["sha256"],"controls":["live source changed","candidate tamper","selected reference text tamper","no certification","same-path restore"],"limits":r["scope_limits"]},indent=2,ensure_ascii=False)+"\n")
        print(fname,score,obs["counts"],flush=True)
    finally:db.close_all_connections();g.close_all_connections()

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("oracle",type=Path);p.add_argument("--freeze",action="store_true");p.add_argument("--out",type=Path);a=p.parse_args()
    if a.freeze:freeze(a.root,a.oracle)
    else:verify(a.root,a.oracle,a.out)
