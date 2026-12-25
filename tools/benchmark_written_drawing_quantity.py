"""Actual mounted RD701 written source review -> deterministic rectangle envelope.
Use the previously frozen independent Poppler/render dimension oracle.
Not physical curb measurement, design approval or net material quantity."""
import argparse,copy,json,math
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from tools.run_successor_operation import sha
from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.drawing_quantity_inputs import written_dimension_facts,bind_receipt,selected_written_receipt
from src.application.services.fact_source_review import fact_source_review
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.engineering_dossier import export_engineering_dossier
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository

def score(root,global_path,expected,out):
    ref=json.loads(expected.read_text());assert sha(root/"RD701.pdf")==ref["source_sha256"]
    db=DatabaseManager(str(root/".serapeum"),project_id="offline");g=DatabaseManager(str(global_path),db_name="global.sqlite3")
    try:
        q,w=db.execute("SELECT query,payload_json FROM engineering_work_runs WHERE project_id='offline' AND state='PROPOSED' ORDER BY rowid DESC LIMIT 1").fetchone()
        w=json.loads(w);assert w["result"]["computed_result"]==str(Decimal("8")*Decimal("6")*Decimal("0.0254")**2)
        assert w["can_govern_truth"] is False and w["model_proposal"] is None and len(w["tool_results"])==3
        checks=[]
        for item,n in zip(w["inputs"],(3,2)):
            a=next(a for a in ref["anchors"] if a["id"]==n)
            r=item["receipt"];assert r["number"]["literal"]==a["literal"]
            points=[[x*ref["display_to_pdf_points"],y*ref["display_to_pdf_points"]] for x,y in a["endpoint_90dpi"]]
            assert max(min(math.dist(x,y) for y in points) for x in r["shaft_endpoints"])<1.5
            assert Decimal(item["value_m"])==Decimal(a["literal"].rstrip('"'))*Decimal("0.0254")
            checks.append({"anchor_id":n,"literal":a["literal"],"actual_endpoint_points":r["shaft_endpoints"],"oracle_endpoint_points":points,"normalized_m":item["value_m"],"native_char_range":r["number"]["source_char_range"]})
        fs=list(written_dimension_facts(db,"offline",w["inputs"]));assert len(fs)==2
        for f in fs:
            assert fact_source_review(db,f.fact_id)["status"]=="REVIEW_ONLY"
            assert not FactRepository(db).certify_fact(f.fact_id)
        current=saved_review_currentness(db,g,"offline",w["run_id"]);assert current["can_export"] and not current["can_approve"] and not current["can_save_deliverables"],current
        receipt=export_engineering_dossier(db,g,"offline",w["run_id"],project_output="Working")
        folder=root/receipt["relative_path"];assert all(sha(folder/n)==v for n,v in receipt["sha256"].items())
        from docx import Document
        from openpyxl import load_workbook
        doc=Document(folder/"review.docx");text=" ".join([p.text for p in doc.paragraphs]+[c.text for t in doc.tables for row in t.rows for c in row.cells])
        assert "rectangle" in text.lower() and "0.03096768" in text
        book=load_workbook(folder/"review.xlsx",read_only=True);assert any("0.03096768" in str(c) for sh in book for row in sh.values for c in row);book.close()
        bad=copy.deepcopy(w["inputs"][0]["receipt"]);bad["length_mm"]="999"
        try:bind_receipt(db,"offline","length",bad)
        except ValueError:pass
        else:raise AssertionError("Altered receipt accepted")
        try:selected_written_receipt(db,"offline",bad["file_version_id"],1,(674,188),None,bad["view_bbox"])
        except ValueError:pass
        else:raise AssertionError("Different outside detail accepted")
        p=root/"RD701.pdf";original=p.read_bytes()
        try:
            p.write_bytes(original+b" ")
            assert fact_source_review(db,fs[0].fact_id)["status"]=="HOLD"
            assert not saved_review_currentness(db,g,"offline",w["run_id"])["can_export"]
        finally:p.write_bytes(original)
        prev=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(fs[0].fact_id,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(fs[0].fact_id,));db.commit()
            assert fact_source_review(db,fs[0].fact_id)["status"]=="HOLD"
            assert not saved_review_currentness(db,g,"offline",w["run_id"])["can_export"]
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(prev,fs[0].fact_id));db.commit()
        backup=create_backup(root,db.db_path,root.parent);db.close_all_connections()
        root.rename(root.with_name(root.name+"-before-written-rectangle-restore-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id="offline")
        assert fact_source_review(db,fs[0].fact_id)["status"]=="REVIEW_ONLY"
        assert saved_review_currentness(db,g,"offline",w["run_id"])["can_export"]
        assert all(sha(root/receipt["relative_path"]/n)==v for n,v in receipt["sha256"].items())
        output={"source_sha":ref["source_sha256"],"source_url":ref["source_url"],"independent_oracle":expected.name,"reference":{k:w["references"][0][k] for k in ("source_sha256","file_version_id","edition","region","publisher","source_type","code","standard_id","locator")},"inputs":checks,"computed_area_m2":w["result"]["computed_result"],
             "source_status":db.execute("SELECT status FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0],"candidate_facts":len(fs),"certified":0,
             "tool_calls":len(w["tool_results"]),"artifact_receipt":receipt,"negative_controls":["tampered written value","different detail outside view","live source edited before intake","candidate tamper","approval held"],"restore":"verified","scope":"Nominal written dimensions, selected gross rectangular envelope only; not measured curb section/material nor payment quantity."}
        out.write_text(json.dumps(output,indent=2,ensure_ascii=False)+"\n");print(output,flush=True)
    finally:db.close_all_connections();g.close_all_connections()
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root",type=Path);p.add_argument("global_path",type=Path);p.add_argument("expected",type=Path);p.add_argument("out",type=Path);a=p.parse_args();score(a.root,a.global_path,a.expected,a.out)
