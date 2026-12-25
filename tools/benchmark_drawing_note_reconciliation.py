"""Actual mounted drawing skill -> two-source candidate -> revalidation -> draft.

The external source plot witness establishes selected literals, not general
drawing understanding. Different wording is a scope hold, not a contradiction.
"""
import argparse,json,hashlib
from pathlib import Path
from src.application.tools.drawing_inspection_tool import inspect_selected_note_pair
from src.application.services.drawing_note_review import save_review,export_review
from src.application.services.fact_source_review import fact_source_review
from src.domain.facts.repository import FactRepository
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.project_backup import create_backup,restore_backup
from docx import Document

def main(oracle_path,work,result_path):
    oracle=json.loads(oracle_path.read_text()); results=[]
    for s in oracle["projects"]:
        root=work/s["project"];db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        pdf=db.execute("SELECT file_version_id FROM file_versions WHERE file_ext='.pdf'").fetchone()[0]
        cad=db.execute("SELECT file_version_id FROM file_versions WHERE file_ext='.dwg'").fetchone()[0]
        assert pdf==s["pdf_sha256"] and cad==s["cad_sha256"]
        checks=[];ids=[]
        try:
            for a in s["checks"]:
                packet=inspect_selected_note_pair(db,{"file_version_id":pdf,"page":s["page"],"region_user_points":a["region"]},cad,a["handle"])
                assert not packet["can_govern_truth"] and packet["supporting_only"]
                r=packet["findings"][0];assert r["relation"]==a["relation"],r
                assert r["cad"]["plain_text"]==a["cad_literal"],r
                if a.get("pdf_literal"):assert r["pdf"]["literal"]==a["pdf_literal"],r
                fid=save_review(db,r);ids.append(fid)
                review=fact_source_review(db,fid);assert review["status"]=="REVIEW_ONLY" and len(review["sources"])==2 and len(review["matches"])==2
                assert not FactRepository(db).certify_fact(fid)
                checks.append({"id":a["id"],"fact_id":fid,"relation":r["relation"],"pdf":r["pdf"]["literal"],
                               "cad":r["cad"]["plain_text"],"source_inputs":len(review["sources"])})
            out=export_review(db,ids);assert out and Path(out).is_file()
            doc=Document(out);cells="\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
            for check in checks:
                assert check["pdf"] in cells and check["cad"] in cells
            assert pdf in cells and cad in cells
            # Change the current live original without re-import: both source
            # review and export must hold. No writes to archival evidence.
            original=root/s["pdf_file"];raw=original.read_bytes()
            try:
                original.write_bytes(raw+b" ")
                assert fact_source_review(db,ids[0])["status"]=="HOLD"
                try:export_review(db,ids);raise AssertionError("Stale review exported")
                except ValueError:pass
            finally:original.write_bytes(raw)
            row=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(ids[0],)).fetchone()[0]
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(ids[0],));db.commit()
            assert fact_source_review(db,ids[0])["status"]=="HOLD"
            db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(row,ids[0]));db.commit()
            # Restore smaller independent publisher project with current
            # authoritative source versions, saved facts and draft intact.
            restored=False
            if s.get("restore"):
                archive=create_backup(root,Path(db.db_path),work/"backup");db.close_all_connections()
                moved=work/(root.name+"-before-note-review");root.rename(moved)
                restore_backup(archive,root)
                db=DatabaseManager(str(root/".serapeum"),project_id="offline")
                assert all(fact_source_review(db,i)["status"]=="REVIEW_ONLY" for i in ids)
                assert Path(out).is_file();restored=True
            results.append({"project":s["project"],"checks":checks,"draft_sha256":hashlib.sha256(Path(out).read_bytes()).hexdigest(),
                "draft_contains_both_sources":True,"source_revision_change_held":True,"candidate_tamper_held":True,
                "certification_refused":True,"restored":restored})
        finally:db.close_all_connections()
        result_path.write_text(json.dumps({"scope":"Selected note pairs and evidence-linked draft, no native geometry or engineering approval.","projects":results},indent=2)+"\n")
        print(s["project"],len(checks),"draft + holds verified",flush=True)
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for n in ("oracle","work","result"):p.add_argument(n,type=Path)
    a=p.parse_args();main(a.oracle,a.work,a.result)
