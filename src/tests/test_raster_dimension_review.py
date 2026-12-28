import copy,hashlib,time
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from PIL import Image,ImageDraw
from src.application.services.raster_dimension_review import KIND,FACT_TYPE,read_raster_frame,region_evidence
from src.application.services.engineering_context import set_engineering_context
from src.application.services.mounted_chat_runtime import run_mounted_chat_query
from src.application.services.engineering_review_state import saved_review_currentness
from src.application.services.fact_source_review import fact_source_review
from src.application.services.engineering_quantity_workflow import review_quantity_workflow
from src.domain.facts.repository import FactRepository
from src.tests.test_project_intake import mount

def test_engineer_selected_raster_chain_crop_and_negative_controls(tmp_path,monkeypatch):
    p=tmp_path/"Drawing.png";im=Image.new("RGB",(400,220),"white");d=ImageDraw.Draw(im)
    for xy,text in (((175,20),"12.0"),((50,120),"4.0"),((270,120),"7.5")):d.text(xy,text,fill="black")
    im.save(p);sha=hashlib.sha256(p.read_bytes()).hexdigest()
    # This is an explicitly human-transcribed chain, not an OCR success.
    monkeypatch.setattr("src.engine.extractors.local_ocr.recognize_evidence",lambda *a:("12.0",{"status":"OCR_UNVERIFIED","width":400,"height":220,"coordinate_space":"rendered_image_pixels_top_left","words":[]}))
    monkeypatch.setattr("src.engine.extractors.local_ocr.recognize_image_candidates",lambda *a:None)
    monkeypatch.setattr("src.engine.extractors.localized_ocr.needs_review",lambda *a:False)
    monkeypatch.setattr("src.engine.extractors.independent_ocr.independent_image_candidate",lambda *a,**k:None)
    monkeypatch.setattr("src.engine.extractors.numeric_glyph_table_review.source_numeric_glyph_candidate",lambda *a:None)
    with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path.parent/"global-test.sqlite3")),patch("socket.socket.connect",side_effect=AssertionError("No network")):
        db,m,s=mount(tmp_path)
        try:
            s.scan();end=time.monotonic()+45
            while time.monotonic()<end and db.execute("SELECT COUNT(*) FROM job_queue WHERE status IN ('PENDING','RUNNING')").fetchone()[0]:time.sleep(.1)
            set_engineering_context(db,tmp_path.name,role="Contractor",discipline="Quantity Surveying",stage="TENDER",substage="Drawing review",reason="Synthetic review")
            vid=db.execute("SELECT file_version_id FROM file_versions WHERE sha256=?",(sha,)).fetchone()[0]
            image,row,meta,_=read_raster_frame(db,vid,1,current=True)
            def pick(box,literal):
                crop,receipt=region_evidence(image,row,meta,1,box)
                assert hashlib.sha256(crop.tobytes()).hexdigest()==receipt["crop_rgb_sha256"]
                crop.close()
                return {"bbox_px":box,"literal":literal,"crop_rgb_sha256":receipt["crop_rgb_sha256"]}
            selection={"kind":KIND,"axis":"horizontal","page_no":1,"file_version_id":vid,"same_extent_confirmed":True,
                       "overall":pick([160,10,230,60],"12.0"),"segments":[pick([30,100,110,150],"4.0"),pick([240,100,330,150],"7.5")]}
            image.close()
            ctl=SimpleNamespace(active_project_id=tmp_path.name,db=db,orchestrator=None,global_db=None,job_manager=None,project_root=tmp_path)
            q='Check the written dimension chain in "Drawing.png"'
            assert "File Inspector" in run_mounted_chat_query(ctl,q)["answer"]
            bad=copy.deepcopy(selection);bad["segments"][1]=bad["segments"][0]
            assert run_mounted_chat_query(ctl,q,drawing_inputs=bad)["engineering_work_run"]["state"]=="HOLD"
            bad=copy.deepcopy(selection);bad["overall"]["crop_rgb_sha256"]="0"*64
            assert run_mounted_chat_query(ctl,q,drawing_inputs=bad)["engineering_work_run"]["state"]=="HOLD"
            r=run_mounted_chat_query(ctl,q,drawing_inputs=selection);w=r["engineering_work_run"]
            assert w["state"]=="PROPOSED" and w["result"]["difference"]=="-0.5" and not w["result"]["arithmetic_matches"]
            assert "dimension_chain_note.docx" in r["artifact_receipt"]["sha256"]
            assert saved_review_currentness(db,None,tmp_path.name,w["run_id"])["can_export"]
            assert not saved_review_currentness(db,None,tmp_path.name,w["run_id"])["can_approve"]
            with pytest.raises(ValueError,match="approval held"):review_quantity_workflow(db,None,tmp_path.name,w["run_id"],"APPROVE","test")
            rows=[dict(x) for x in db.execute("SELECT * FROM facts WHERE fact_type=?",(FACT_TYPE,))]
            assert len(rows)==3
            f=rows[0];assert fact_source_review(db,f["fact_id"])["status"]=="REVIEW_ONLY"
            assert not FactRepository(db).certify_fact(f["fact_id"])
            db.execute("UPDATE facts SET value_json='999' WHERE fact_id=?",(f["fact_id"],));db.commit()
            assert not saved_review_currentness(db,None,tmp_path.name,w["run_id"])["can_export"]
            db.execute("UPDATE facts SET value_json=? WHERE fact_id=?",(f["value_json"],f["fact_id"]));db.commit()
            assert saved_review_currentness(db,None,tmp_path.name,w["run_id"])["can_export"]
            p.write_bytes(p.read_bytes()+b"revised")
            assert not saved_review_currentness(db,None,tmp_path.name,w["run_id"])["can_export"]
        finally:s.close();m.stop();db.close_all_connections()
