"""Verify recovered alternatives through the actual mounted path after independent restore."""
import argparse
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from src.infra.persistence.database_manager import DatabaseManager
from src.application.services.mounted_chat_runtime import run_mounted_chat_query

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--work",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    expected="845842b8e04658e3e0d3303c13ef0f8b4db8cb5a048b2fd0cb0b2fa4184f1b3b"
    chart=next(r for r in json.loads((a.work/"operation-results.json").read_text()) if r["extension"]==".png")
    assert chart["expected_sha256"]==expected and chart["independent_restore_exact"]
    project=next(q for q in a.work.glob("project_"+expected[:12]+"_png_*") if not q.name.endswith("__original"))
    file=next(project.rglob("*.sqlite3"))
    with sqlite3.connect(file) as conn:
        project_id=conn.execute("select project_id from projects").fetchone()[0]
    db=DatabaseManager(str(file.parent),db_name=file.name,project_id=project_id)
    try:
        ctl=SimpleNamespace(active_project_id=project_id,db=db,orchestrator=None,job_manager=None)
        out=[]
        for label,box in (("Heating (Gas)",[145,776,290,874]),("Cooling (Elec)",[340,776,480,874]),("0",[45,753,140,783])):
            query=f'Review OCR "{label}" in "{chart["file"]}"'
            result=run_mounted_chat_query(ctl,query)
            assert result["mode"]=="answered" and result["supporting_only"],result
            report=result["raster_observation_review"]
            assert report["source_sha256"]==expected and not report["can_govern_truth"]
            regions=[h for h in report["hits"] if box[0] <= (h["bbox_px"][0]+h["bbox_px"][2])/2 <= box[2]
                     and box[1] <= (h["bbox_px"][1]+h["bbox_px"][3])/2 <= box[3]]
            assert regions,(label,report)
            assert all(h["status"]=="OCR_REVIEW_ONLY" for h in regions)
            assert all(c["authority"]=="support_only" for c in result["citations"])
            out.append({"label":label,"independent_expected_region":box,"observations":regions})
        a.output.write_text(json.dumps({"source_sha256":expected,"project_id":project_id,
             "results":out,"scope":"review-only exact source location, not certified extraction or quantities"},indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    finally:db.close_all_connections()

if __name__=="__main__": main()
