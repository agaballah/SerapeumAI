"""Narrow fail-closed guard for visible non-governing model summaries.

It checks literal numeric and common engineering unit/value pairs against
provided source text. It does not prove semantic correctness, authorize a
calculation, or make the model a source of truth.
"""
import re
import unicodedata

_NUMBER = r"[+-]?\d+(?:[.,]\d+)*"
_NUM = re.compile(_NUMBER)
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

def validate_visible_synthesis(text, source_texts, source_labels=()):
    if not text:
        return {"status":"NO_MODEL_SUMMARY"}
    known_numbers=set()
    known_units=set()
    for item in source_texts:
        known_numbers.update(_literals(item))
        known_units.update(_units(item))
    for item in source_labels:
        # Page numbers and selected reference editions may be mentioned, but
        # version hashes, filenames and user query are not evidence of values.
        known_numbers.update(_literals(item))
    unseen_numbers=_literals(text)-known_numbers
    unseen_units=_units(text)-known_units
    if unseen_numbers or unseen_units:
        return {"status":"HELD_UNSUPPORTED_LITERAL","unsupported_number_count":len(unseen_numbers),
                "unsupported_unit_value_count":len(unseen_units)}
    return {"status":"LITERAL_CHECK_ONLY","semantic_authority":False}
