"""Compare a candidate local PDF reader with the current one; no product switch."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def probe(font: Path, tessdata: Path) -> dict:
    import importlib.metadata
    import fitz
    from PIL import Image, ImageDraw, ImageFont
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    from reportlab.pdfgen import canvas

    with tempfile.TemporaryDirectory(prefix="serapeum-pdf-probe-") as scratch:
        root = Path(scratch)
        raster = Image.new("RGB", (1170, 320), "white")
        draw = ImageDraw.Draw(raster)
        draw.text((1040, 25), "المساحة ٨٧٥", font=ImageFont.truetype(str(font), 78),
                  fill="black", anchor="ra", direction="rtl", language="ar")
        draw.text((120, 185), "SCAN REFERENCE 875", fill="black",
                  font=ImageFont.truetype("DejaVuSans.ttf", 64))
        raster_path = root / "scan.png"
        raster.save(raster_path)
        pdf_path = root / "mixed.pdf"
        marker = "NATIVE TEXT CONTROL - AREA 45 m2"
        file = canvas.Canvas(str(pdf_path), pagesize=(600, 500), invariant=1)
        file.drawString(50, 455, marker)
        file.drawImage(str(raster_path), 40, 80, width=520, height=142)
        file.showPage()
        file.setPageRotation(90)
        file.rect(30, 30, 150, 90)
        file.showPage()
        file.save()
        archived = sha256(pdf_path)

        with fitz.open(pdf_path) as current, pdfium.PdfDocument(pdf_path) as candidate:
            assert len(current) == len(candidate) == 2
            assert current[0].get_text().strip() == candidate[0].get_textpage().get_text_range().strip() == marker
            assert not candidate[1].get_textpage().get_text_range().strip()
            assert len(candidate[0].get_textpage().get_charbox(0)) == 4
            assert len(current[0].get_image_info()) == len(list(candidate[0].get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]))) == 1
            assert current[1].get_drawings()
            assert list(candidate[1].get_objects(filter=[raw.FPDF_PAGEOBJ_PATH]))
            assert current[1].rotation == candidate[1].get_rotation() == 90
            first = root / "current.png"
            second = root / "candidate.png"
            current[0].get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False).save(first)
            candidate[0].render(scale=2.5).to_pil().save(second)
        assert Image.open(first).size == Image.open(second).size == (1500, 1250)
        outputs = {}
        for name, image in (("current", first), ("candidate", second)):
            outputs[name] = subprocess.run(
                ["tesseract", str(image), "stdout", "--tessdata-dir", str(tessdata), "-l", "ara+eng"],
                check=True, capture_output=True, text=True, timeout=45,
                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
            ).stdout
        assert all("المساحة" in text and "SCAN REFERENCE 875" in text for text in outputs.values())
        assert outputs["current"] == outputs["candidate"]
        assert sha256(pdf_path) == archived
        return {
            "candidate": importlib.metadata.version("pypdfium2"),
            "current": importlib.metadata.version("pymupdf"),
            "fixture": "generated native / mixed bilingual scan / vector rotation",
            "source_sha256": archived,
            "native_text_and_page_attribution": "same",
            "first_character_box_available": True,
            "mixed_page_render_and_ocr": "same observed text on both",
            "arabic_indic_875_recognized": "٨٧٥" in outputs["candidate"],
            "vector_only_rotation": 90,
            "limit": "Synthetic source feasibility only. No Windows packaging, full location parity, or product-reader qualification.",
        }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--arabic-font", type=Path, required=True)
    cli.add_argument("--tessdata-dir", type=Path, required=True)
    cli.add_argument("--fhwa-errata", type=Path, help="Optional exact 2026-10-16 FHWA FP-24 Errata PDF")
    args = cli.parse_args()
    evidence = probe(args.arabic_font, args.tessdata_dir)
    if args.fhwa_errata:
        import fitz
        import pypdfium2 as pdfium

        expected = "0221c87196cdcf69dda2bc6caee441c2b4d7a7e77e712118f6bf52cf8ad2fb77"
        assert sha256(args.fhwa_errata) == expected, "Not the pinned FHWA errata source"
        with fitz.open(args.fhwa_errata) as current, pdfium.PdfDocument(args.fhwa_errata) as candidate:
            assert len(current) == len(candidate) == 26
            expected_page = " ".join(current[1].get_text().split())
            actual_page = " ".join(candidate[1].get_textpage().get_text_range().split())
            assert "109.02(d)(1)(a)" in expected_page and "horizontal distance along" in expected_page
            assert actual_page == expected_page
            assert candidate[1].render(scale=1).to_pil().size == (612, 792)
        assert sha256(args.fhwa_errata) == expected
        evidence["public_native_fixture"] = {
            "sha256": expected, "page": 2, "normalized_native_text": "same",
            "limit": "One exact PDF page; not applicability or acceptance for engineering use.",
        }
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
