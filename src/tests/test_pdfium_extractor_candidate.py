"""PDFium must not weaken page-bound provenance or OCR holds."""
import hashlib
import json

import pytest

pdfium = pytest.importorskip("pypdfium2")
fitz = pytest.importorskip("fitz")
from PIL import Image

from src.engine.extractors import local_ocr, pdf_extractor
from src.engine.extractors.pdf_extractor import UniversalPdfExtractor


def test_candidate_preserves_native_page_boundary_and_unverified_mixed_hold(tmp_path, monkeypatch):
    scan = tmp_path / "scan.png"
    Image.new("RGB", (200, 90), "gray").save(scan)
    path = tmp_path / "intake.pdf"
    with fitz.open() as source:
        source.new_page(width=300, height=220).insert_text((20, 40), "NATIVE PAGE ONE 45 m2")
        mixed = source.new_page(width=300, height=220)
        mixed.insert_text((20, 40), "MIXED PAGE TWO 125 mm")
        mixed.insert_image(fitz.Rect(20, 65, 220, 155), filename=str(scan))
        source.new_page(width=300, height=220)
        source.save(path)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    monkeypatch.setattr(local_ocr, "requested_languages", lambda: "eng+ara")

    def fake_ocr(image, language):
        assert image.width >= 300 and image.height >= 220 and language == "eng+ara"
        return "SCAN MARKER (not verified)", {"status": "OCR_UNVERIFIED", "words": []}

    monkeypatch.setattr(local_ocr, "recognize_evidence", fake_ocr)
    current = UniversalPdfExtractor().extract(str(path), {"doc_id": "A"})
    candidate = UniversalPdfExtractor(page_backend="pdfium").extract(str(path), {"doc_id": "A"})
    assert current.success and candidate.success
    assert current.metadata["pdf_page_backend"] == "pymupdf"
    assert candidate.metadata["pdf_page_backend"] == "pdfium"
    def pages(result):
        return [(r["data"]["page_no"], r["data"]["text_content"], json.loads(r["data"]["metadata"]))
                for r in result.records if r["type"] == "pdf_page"]
    old, new = pages(current), pages(candidate)
    assert [(r[0], r[1]) for r in old] == [(r[0], r[1]) for r in new]
    assert [r[2]["composition"] for r in new] == ["vector", "combined", "empty"]
    assert [r[2]["evidence_quality"] for r in new] == ["NATIVE", "OCR_UNVERIFIED", "EMPTY"]
    assert new[1][2]["ocr_regions"]["pdf_page_rect_points"] == [0, 0, 300, 220]
    from src.infra.adapters.pdfium_page_reader import render_reference_preview
    preview, count = render_reference_preview(path, 2)
    assert count == 3 and preview.width <= 540 and preview.height <= 460
    with pytest.raises(ValueError, match="exact archived PDF has 3 pages"):
        render_reference_preview(path, 4)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before

    def missing_ocr(_image, _language):
        raise RuntimeError("OCR language data not installed: ara")

    monkeypatch.setattr(local_ocr, "recognize_evidence", missing_ocr)
    monkeypatch.setattr(pdf_extractor, "fitz", None)
    blocked = UniversalPdfExtractor().extract(str(path), {"doc_id": "A"})
    assert not blocked.success and "no silent backend switch" in blocked.diagnostics[0]
    result = UniversalPdfExtractor(page_backend="pdfium").extract(str(path), {"doc_id": "A"})
    assert result.success and result.metadata["partial"]
    held = pages(result)[1]
    assert held[2]["evidence_quality"] == "OCR_REQUIRED"
    assert "MIXED PAGE TWO" in held[1] and "SCAN MARKER" not in held[1]
