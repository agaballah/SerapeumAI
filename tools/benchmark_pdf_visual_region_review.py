"""Actual source-selected visual PDF review; OCR candidate separate from human text."""
import argparse,json
from pathlib import Path
from uuid import uuid4
from src.application.services.pdf_visual_region_review import preview_frame,save_review
from src.application.tools.drawing_inspection_tool import inspect_selected_visual_region
from src.application.services.fact_source_review import fact_source_review
from src.application.services.project_backup import create_backup,restore_backup
from src.domain.facts.repository import FactRepository
from src.infra.persistence.database_manager import DatabaseManager
from tools.run_successor_operation import sha

def normalize(s):
    return " ".join(s.replace("’","'").replace("“",'"').replace("”",'"').replace("—","-").replace("–","-").replace("•","").split()).upper()

def main(work,oracle,out):
    work=Path(work);o=json.loads(Path(oracle).read_text());results=[]
    for s in o["sources"]:
        root=next(p for p in work.glob("project_"+s["source_sha256"][:12]+"*") if p.is_dir() and not p.name.endswith("__original") and "-before-" not in p.name)
        original=root/s["file"];assert sha(original)==s["source_sha256"]
        db=DatabaseManager(str(root/".serapeum"),project_id=root.name);fids=[];checks=[]
        try:
            vid=db.execute("SELECT file_version_id FROM file_versions WHERE sha256=?",(s["source_sha256"],)).fetchone()[0]
            row,frame,image=preview_frame(db,vid,1);image.close();assert frame["rotation_degrees"]==0
            crop=frame["crop_pdf_space"];W,H=s["image_size"];xscale=(crop[2]-crop[0])/W;yscale=(crop[3]-crop[1])/H
            for q in s["selections"]:
                l,t,r,b=q["bbox_px"];box=[crop[0]+l*xscale,crop[3]-b*yscale,crop[0]+r*xscale,crop[3]-t*yscale]
                im,packet=inspect_selected_visual_region(db,{"file_version_id":vid,"page":1,"region_user_points":box,"language":"eng","rotation":0,"psm":q["psm"]})
                im.close();receipt=packet["findings"][0];assert not packet["can_govern_truth"] and not receipt["can_govern_quantity"]
                fid=save_review(db,receipt,q["literal"]);assert fact_source_review(db,fid)["status"]=="REVIEW_ONLY" and not FactRepository(db).certify_fact(fid)
                fids.append(fid);checks.append({"selection":q["id"],"literal":q["literal"],"ocr":receipt["text"],"ocr_exact":normalize(receipt["text"])==normalize(q["literal"]),"ocr_status":receipt["ocr_status"],"crop_sha256":receipt["original_crop_rgb_sha256"],"source_region":box,"candidate_fact":fid})
                print(s["file"],q["id"],checks[-1]["ocr_exact"],receipt["ocr_status"],flush=True)
            fid=fids[0];raw=db.execute("SELECT value_json FROM facts WHERE fact_id=?",(fid,)).fetchone()[0]
            try:
                db.execute("UPDATE facts SET value_json='{}' WHERE fact_id=?",(fid,));db.commit();assert fact_source_review(db,fid)["status"]=="HOLD"
            finally:db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(raw,fid));db.commit()
            content=original.read_bytes()
            try:original.write_bytes(content+b" ");assert fact_source_review(db,fid)["status"]=="HOLD"
            finally:original.write_bytes(content)
            status=db.execute("SELECT status FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0]
            backup=create_backup(root,db.db_path,root.parent);db.close_all_connections()
            root.rename(root.with_name(root.name+"-before-visual-review-"+uuid4().hex[:8]));restore_backup(backup,root)
            db=DatabaseManager(str(root/".serapeum"),project_id=root.name)
            assert all(fact_source_review(db,fid)["status"]=="REVIEW_ONLY" for fid in fids)
            results.append({"file":s["file"],"source_sha256":s["source_sha256"],"intake_status":status,"checks":checks,"candidate_facts_restored":len(fids),"tampered_fact_and_live_source_held":True,"certification_refused":True})
        finally:db.close_all_connections()
    Path(out).write_text(json.dumps({"scope":"Selected visual blocks and separate simulated engineer transcriptions only; no automatic extraction qualification.","sources":results},indent=2,ensure_ascii=False)+"\n")
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("work");p.add_argument("oracle");p.add_argument("out");a=p.parse_args();main(a.work,a.oracle,a.out)
