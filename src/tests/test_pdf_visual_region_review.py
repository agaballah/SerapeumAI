"""Exact source crop and candidate fact; never quantity/certification."""
from pathlib import Path
from unittest.mock import patch
import pytest
from reportlab.pdfgen import canvas
from src.application.services.pdf_visual_region_review import preview_frame,review_region,save_review
from src.application.services.fact_source_review import fact_source_review
from src.domain.facts.repository import FactRepository
from src.infra.persistence.original_archive import sha256_file
from src.tests.test_real_legacy_office import run_ingest
from src.workers.document_review_operations import validate_operation

def test_visual_operation_boundary():
    op={"kind":"pdf_visual_region","page":1,"region":[1,2,10,20],"rotation":0,"psm":7,"language":"eng"}
    validate_operation("pdf_operation",op)
    for change in ({"region":[4,2,1,20]},{"rotation":45},{"psm":11},{"language":"eng;bad"},{"other":True}):
        with pytest.raises(ValueError):validate_operation("pdf_operation",{**op,**change})

def test_actual_source_crop_and_fact(tmp_path):
    p=tmp_path/"original.pdf";c=canvas.Canvas(str(p),pagesize=(300,200))
    c.setFont("Helvetica",12);c.drawString(20,100,"FRAME 182 LBS")
    c.showPage();c.save()
    with patch("src.infra.config.pdf_backend.application_pdf_backend",return_value="pdfium"),patch("src.engine.extractors.local_ocr.requested_languages",return_value="eng"):
        db=run_ingest(tmp_path,[p],deferred_count=1)
    try:
        vid=sha256_file(p);row,frame,image=preview_frame(db,vid,1);image.close()
        assert frame["crop_pdf_space"]==[0,0,300,200]
        crop,r=review_region(db,vid,1,[15,94,150,117],language="eng");crop.close()
        assert r["status"]=="OCR_REVIEW_ONLY" and not r["can_govern_truth"] and not r["can_govern_quantity"]
        rotated,rr=review_region(db,vid,1,[15,94,150,117],language="eng",rotation=90)
        assert rr["original_crop_rgb_sha256"]==r["original_crop_rgb_sha256"] and list(rotated.size)==list(reversed(r["oriented_crop_size_px"]))
        rotated.close()
        assert r["ocr_status"] in ("UNVERIFIED","HOLD")
        if r["ocr_status"]=="UNVERIFIED":assert "182" in r["text"]
        fid=save_review(db,r,"FRAME 182 LBS")
        assert fact_source_review(db,fid)["status"]=="REVIEW_ONLY"
        assert not FactRepository(db).certify_fact(fid)
        forged={**r,"original_crop_rgb_sha256":"0"*64}
        with pytest.raises(ValueError):save_review(db,forged,"FRAME 182 LBS")
        old=p.read_bytes();p.write_bytes(old+b" ")
        assert fact_source_review(db,fid)["status"]=="HOLD"
    finally:db.close_all_connections()
