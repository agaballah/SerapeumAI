"""Local OCR coverage policy shared by PDF and standalone images.

Use the existing Settings / PDF Processing language selection. No silent
English fallback when required language data is unavailable.
"""
import re
import pytesseract
from src.infra.config.configuration_manager import get_config


def requested_languages():
    return str(get_config().get("pdf_processing.ocr_languages", "eng+ara")).strip()


def require_languages(lang):
    if not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*", lang):
        raise ValueError("Invalid OCR language selection")
    available = set(pytesseract.get_languages(config=""))
    missing = sorted(set(lang.split("+")) - available)
    if missing:
        raise RuntimeError("OCR language data not installed: " + ", ".join(missing))


def recognize(image, lang):
    require_languages(lang)
    return pytesseract.image_to_string(image, lang=lang, timeout=60).strip()


def recognize_evidence(image, lang):
    """Text + exact OCR pixel regions; never infer table cells or certified values."""
    text=recognize(image,lang)
    coverage={"coordinate_space":"rendered_image_pixels_top_left",
              "width":image.width,"height":image.height,
              "status":"OCR_UNVERIFIED","table_structure":"NOT_INFERRED","words":[]}
    try:
        data=pytesseract.image_to_data(image,lang=lang,output_type=pytesseract.Output.DICT,timeout=60)
        words=[]
        for i,raw in enumerate(data["text"]):
            if not str(raw).strip():
                continue
            x,y,w,h=(int(data[k][i]) for k in ("left","top","width","height"))
            if x<0 or y<0 or w<=0 or h<=0 or x+w>image.width or y+h>image.height:
                raise ValueError("Invalid OCR word region")
            words.append({"text":str(raw),"bbox_px":[x,y,x+w,y+h],
                         "confidence_raw":float(data["conf"][i]),
                         "block":int(data["block_num"][i]),"paragraph":int(data["par_num"][i]),
                         "line":int(data["line_num"][i]),"word":int(data["word_num"][i])})
            if len(words)>10000:
                raise ValueError("OCR word region budget exceeded")
        if not words:
            raise ValueError("No OCR word regions")
        coverage["words"]=words
    except Exception as exc:
        # The extracted text is still retained with explicit missing geometry.
        coverage.update({"status":"REGIONS_UNAVAILABLE","reason":str(exc)[:200]})
    return text,coverage

def ready():
    try:
        require_languages(requested_languages())
        return True
    except Exception:
        return False
