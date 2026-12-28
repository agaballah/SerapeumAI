"""Mounted review of persisted alternatives without supplying them to a model."""
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
from PIL import Image

from src.engine.extractors import local_ocr
from src.tests.test_real_legacy_office import run_ingest
from src.application.services.mounted_chat_runtime import run_mounted_chat_query

def test_candidate_review_current_source_and_no_fact_promotion(tmp_path,monkeypatch):
    p=tmp_path/"chart.png"
    Image.new("RGB",(100,80),"white").save(p)
    def word(text,box,n=1):
        return {"text":text,"bbox_px":box,"block":1,"paragraph":1,"line":1,"word":n}
    primary={"status":"OCR_UNVERIFIED","width":100,"height":80,"words":[word("800",[10,10,25,20])]}
    candidate={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"original_image_pixels_top_left",
               "width":100,"height":80,"passes":[{"status":"UNVERIFIED","angle_degrees":0,"psm":6,
               "strategy":"SOURCE_LINE_ATLAS","words":[word("900",[10,10,25,20])]}]}
    monkeypatch.setattr(local_ocr,"recognize_evidence",lambda *a:("800",primary))
    monkeypatch.setattr(local_ocr,"recognize_image_candidates",lambda *a:candidate)
    # Mocked OCR must stay in this test process; real mounted reader tests use the protected worker.
    with patch("src.infra.services.document_reader_process.should_use_worker",return_value=False):
        db=run_ingest(tmp_path,[p])
    try:
        ctl=SimpleNamespace(active_project_id="offline",db=db,orchestrator=None,job_manager=None)
        query='Review OCR "900" in "chart.png"'
        result=run_mounted_chat_query(ctl,query)
        assert result["mode"]=="answered" and result["supporting_only"],result
        assert "PRIMARY: 800" in result["answer"] and "900" in result["answer"]
        report=result["raster_observation_review"]
        assert report["hits"][0]["bbox_px"]==[10,10,25,20] and not report["can_govern_truth"]
        assert result["citations"][0]["authority"]=="support_only"
        assert not db.search_current_evidence("900","offline")
        assert run_mounted_chat_query(ctl,'Review OCR "0" in "chart.png"')["mode"]=="refused"
        assert run_mounted_chat_query(ctl,'Review OCR "900" in "other.png"')["mode"]=="refused"
        version=db.execute("SELECT archive_relpath FROM file_versions").fetchone()
        (Path(db.root_dir)/version[0]).write_bytes(b"corrupt")
        assert run_mounted_chat_query(ctl,query)["mode"]=="refused"
    finally:
        db.close_all_connections()


def test_localized_review_lane_exposed_without_promoting_it():
    import pytest
    from src.application.services.raster_observation_review import _reviewable_image_pass
    h="a"*64
    p={"status":"OCR_CANDIDATES_UNVERIFIED","schema":"localized-line-ocr/v1",
       "strategy":"SOURCE_LOCALIZED_LINES","authority":"OCR_REVIEW_ONLY",
       "coordinate_space":"original_image_pixels_top_left","width":100,"height":80,
       "rgb_pixel_sha256":h,"words":[]}
    assert _reviewable_image_pass(p,100,80,h)
    with pytest.raises(ValueError,match="identity mismatch"):
        _reviewable_image_pass(p,100,80,"b"*64)
    assert not _reviewable_image_pass(dict(p,status="HOLD"),100,80)


def test_localized_regions_cannot_form_fabricated_phrase():
    from src.application.services.raster_observation_review import _matches
    words=[{"text":"SERVICE","region_id":"0:1"},{"text":"COUNTER","region_id":"0:2"}]
    assert not list(_matches(words,"service counter"))
    assert list(_matches(words,"counter"))==[[words[1]]]
