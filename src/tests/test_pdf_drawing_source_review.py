"""Unit/negative controls for source regions, independent of scale."""
import math
import pytest
from src.application.services.pdf_drawing_source_review import _labels,review_region
from src.analysis_engine.geometry_rules import parallel_source_metrics

def _char(i,t,box,generated=0,err=0):
    return {"char_index":i,"text":t,"bbox_user_points":box,"pdfium_generated_flag":generated,"unicode_map_error_flag":err}

def test_native_labels_region_and_geometry():
    chars=[_char(0,"A",[1,1,2,2]),_char(1," ",[2,1,3,2],1),_char(2,"B",[3,1,4,2]),_char(3,"\n",None,1),_char(4,"A",[1,6,2,7]),_char(5,"C",[2,6,3,7],err=1)]
    assert _labels(chars,[0,0,5,4])==[{"literal":"A B","source_char_range":[0,3],"bbox_user_points":[1,1,4,2]}]
    assert _labels(chars,[0,4,5,8])==[{"literal":"A","source_char_range":[4,5],"bbox_user_points":[1,6,2,7]}]
    assert parallel_source_metrics((0,0),(30,0),(0,4),(20,4),15)=={"separation_source":4.0,"overlap_source":20.0,"edge_length_source":20.0}
    assert parallel_source_metrics((0,0),(30,0),(0,4),(20,8),15) is None

def test_selected_region_cannot_imply_scale(monkeypatch):
    from src.application.services import pdf_drawing_source_review as m
    def source(*args):
        edges=[{"source_occurrence":str(i),"stroke":True,"fill_mode":0,"exposed_clip_paths":0,"ancestor_form_clip_counts":[],"points":[[0,2,0,y,False],[1,0,80,y,False]]} for i,y in enumerate((20,25))]
        return {"source_path":"drawing.pdf","sha256":"source"},{"page_frame":{"box":[0,0,100,100]},"paths":edges,"chunk_set_sha256":"v"},{"characters":[_char(0,"A",[40,20,42,22])],"manifest":{"chunk_set_sha256":"t"}}
    monkeypatch.setattr(m,"source_frame",source)
    r=review_region(None,"v",1,[30,10,50,40])
    assert r["status"]=="REVIEW_ONLY" and not r["engineering_element_verified"] and not r["quantity_approved"]
    assert r["calibration"]=="NOT_USED" and len(r["parallel_stroke_candidates"])==1
    assert r["parallel_stroke_candidates"][0]["separation_page_points"]==5
    assert "mm" not in str(r)
    for box in ([0,0,301,100],[0,0,math.inf,5],[-1,0,10,10],[1,1,1,1]):
        with pytest.raises(ValueError):review_region(None,"v",1,box)

def test_actual_mounted_unscaled_region_fact(tmp_path):
    from reportlab.pdfgen import canvas
    from unittest.mock import patch
    from src.tests.test_real_legacy_office import run_ingest
    from src.infra.persistence.original_archive import sha256_file
    from src.application.services.pdf_drawing_source_review import save_review
    from src.application.services.fact_source_review import fact_source_review
    from src.domain.facts.repository import FactRepository
    p=tmp_path/"drawing.pdf";c=canvas.Canvas(str(p),pagesize=(200,200))
    c.drawString(30,150,"DO NOT SCALE")
    c.drawString(30,100,"ROOM A")
    c.line(20,80,160,80);c.line(20,86,160,86)
    c.showPage();c.save()
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        db=run_ingest(tmp_path,[p],deferred_count=1)
    try:
        vid=sha256_file(p)
        from src.application.tools.drawing_inspection_tool import inspect_selected_native_region
        result=inspect_selected_native_region(db,{"file_version_id":vid,"page":1,"region_user_points":[16,73,90,116]})
        assert result["supporting_only"] and not result["can_govern_truth"] and result["status"]=="review_only"
        r=result["findings"][0]
        assert any(t["literal"]=="ROOM A" for t in r["labels"]),r
        assert any(t["separation_page_points"]==6 for t in r["parallel_stroke_candidates"]),r
        fid=save_review(db,r);assert fact_source_review(db,fid)["status"]=="REVIEW_ONLY"
        assert not FactRepository(db).certify_fact(fid)
        r["calibration"]="FAKE"
        with pytest.raises(ValueError):save_review(db,r)
        data=p.read_bytes();p.write_bytes(data+b" ")
        assert fact_source_review(db,fid)["status"]=="HOLD"
    finally:db.close_all_connections()
