"""Mounted selected source-region workflow on frozen actual sheet witnesses.

A reviewed literal region or geometric pair is not a classified wall/room.
No physical units inferred. Uses existing mounted database and backup tooling.
"""
import argparse,json,math
from pathlib import Path
from uuid import uuid4
from src.application.services.pdf_drawing_source_review import save_review
from src.application.tools.drawing_inspection_tool import inspect_selected_native_region
from src.application.services.fact_source_review import fact_source_review
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository
from src.infra.persistence.database_manager import DatabaseManager
from tools.run_successor_operation import sha,score_required_items

def main(root,oracle_path,out):
    root=Path(root).resolve();oracle=json.loads(Path(oracle_path).read_text())
    original=root/"Farmhouse.pdf";assert sha(original)==oracle["source_sha256"]
    db=DatabaseManager(str(root/".serapeum"),project_id=root.name);facts=[]
    try:
        vid=db.execute("SELECT file_version_id FROM file_versions WHERE sha256=?",(oracle["source_sha256"],)).fetchone()[0]
        checks=[];expected=[];observed=[]
        for page in oracle["pages"]:
            n=page["page"]
            for typ,items in (("label",page["labels"]),("edge_pair",page["walls"])):
                for name,x,y in items:
                    x*=oracle["pixel_to_page_pt"]; y=oracle["page_size_points"][1]-y*oracle["pixel_to_page_pt"]
                    # Generic label-region or edge-anchor selection, not fitted to parser output.
                    w,h=(55,20) if typ=="label" else (15,15)
                    rect=[x-w,y-h,x+w,y+h]
                    skill=inspect_selected_native_region(db,{"file_version_id":vid,"page":n,"region_user_points":rect});assert not skill["can_govern_truth"]
                    receipt=skill["findings"][0];assert receipt["calibration"]=="NOT_USED" and not receipt["quantity_approved"]
                    if typ=="label":
                        hits=[a for a in receipt["labels"] if a["literal"]==name and math.dist(((a["bbox_user_points"][0]+a["bbox_user_points"][2])/2,(a["bbox_user_points"][1]+a["bbox_user_points"][3])/2),(x,y))<8]
                    else:
                        vertical="west" in name or "east" in name or "side" in name or "main/" in name
                        hits=[]
                        for pair in receipt["parallel_stroke_candidates"]:
                            a,b=pair["edges"];axis=0 if vertical else 1
                            if any(abs(e["points"][0][axis]-e["points"][1][axis])>=.02 for e in (a,b)):continue
                            if any(not min(e["points"][0][1-axis],e["points"][1][1-axis])<(x,y)[1-axis]<max(e["points"][0][1-axis],e["points"][1][1-axis]) for e in (a,b)):continue
                            midpoint=sum(e["points"][0][axis] for e in (a,b))/2
                            if abs(midpoint-(x,y)[axis])<2:hits.append(pair)
                    key=f"{n}/{typ}/{name}";expected.append({"id":key,"value":True})
                    if hits:observed.append({"id":key,"value":True})
                    fact=save_review(db,receipt) if receipt["labels"] or receipt["parallel_stroke_candidates"] else None
                    if fact:
                        assert fact_source_review(db,fact)["status"]=="REVIEW_ONLY"
                        assert not FactRepository(db).certify_fact(fact)
                        facts.append(fact)
                    checks.append({"id":key,"matched":bool(hits),"matching_observations":len(hits),"source_labels":len(receipt["labels"]),"candidate_pairs":len(receipt["parallel_stroke_candidates"]),"source_fact_id":fact,"source_geometry_manifest":receipt["geometry_manifest"],"source_text_manifest":receipt["text_manifest"]})
                    print(key,bool(hits),len(hits),flush=True)
        assert facts
        fid=facts[0];raw=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(fid,)).fetchone()[0]
        try:
            db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(fid,));db.commit()
            assert fact_source_review(db,fid)["status"]=="HOLD"
        finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(raw,fid));db.commit()
        original_bytes=original.read_bytes()
        try:
            original.write_bytes(original_bytes+b" ")
            assert fact_source_review(db,fid)["status"]=="HOLD"
        finally:original.write_bytes(original_bytes)
        backup=create_backup(root,db.db_path,root.parent);db.close_all_connections()
        root.rename(root.with_name(root.name+"-before-drawing-review-"+uuid4().hex[:8]));restore_backup(backup,root)
        db=DatabaseManager(str(root/".serapeum"),project_id=root.name)
        assert all(fact_source_review(db,f)["status"]=="REVIEW_ONLY" for f in set(facts))
        score=score_required_items(expected,observed)
        # selected witness checks only, not full element accuracy
        result={"source_sha256":oracle["source_sha256"],"scope":"SELECTED_WITNESSES_ONLY_NO_AUTOMATIC_ELEMENT_ACCURACY","witnesses_correct":score["correct"],"witnesses_expected":score["expected"],"checks":checks,"review_facts":len(set(facts)),"source_status":db.execute("SELECT status FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0],"controls":["certification refused","tampered fact held","changed original held","same path backup restore"],"no_physical_measurement":True}
        Path(out).write_text(json.dumps(result,indent=2)+"\n");print(result["witnesses_correct"],result["witnesses_expected"],flush=True)
    finally:db.close_all_connections()
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("root");p.add_argument("oracle");p.add_argument("output");a=p.parse_args();main(a.root,a.oracle,a.output)
