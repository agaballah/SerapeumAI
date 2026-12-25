import copy
import pytest
from unittest.mock import patch
from reportlab.pdfgen import canvas
from src.application.services.drawing_view_review import _chain_candidates,review_view,save_review
from src.application.services.fact_source_review import fact_source_review
from src.domain.facts.repository import FactRepository
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_engineering_document_workflow import run_ingest

def d(i,a,b,lane,ext):
    return {"span":[i,i+1],"interval":[a,b],"axis":0,"lane":lane,"cross_text_size":6,
        "extensions":ext,"status":"SHAFT_AND_EXPLICIT_VALUE_REVIEW_ONLY"}

def test_chain_geometry_requires_actual_joint_and_adjacent_row():
    whole=d(1,0,100,10,[["a"],["b"]])
    a=d(2,0,40,25,[["c"],["joint"]]);b=d(3,40,100,25,[["joint"],["d"]])
    r=_chain_candidates([whole,a,b])
    assert len(r)==1 and r[0]["status"]=="SAME_EXTENT_CANDIDATE_REVIEW_ONLY"
    bad=copy.deepcopy(b);bad["interval"][0]=45
    assert _chain_candidates([whole,a,bad])[0]["status"]=="HOLD_GAP_OR_OVERLAP"
    bad=copy.deepcopy(b);bad["extensions"][0]=["unrelated"]
    assert _chain_candidates([whole,a,bad])[0]["status"]=="HOLD_AMBIGUOUS_JOINT"
    assert not _chain_candidates([whole,d(2,0,40,150,[["c"],["joint"]]),d(3,40,100,150,[["joint"],["d"]])])
    assert all(c["status"]=="HOLD_MULTIPLE_POSSIBLE_ROWS" for c in _chain_candidates([whole,a,b,d(4,0,30,30,[["x"],["j2"]]),d(5,30,100,30,[["j2"],["y"]])]))

def test_full_view_register_source_currentness_not_scale_or_certification(tmp_path):
    p=tmp_path/"drawing.pdf";c=canvas.Canvas(str(p),pagesize=(400,300))
    c.drawString(25,260,"DO NOT SCALE")
    c.drawString(30,180,"1200 mm")
    c.drawString(30,160,"ROOM A")
    c.drawString(290,180,"900 mm")
    c.line(30,100,190,100);c.line(30,110,190,110);c.line(190,100,290,100)
    c.save()
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"):
        db=run_ingest(tmp_path,[p])
    try:
        vid=sha256_file(p);s={"file_version_id":vid,"page":1,"view_bbox":[15,20,220,240]}
        from src.application.tools.drawing_inspection_tool import inspect_selected_view
        t=inspect_selected_view(db,s);r=t["findings"][0]
        assert t["supporting_only"] and not t["can_govern_truth"] and not r["scale_applied"]
        assert r["scale_policy"]["status"]=="HOLD" and r["scale_policy"]["reason"]=="SOURCE_PROHIBITS_SCALING"
        assert any(q["literal"]=="1200 mm" for q in r["dimensions"])
        assert not any(q["literal"]=="900 mm" for q in r["dimensions"])
        assert r["geometry"]["boundary_candidate_count"]==1
        assert not r["chains"]
        fid=save_review(db,r)
        assert fact_source_review(db,fid)["status"]=="REVIEW_ONLY" and not FactRepository(db).certify_fact(fid)
        bad=copy.deepcopy(r);bad["scale_applied"]=True
        with pytest.raises(ValueError):save_review(db,bad)
        with pytest.raises(ValueError):review_view(db,{**s,"view_bbox":[-1,20,220,240]})
        p.write_bytes(p.read_bytes()+b" ")
        assert fact_source_review(db,fid)["status"]=="HOLD"
    finally:db.close_all_connections()
