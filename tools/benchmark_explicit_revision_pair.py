"""Independent Poppler native text delta oracle for real engineer-selected issues."""
import argparse,collections,json,re,subprocess
from pathlib import Path
from uuid import uuid4
from tools.run_successor_operation import score_required_items,sha
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.engineering_document_workflow import revision_facts,PAIR_METHOD
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.engineering_dossier import export_engineering_dossier
from src.application.services.fact_source_review import fact_source_review
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository

def counts(text):return collections.Counter(re.findall(r"\S+",text))
def delta(a,b):
    return [{"id":side+":"+token,"value":v,"critical":True}
            for side,c in (("removed",a-b),("added",b-a)) for token,v in sorted(c.items())]
def freeze(root,oracle):
    sources=[("MassDOT_E-24-001.pdf","https://www.mass.gov/doc/standard-specifications-for-highways-and-bridges-2024-edition-e-24-001/download"),
             ("MassDOT_E-25-003.pdf","https://www.mass.gov/doc/engineering-directive-e-25-003-standard-specifications-for-highways-and-bridges-2025-edition/download")]
    texts=[subprocess.check_output(["pdftotext","-layout",str(root/f),"-"]).decode("utf-8") for f,u in sources]
    a,b=map(counts,texts)
    # Independent source statements manually checked in both actual directives.
    markers=[{"label":"directive number","prior":"E-24-001","current":"E-25-003"},
             {"label":"directive date","prior":"02/06/24","current":"03/12/25"},
             {"label":"applicability","prior":"February 17, 2024","current":"March 29, 2025"},
             {"label":"incorporated supplement date","prior":"September 30, 2023","current":"September 30, 2024"},
             {"label":"distribution count","prior":"4 separate files","current":"3 separate files"},
             {"label":"superseded directive","prior":"E-23-001, dated February 3, 2023","current":"E-24-001, dated February 6, 2024"}]
    flat=lambda x:re.sub(r"\s+"," ",x).strip()
    for m in markers:
        assert m["prior"] in flat(texts[0]) and m["current"] in flat(texts[1]),m
    j={"source_authority":"MassDOT public Engineering Directives; independent test sources, not adopted project professional policy",
       "sources":[{"file":f,"url":u,"sha256":sha(root/f)} for f,u in sources],
       "native_token_delta":delta(a,b),"critical_changes":markers,"full_native_token_counts":[sum(a.values()),sum(b.values())],
       "scope":"Independent Poppler text token multiplicities; no geometry, visual signature, or legal adoption."}
    oracle.write_text(json.dumps(j,indent=2,ensure_ascii=False)+"\n")
def verify(root,oracle,out):
    ref=json.loads(oracle.read_text());assert all(sha(root/s["file"])==s["sha256"] for s in ref["sources"])
    db=DatabaseManager(str(root/".serapeum"),project_id="offline");global_db=DatabaseManager(str(root.parent/"global"),db_name="global.sqlite3")
    try:
        query,raw=db.execute("SELECT query,payload_json FROM engineering_work_runs WHERE project_id='offline' AND state='PROPOSED' ORDER BY rowid DESC LIMIT 1").fetchone()
        w=json.loads(raw);r=w["result"];assert r["comparison_scope"]==PAIR_METHOD and not r["approval_allowed"]
        text=[" ".join(x["text"] for i in r["issues"] for x in i[side]) for side in ("prior","current")]
        a,b=map(counts,text);sc=score_required_items(ref["native_token_delta"],delta(a,b));assert sc["passed"],sc
        for m in ref["critical_changes"]:
            assert m["prior"] in re.sub(r"\s+"," ",text[0]) and m["current"] in re.sub(r"\s+"," ",text[1]),m
        fs=list(revision_facts(db,"offline",query,r,w["inputs"]));assert len(fs)==sum(i["comparison_kind"]=="TEXT_DIFFERENCE" for i in r["issues"])
        for f in fs:
            proof=fact_source_review(db,f.fact_id);assert proof["status"]=="REVIEW_ONLY",proof.get("reason")
            assert not FactRepository(db).certify_fact(f.fact_id)
        run_id=w["run_id"];cur=saved_review_currentness(db,global_db,"offline",run_id)
        assert cur["can_export"] and not cur["can_approve"] and not cur["can_save_deliverables"]
        receipt=export_engineering_dossier(db,global_db,"offline",run_id,project_output="Working");folder=root/receipt["relative_path"]
        from openpyxl import load_workbook
        from docx import Document
        ws=load_workbook(folder/"review.xlsx",read_only=True)["Revision changes"]
        assert ws.max_row==len(r["issues"])+1 and ws["D2"].value.startswith("MassDOT_E-24-001.pdf")
        assert any("March 29, 2025" in c.text for t in Document(folder/"review.docx").tables for row in t.rows for c in row.cells)
        assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
        for p in (root/s["file"] for s in ref["sources"]):
            raw=p.read_bytes()
            try:
                p.write_bytes(raw+b" ")
                assert fact_source_review(db,fs[0].fact_id)["status"]=="HOLD"
                assert not saved_review_currentness(db,global_db,"offline",run_id)["can_export"]
            finally:p.write_bytes(raw)
        prev=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(fs[0].fact_id,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(fs[0].fact_id,));db.commit()
            assert fact_source_review(db,fs[0].fact_id)["status"]=="HOLD"
            assert not saved_review_currentness(db,global_db,"offline",run_id)["can_export"]
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(prev,fs[0].fact_id));db.commit()
        backup=create_backup(root,db.db_path,root.parent)
        db.close_all_connections();root.rename(root.with_name(root.name+"-before-revision-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert fact_source_review(db,fs[0].fact_id)["status"]=="REVIEW_ONLY"
        assert saved_review_currentness(db,global_db,"offline",run_id)["can_export"]
        assert all(sha(root/receipt["relative_path"]/n)==v for n,v in receipt["sha256"].items())
        data={"sources":ref["sources"],"oracle_sha256":sha(oracle),"score":sc,"critical_changes":len(ref["critical_changes"]),
             "backend":r.get("pdf_backend","pymupdf"),"native_change_groups":len(r["issues"]),"candidate_facts":len(fs),"accepted_engineering_facts":0,
             "controls":["changed live prior/current sources before intake","tampered candidate","no certification","actual same-path recovery"],
             "artifact_hashes":receipt["sha256"],"report":receipt["relative_path"],"scope":ref["scope"],
             "baseline":"The preceding mounted app held both partially read PDF sources for visual processing."}
        out.write_text(json.dumps(data,indent=2,ensure_ascii=False)+"\n");print(data,flush=True)
    finally:db.close_all_connections();global_db.close_all_connections()
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("oracle",type=Path);p.add_argument("--out",type=Path);p.add_argument("--freeze",action="store_true");a=p.parse_args()
    if a.freeze:freeze(a.root,a.oracle)
    else:verify(a.root,a.oracle,a.out)
