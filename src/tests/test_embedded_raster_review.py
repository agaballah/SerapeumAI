"""Boundary controls for selected embedded raster OCR; no repeated real OCR."""
import hashlib
import pytest
from src.application.services.embedded_raster_review import review_key
from src.workers.document_review_operations import validate_operation
from src.infra.services.document_reader_process import _validate_review_operation
from src.engine.extractors.base import ExtractionResult
def test_exact_key_and_operation_scope():
 s="a"*64;other="b"*64
 assert review_key(s,"picture:a")!=review_key(other,"picture:a")
 assert review_key(s,"picture:a")!=review_key(s,"picture:b")
 assert len(review_key(s,"picture:a"))==21
 validate_operation("raster_operation",{"kind":"raster_primary_ocr","page":1,"language":"eng+ara"})
 for op in ({"kind":"raster_primary_ocr","page":2,"language":"eng"},{"kind":"raster_primary_ocr","page":1,"language":"eng/../../secret"},{"kind":"raster_primary_ocr","page":1,"language":"eng","path":"x"}):
    with pytest.raises(ValueError):validate_operation("raster_operation",op)

def fixture():
 s="a"*64;h="b"*64;op={"kind":"raster_primary_ocr","page":1,"language":"eng"}
 raw={"status":"DECODED_SOURCE_COORDINATE_RECEIPT","frame":1,"format":"PNG","authored_size_px":[3,2],"decoded_size_px":[3,2],"decoded_mode":"RGB","decoded_pixel_sha256":h}
 payload={"source_sha256":s,"page":1,"count":1,"language":"eng","can_govern_truth":False,"visible_text_complete":False,"raster_source_receipt":raw,"ocr_canvas_receipt":None,"review_rgb_sha256":h,
          "ocr_regions":{"status":"OCR_UNVERIFIED","coordinate_space":"rendered_image_pixels_top_left","width":3,"height":2,"words":[{"text":"1","bbox_px":[0,0,1,1],"confidence_raw":40.0}]},"text":"1"}
 req={"operation":op,"context":{"source_sha256":s}}
 result=ExtractionResult(records=[{"type":"document_review_result","data":{"source_sha256":s,"operation":op,"payload":payload,"pixels":None}}],metadata={"operation_status":"OK"},success=True)
 return req,result,payload
def test_protected_receipt_exact_controls(tmp_path):
 req,result,p=fixture();_validate_review_operation(tmp_path,req,result)
 for change in (lambda p:p.update(can_govern_truth=True),lambda p:p.update(source_sha256="c"*64),lambda p:p["ocr_regions"]["words"][0].update(bbox_px=[0,0,4,1]),lambda p:p.update(review_rgb_sha256="c"*64),lambda p:p.update(count=2),lambda p:p.update(language="ara"),lambda p:p.update(text="a"*200001)):
    req,result,p=fixture();change(p)
    with pytest.raises(ValueError):_validate_review_operation(tmp_path,req,result)
