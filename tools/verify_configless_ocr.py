"""Reproduce the offline OCR failure using actual language files, no configs.

Run against a local or staged executable. Does not download or install anything.
This verifies source extraction with the selected executable, not full product GUI.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw, ImageFont
from src.engine.extractors import local_ocr
from src.engine.extractors.image_extractor import ImageExtractor


def verify(executable, data, font, languages):
    executable = executable.resolve(strict=True)
    data = data.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="serapeum-ocr-proof-") as tmp:
        root = Path(tmp)
        minimal = root / "tessdata"
        minimal.mkdir()
        hashes = {}
        for lang in languages.split("+"):
            trained = data / (lang + ".traineddata")
            target = minimal / trained.name
            shutil.copy2(trained, target)
            hashes[lang] = hashlib.sha256(target.read_bytes()).hexdigest()
        fixture = root / "fixture.png"
        image = Image.new("RGB", (750, 170), "white")
        ImageDraw.Draw(image).text((30, 35), "SCAN ONLY",
                                   font=ImageFont.truetype(str(font), 72), fill="black")
        image.save(fixture)
        with patch.dict(os.environ, {"TESSDATA_PREFIX": str(minimal)}), \
             patch.object(local_ocr.pytesseract.pytesseract, "tesseract_cmd", str(executable)), \
             patch.object(local_ocr, "requested_languages", return_value=languages):
            result = ImageExtractor().extract(str(fixture))
        assert result.success and not result.metadata["partial"], result.metadata
        assert not result.metadata["ocr_holds"] and result.metadata["ocr_unverified_pages"] == [1]
        page = result.records[0]["data"]
        assert " ".join(page["text_content"].split()) == "SCAN ONLY", page["text_content"]
        assert page["metadata"]["evidence_quality"] == "OCR_UNVERIFIED"
        regions = page["metadata"]["ocr_regions"]
        assert regions["status"] == "OCR_UNVERIFIED" and regions["table_structure"] == "NOT_INFERRED"
        assert [w["text"] for w in regions["words"]] == ["SCAN", "ONLY"], regions
        assert all(0 <= w["bbox_px"][0] < w["bbox_px"][2] <= 750 and
                   0 <= w["bbox_px"][1] < w["bbox_px"][3] <= 170 for w in regions["words"])
        return {"status":"PASS", "languages":languages, "language_hashes":hashes,
                "executable_sha256":hashlib.sha256(executable.read_bytes()).hexdigest(),
                "configs_present":False, "exact_text":True, "word_count":2,
                "words":regions["words"], "fact_authority":"REVIEW_ONLY"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    parser.add_argument("tessdata", type=Path)
    parser.add_argument("font", type=Path)
    parser.add_argument("--languages", default="eng+ara")
    args = parser.parse_args()
    print(json.dumps(verify(args.executable, args.tessdata, args.font, args.languages), indent=2))
