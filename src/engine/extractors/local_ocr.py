"""Local OCR coverage policy shared by PDF and standalone images.

Use the existing Settings / PDF Processing language selection. No silent
English fallback when required language data is unavailable.
"""
import re
import os
import subprocess
import csv
import io
import tempfile
from pathlib import Path
import pytesseract
from src.infra.config.configuration_manager import get_config


def requested_languages():
    return str(get_config().get("pdf_processing.ocr_languages", "eng+ara")).strip()


def require_languages(lang):
    if not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*", lang):
        raise ValueError("Invalid OCR language selection")
    if os.name == "nt":
        # pytesseract.get_languages invokes a console process without hiding it.
        # Do not spawn visible Windows terminals while processing a project.
        result = subprocess.run([pytesseract.pytesseract.tesseract_cmd, "--list-langs"],
                                capture_output=True, text=True, encoding="utf-8",
                                timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode not in (0, 1):
            raise RuntimeError("Local OCR language check failed")
        available = {line.strip() for line in result.stdout.splitlines()
                     if re.fullmatch(r"[A-Za-z0-9_]+", line.strip())}
    else:
        available = set(pytesseract.get_languages(config=""))
    missing = sorted(set(lang.split("+")) - available)
    if missing:
        raise RuntimeError("OCR language data not installed: " + ", ".join(missing))


def recognize(image, lang):
    require_languages(lang)
    return pytesseract.image_to_string(image, lang=lang, timeout=60).strip()


def _recognize_text_and_regions(image, lang, timeout=60):
    """Explicit Tesseract output flags; no optional tessdata/configs files."""
    # pytesseract's multi-output helper appends the named "txt" config.
    # Our minimal offline package contains language data, not config files;
    # requesting TSV alone can therefore suppress the text renderer.
    with tempfile.TemporaryDirectory(prefix="serapeum-ocr-") as tmp:
        directory = Path(tmp)
        source = directory / "input.png"
        output = directory / "result"
        image.save(source, format="PNG")
        args = [pytesseract.pytesseract.tesseract_cmd, str(source), str(output),
                "-l", lang, "-c", "tessedit_create_txt=1", "-c", "tessedit_create_tsv=1"]
        options = {"capture_output": True, "timeout": timeout, "check": True}
        if os.name == "nt":
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.run(args, **options)
        return (output.with_suffix(".txt").read_text(encoding="utf-8"),
                output.with_suffix(".tsv").read_text(encoding="utf-8"))


def recognize_evidence(image, lang):
    """Text + exact OCR pixel regions; never infer table cells or certified values."""
    coverage={"coordinate_space":"rendered_image_pixels_top_left",
              "width":image.width,"height":image.height,
              "status":"OCR_UNVERIFIED","table_structure":"NOT_INFERRED","words":[]}
    require_languages(lang)
    try:
        # One hidden OCR invocation for text and regions. Avoid the unhidden
        # get_tesseract_version probe inside image_to_data and a second full OCR.
        text, tsv = _recognize_text_and_regions(image, lang, timeout=60)
    except Exception as exc:
        text=recognize(image,lang)
        coverage.update({"status":"REGIONS_UNAVAILABLE","reason":str(exc)[:200]})
        return text,coverage
    try:
        words=[]
        for row in csv.DictReader(io.StringIO(tsv),delimiter="\t"):
            raw=row["text"]
            if not str(raw).strip():
                continue
            x,y,w,h=(int(row[k]) for k in ("left","top","width","height"))
            if x<0 or y<0 or w<=0 or h<=0 or x+w>image.width or y+h>image.height:
                raise ValueError("Invalid OCR word region")
            words.append({"text":str(raw),"bbox_px":[x,y,x+w,y+h],
                          "confidence_raw":float(row["conf"]),
                          "block":int(row["block_num"]),"paragraph":int(row["par_num"]),
                          "line":int(row["line_num"]),"word":int(row["word_num"])})
            if len(words)>10000:
                raise ValueError("OCR word region budget exceeded")
        if not words:
            raise ValueError("No OCR word regions")
        coverage["words"]=words
    except Exception as exc:
        coverage.update({"status":"REGIONS_UNAVAILABLE","reason":str(exc)[:200]})
    return text.strip(),coverage


def ready():
    try:
        require_languages(requested_languages())
        return True
    except Exception:
        return False
