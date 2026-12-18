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
    return pytesseract.image_to_string(image, lang=lang).strip()


def ready():
    try:
        require_languages(requested_languages())
        return True
    except Exception:
        return False
