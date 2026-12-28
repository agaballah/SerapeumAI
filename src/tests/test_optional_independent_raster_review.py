"""Optional reviewer remains protected, explicit and fail-closed."""
import hashlib,sys,subprocess
from pathlib import Path
from PIL import Image
import pytest
from src.infra.services.document_reader_process import execute_document_review
from src.application.services.source_recovery import query_independent_raster_review
from src.workers.document_review_operations import validate_operation

def test_frozen_independent_ocr_not_admitted(monkeypatch):
    monkeypatch.setattr(sys,"frozen",True,raising=False)
    with pytest.raises(ValueError,match="not qualified"):
        query_independent_raster_review(None,"invalid",1)

def test_actual_oversize_frame_held_before_inference(tmp_path):
    image=tmp_path/"oversized.png"
    Image.new("1",(6000,6000)).save(image)
    sha=hashlib.sha256(image.read_bytes()).hexdigest()
    with pytest.raises(ValueError,match="bounded full-frame"):
        execute_document_review(image,sha,{"kind":"raster_independent_ocr","page":1},suffix=".png",timeout=60)

def test_operation_exact_args():
    validate_operation("raster_operation",{"kind":"raster_independent_ocr","page":1})
    for op in ({"kind":"raster_independent_ocr","page":1,"model_path":"not-allowed"},{"kind":"raster_independent_ocr","page":0}):
        with pytest.raises(ValueError):validate_operation("raster_operation",op)

def test_existing_source_reader_network_guard_in_child():
    # Socket guard is intentionally Python defense in depth, not OS-level
    # proof. Use localhost only; guard must reject before connection.
    code="""from src.workers.document_reader_worker import _source_process_limits
import socket
_source_process_limits('raster_operation')
try:socket.create_connection(('127.0.0.1',1))
except OSError as e:assert str(e)=='Document reader networking disabled'
else:raise AssertionError('unexpected networking')
"""
    subprocess.run([sys.executable,"-c",code],cwd=Path(__file__).resolve().parents[2],check=True,timeout=10)
