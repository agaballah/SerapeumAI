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
import math
import time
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


def _recognize_text_and_regions(image, lang, timeout=60, psm=None):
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
        if psm is not None:
            args += ["--psm", str(psm)]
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
        coverage["words"]=_parse_regions(tsv,image.width,image.height)
    except Exception as exc:
        coverage.update({"status":"REGIONS_UNAVAILABLE","reason":str(exc)[:200]})
    return text.strip(),coverage


def _parse_regions(tsv,width,height):
    words=[]
    for row in csv.DictReader(io.StringIO(tsv),delimiter="\t"):
        raw=row["text"]
        if not str(raw).strip():
            continue
        x,y,w,h=(int(row[k]) for k in ("left","top","width","height"))
        if x<0 or y<0 or w<=0 or h<=0 or x+w>width or y+h>height:
            raise ValueError("Invalid OCR word region")
        words.append({"text":str(raw),"bbox_px":[x,y,x+w,y+h],
                      "confidence_raw":float(row["conf"]),
                      "block":int(row["block_num"]),"paragraph":int(row["par_num"]),
                      "line":int(row["line_num"]),"word":int(row["word_num"])})
        if len(words)>10000:
            raise ValueError("OCR word region budget exceeded")
    if not words:
        raise ValueError("No OCR word regions")
    return words


def _map_candidate_box(box,original_size,scaled_size,rotated_size,angle):
    """Inverse rotate about the image center; return a source-pixel polygon."""
    ow,oh=original_size
    sw,sh=scaled_size
    rw,rh=rotated_size
    c,s=math.cos(math.radians(angle)),math.sin(math.radians(angle))
    points=[]
    for x,y in ((box[0],box[1]),(box[2],box[1]),(box[2],box[3]),(box[0],box[3])):
        u,v=x-rw/2,y-rh/2
        X=(c*u-s*v+sw/2)*ow/sw
        Y=(s*u+c*v+sh/2)*oh/sh
        points.append([round(X,3),round(Y,3)])
    # Rotation adds white canvas. Do not assert words wholly outside the source.
    x0,y0=max(0.,min(p[0] for p in points)),max(0.,min(p[1] for p in points))
    x1,y1=min(float(ow),max(p[0] for p in points)),min(float(oh),max(p[1] for p in points))
    if x1<=x0 or y1<=y0:
        return None
    return [round(x0,3),round(y0,3),round(x1,3),round(y1,3)],points


def recognize_image_candidates(image,lang,budget_seconds=50):
    """Supplement sparse/rotated technical labels as unverified candidates.

    Keep the configured-language baseline untouched. When English was selected,
    an English-only alternative reduces cross-script symbol confusion. Never
    convert an alternate recognition to a fact or concatenate it into the
    baseline text. Every result has its own pass and source-pixel coordinates.
    """
    require_languages(lang)
    from PIL import Image
    review_lang="eng" if "eng" in lang.split("+") else lang
    w,h=image.size
    factor=min(2.0 if max(w,h)<=1800 else 1.0, math.sqrt(12_000_000/(w*h)))
    sw,sh=max(1,round(w*factor)),max(1,round(h*factor))
    scaled=image.resize((sw,sh),Image.Resampling.LANCZOS) if (sw,sh)!=(w,h) else image
    result={"status":"OCR_CANDIDATES_UNVERIFIED","coordinate_space":"original_image_pixels_top_left",
            "baseline_unchanged":True,"width":w,"height":h,"passes":[]}
    start=time.monotonic()
    modes=[(0,11),(0,3),(90,11),(-90,11),(-30,11),(30,11)]
    for angle,psm in modes:
        remaining=budget_seconds-(time.monotonic()-start)
        info={"angle_degrees":angle,"psm":psm,"languages":review_lang,"scaled_size":[sw,sh],
              "status":"UNVERIFIED","words":[]}
        result["passes"].append(info)
        if remaining<1:
            info.update(status="NOT_RUN",reason="Candidate time budget exhausted")
            continue
        rotated=scaled.rotate(angle,expand=True,fillcolor="white",resample=Image.Resampling.BICUBIC) if angle else scaled
        # PIL expands to accommodate all corners; cap candidate work independently.
        if rotated.width*rotated.height>24_000_000:
            info.update(status="NOT_RUN",reason="Expanded image exceeds candidate pixel budget")
            continue
        try:
            _,tsv=_recognize_text_and_regions(rotated,review_lang,timeout=min(15,remaining),psm=psm)
            for word in _parse_regions(tsv,*rotated.size):
                mapped=_map_candidate_box(word["bbox_px"],(w,h),(sw,sh),rotated.size,angle)
                if mapped is not None:
                    box,polygon=mapped
                    info["words"].append({**word,"bbox_px":box,"source_polygon_px":polygon})
            if not info["words"]:
                info.update(status="NO_WORDS")
        except Exception as exc:
            info.update(status="UNAVAILABLE",reason=str(exc)[:200])
    return result


def ready():
    try:
        require_languages(requested_languages())
        return True
    except Exception:
        return False
