import hashlib
import json

import pytest

fitz = pytest.importorskip("fitz")

from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
from src.engine.extractors.pdf_vector_evidence import capture_page_vectors


def test_native_page_paths_and_text_remain_distinct(tmp_path):
    path = tmp_path / "sheet.pdf"
    with fitz.open() as doc:
        p = doc.new_page(width=500, height=300)
        p.insert_text((40, 40), "WRITTEN DIMENSION 2000 mm")
        p.draw_line((20, 70), (40, 70))
        p.draw_rect((100, 100, 120, 130))
        p.set_rotation(90)
        doc.save(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    result = UniversalPdfExtractor(page_backend="pymupdf").extract(str(path))
    assert result.success, result.diagnostics
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    rows = [r for r in result.records if r["type"] == "pdf_page"]
    assert len(rows) == 1 and rows[0]["data"]["page_no"] == 1
    assert "WRITTEN DIMENSION 2000 mm" in rows[0]["data"]["text_content"]
    evidence = json.loads(rows[0]["data"]["metadata"])["native_vector_evidence"]
    assert evidence["rotation_degrees"] == 90 and evidence["status"] == "CAPTURED"
    assert evidence["calibration"] == "UNVERIFIED" and evidence["use"] == "SOURCE_REVIEW_ONLY"
    items = [x for path in evidence["paths"] for x in path["items"]]
    assert ["l", [20, 70], [40, 70]] in items
    assert any(x[0] == "re" and x[1] == [100, 100, 120, 130] for x in items)


def test_limited_capture_reports_review_hold():
    class Page:
        rotation = 0
        cropbox = (0, 0, 100, 100)

        def get_drawings(self, *, extended):
            assert extended
            return [{"type": "s", "items": [("l", (1, 2), (3, 4)), ("l", (5, 6), (7, 8))]}]

    raw, used = capture_page_vectors(Page(), "pymupdf", 2)
    assert used == 2 and raw["status"] == "PARTIAL" and raw["issues"] == ["VECTOR_BUDGET"]
    assert len(raw["paths"][0]["items"]) == 1
    raw, used = capture_page_vectors(Page(), "pymupdf", 0)
    assert used == 0 and raw["status"] == "HOLD"
