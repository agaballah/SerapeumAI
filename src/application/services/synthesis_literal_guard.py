"""Narrow fail-closed guard for visible non-governing model summaries.

It checks literal numeric and common engineering unit/value pairs against
provided source text. It does not prove semantic correctness, authorize a
calculation, or make the model a source of truth.
"""
import re
import unicodedata

_NUMBER = r"[+-]?\d+(?:[.,]\d+)*"
_NUM = re.compile(_NUMBER)
_SHA256 = re.compile(r"(?<![0-9a-z])[0-9a-f]{64}(?![0-9a-z])", re.IGNORECASE)
_UNIT = re.compile(
    r"("+_NUMBER+r")\s*(%|mpa|kpa|pa|kn|n|kg|km|mm|cm|m3|m2|m|ft3|ft2|ft|in|psi|bar|"
    r"minutes?|hours?|days?|مم|سم|كم|م3|م2|م|دقائق|دقيقة|ساعات|ساعة|أيام|يوم)(?![\w])",
    re.IGNORECASE,
)

def _normalize(s):
    value=unicodedata.normalize("NFKC",str(s or "")).replace("\u2212","-").replace("٫",".").replace("٬",",")
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c for c in value).casefold()

def _literals(text):
    return set(_NUM.findall(_normalize(text)))

def _units(text):
    return {(n,u.casefold()) for n,u in _UNIT.findall(_normalize(text))}

def validate_visible_synthesis(text, source_texts, source_labels=(), source_versions=()):
    if not text:
        return {"status":"NO_MODEL_SUMMARY"}
    # An exact supplied version identifier is an opaque citation, not
    # engineering data. Strip only complete digest tokens known to have
    # been provided to the model. An unknown 64-hex token remains an
    # explicit hold even if its digits happen to be allowed elsewhere.
    versions={str(x).casefold() for x in source_versions if _SHA256.fullmatch(str(x or ""))}
    normalized=_normalize(text)
    unknown_versions={m.group(0) for m in _SHA256.finditer(normalized)}-versions
    checked=_SHA256.sub(lambda m:" " if m.group(0) in versions else m.group(0), normalized)
    known_numbers=set()
    known_units=set()
    for item in source_texts:
        known_numbers.update(_literals(item))
        known_units.update(_units(item))
    for item in source_labels:
        # Page numbers and selected reference editions may be mentioned, but
        # version hashes, filenames and user query are not evidence of values.
        known_numbers.update(_literals(item))
    unseen_numbers=_literals(checked)-known_numbers
    unseen_units=_units(checked)-known_units
    if unseen_numbers or unseen_units or unknown_versions:
        return {"status":"HELD_UNSUPPORTED_LITERAL","unsupported_number_count":len(unseen_numbers),
                "unsupported_unit_value_count":len(unseen_units),"unsupported_version_count":len(unknown_versions)}
    return {"status":"LITERAL_CHECK_ONLY","semantic_authority":False}
