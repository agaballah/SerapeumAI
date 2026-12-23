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
    with pytest.raises(IndexError, match="exact archived PDF has 3 pages"):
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


def test_inspector_preview_uses_exact_archived_revision_and_preserves_page_on_hold(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from src.infra.persistence.original_archive import capture_original, resolve_archive
    from src.ui.panels import file_detail_panel

    live = tmp_path / "drawing.pdf"
    archive_root = tmp_path / "project-db"
    with fitz.open() as original:
        original.new_page(width=300, height=220).draw_rect(fitz.Rect(0, 0, 300, 220), fill=(1, 0, 0))
        original.new_page(width=300, height=220).draw_rect(fitz.Rect(0, 0, 300, 220), fill=(0, 0, 1))
        original.save(live)
    digest, relative, *_ = capture_original(live, archive_root)
    with fitz.open() as current:
        current.new_page(width=300, height=220).draw_rect(fitz.Rect(0, 0, 300, 220), fill=(0, 1, 0))
        current.save(live)
    live_digest = hashlib.sha256(live.read_bytes()).hexdigest()
    assert live_digest != digest

    statuses, images, measurement_packs = [], [], []
    monkeypatch.setattr(file_detail_panel.ctk, "CTkImage", lambda **values: values["light_image"])
    control = SimpleNamespace(
        db=SimpleNamespace(root_dir=archive_root), file_version_id=digest,
        _source_version={"sha256": digest, "archive_relpath": relative, "file_ext": ".pdf",
                         "source_path": str(live)},
        _pdf_preview_backend="pdfium", _preview_page=1,
        measure_pdf_button=SimpleNamespace(
            winfo_manager=lambda: "pack" if measurement_packs else "",
            pack=lambda **values: measurement_packs.append(values),
        ),
        written_pdf_button=SimpleNamespace(winfo_manager=lambda: "pack"),
        original_status=SimpleNamespace(configure=lambda **values: statuses.append(values["text"])),
        original_image=SimpleNamespace(configure=lambda **values: images.append(values.get("image"))),
    )
    render=file_detail_panel.FileDetailPanel._render_original
    render(control, 1)
    assert control._preview_page == 2 and "Page 2/2" in statuses[-1]
    assert digest[:12] in statuses[-1] and images[-1].getpixel((60, 60)) == (0, 0, 255)
    render(control, 1)
    assert control._preview_page == 2 and "Page 3 unavailable" in statuses[-1]
    assert measurement_packs == [{"side": "left", "padx": 4}]
    assert len(images) == 1  # Out-of-range navigation does not drop the valid preview.
    resolve_archive(archive_root, digest, relative).unlink()
    render(control, 0)
    assert "failed SHA-256 verification" in statuses[-1] and images[-1] is None
    assert hashlib.sha256(live.read_bytes()).hexdigest() == live_digest


def test_candidate_pdf_processor_keeps_native_rectangle_coordinate_space_separate(tmp_path):
    from src.document_processing.pdf_processor import PDFProcessor
    from src.infra.adapters.pdfium_page_reader import candidate_native_text_regions

    source=tmp_path/"positions.pdf"
    with fitz.open() as doc:
        p=doc.new_page(width=300,height=230)
        p.insert_text((40,60),"ANCHOR ALPHA")
        q=doc.new_page(width=300,height=230)
        q.insert_text((120,150),"ANCHOR BRAVO")
        q.set_rotation(90)
        doc.save(source)
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    existing=PDFProcessor().process(str(source),"positions.pdf",str(tmp_path/"existing"))
    candidate=PDFProcessor(text_region_backend="pdfium").process(
        str(source),"positions.pdf",str(tmp_path/"candidate"))
    assert existing["bbox_records"] and "candidate_native_text_regions" not in existing
    assert candidate["bbox_records"] is None and candidate["candidate_region_hold"] is None
    pages=candidate["candidate_native_text_regions"]
    assert [p["page_index"] for p in pages] == [0, 1]
    assert [p["page_rotation"] for p in pages] == [0, 90]
    assert all(p["coordinate_space"] == "pdf_user_points_bottom_left" for p in pages)
    assert "ALPHA" in " ".join(r["text"] for r in pages[0]["regions"])
    assert "BRAVO" in " ".join(r["text"] for r in pages[1]["regions"])
    left, bottom, right, top=pages[0]["regions"][0]["bbox"]
    assert 35 < left < right < 250 and 150 < bottom < top < 210
    with pytest.raises(ValueError, match="region budget"):
        candidate_native_text_regions(source,max_pages=2,max_regions=1)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest


def test_pdf_reader_build_marker_is_not_a_project_setting(tmp_path, monkeypatch):
    import sys
    from src.infra.config.pdf_backend import application_pdf_backend

    monkeypatch.setenv("SERAPEUM_PDF_BACKEND", "pdfium")
    assert application_pdf_backend() == "pymupdf"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert application_pdf_backend() == "pymupdf"
    marker = tmp_path / "serapeum_pdf_backend.txt"
    marker.write_text("pdfium\n", encoding="ascii")
    assert application_pdf_backend() == "pdfium"
    assert UniversalPdfExtractor()._page_backend == "pdfium"
    marker.write_text("unknown", encoding="ascii")
    with pytest.raises(RuntimeError, match="Invalid PDF reader"):
        application_pdf_backend()


@pytest.mark.parametrize("backend", ["pymupdf", "pdfium"])
def test_annotation_only_pdf_is_held_not_empty(tmp_path, backend):
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject

    path = tmp_path / "interactive.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=220)
    page = writer.add_blank_page(width=300, height=220)
    # Simulated annotation declaration to test routing only. Actual publisher
    # WBDG 3D payloads are independently checked by the public corpus gate.
    annotation = DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"),
        NameObject("/Subtype"): NameObject("/3D"),
    })
    page[NameObject("/Annots")] = ArrayObject([annotation])
    with path.open("wb") as stream:
        writer.write(stream)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    result = UniversalPdfExtractor(page_backend=backend).extract(str(path))
    assert result.success and result.metadata["partial"] is True
    assert result.metadata["page_composition_counts"]["empty"] == 1
    assert result.metadata["page_composition_counts"]["interactive"] == 1
    assert result.metadata["pdf_annotation_holds"][0]["types"] == ["/3D"]
    records = [r["data"] for r in result.records if r["type"] == "pdf_page"]
    assert json.loads(records[0]["metadata"])["evidence_quality"] == "EMPTY"
    second = json.loads(records[1]["metadata"])
    assert second["evidence_quality"] == "ANNOTATION_UNVERIFIED"
    assert second["native_annotation_hold"]["status"] == "SOURCE_REVIEW_REQUIRED"
    assert not result.metadata["ocr_holds"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
