"""Bounded source-glyph recognition candidates for unmapped embedded TrueType fonts.

Literal CID/GID and original font bytes remain authoritative source observations;
a visual comparison with independently pinned reference fonts is never a Unicode
map, a governing fact, or a reason to change the archived PDF.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import math
import struct

MAX_FONT_BYTES = 4 * 1024 * 1024
MAX_GLYPHS = 256
MAX_TABLES = 128
MAX_REFERENCES = 8
MAX_ALPHABET = 192
EM_PIXELS = 64
CANVAS = 96
BASELINE = 70
LEFT = 6
SCHEMA = "pdf-missing-unicode-glyph-review/v1"


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _checksum(data: bytes) -> int:
    data += b"\0" * (-len(data) % 4)
    return sum(w[0] for w in struct.iter_unpack(">I", data)) & 0xffffffff


def _read_sfnt(data: bytes) -> tuple[dict[bytes, bytes], int]:
    if not isinstance(data, bytes) or not 12 <= len(data) <= MAX_FONT_BYTES or data[:4] != b"\0\1\0\0":
        raise ValueError("Unsupported or oversized embedded TrueType font.")
    n = struct.unpack_from(">H", data, 4)[0]
    if not 1 <= n <= MAX_TABLES or 12 + 16 * n > len(data):
        raise ValueError("Invalid TrueType table directory.")
    tables = {}
    spans = []
    for i in range(n):
        tag, _, off, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        if tag in tables or off < 12 + 16 * n or off > len(data) or length > len(data) - off:
            raise ValueError("Malformed embedded TrueType table.")
        if length:
            spans.append((off, off + length))
        tables[tag] = data[off:off + length]
    spans.sort()
    if any(a[1] > b[0] for a, b in zip(spans, spans[1:])):
        raise ValueError("Overlapping embedded font tables.")
    for tag in (b"head", b"maxp", b"hhea", b"hmtx", b"loca", b"glyf"):
        if tag not in tables:
            raise ValueError("Only embedded TrueType outline fonts are supported.")
    if len(tables[b"head"]) < 54 or len(tables[b"maxp"]) < 6:
        raise ValueError("Incomplete TrueType header.")
    glyph_count = struct.unpack_from(">H", tables[b"maxp"], 4)[0]
    if not glyph_count:
        raise ValueError("Missing glyph inventory.")
    return tables, glyph_count


def _search_parameters(n: int, width: int) -> tuple[int, int, int]:
    e = n.bit_length() - 1
    s = width * (1 << e)
    return s, e, n * width - s


def _synthetic_cmap(ids: list[int]) -> bytes:
    """Map private-use labels to known GIDs in an in-memory analysis font only."""
    starts = [0xe000 + i for i in range(len(ids))] + [0xffff]
    ends = starts[:]
    deltas = [(gid - cp) & 0xffff for cp, gid in zip(starts, ids)] + [1]
    n = len(starts)
    search, entry, shift = _search_parameters(n, 2)
    sub = struct.pack(">7H", 4, 16 + 8 * n, 0, 2 * n, search, entry, shift)
    sub += struct.pack(">" + "H" * n, *ends) + b"\0\0"
    sub += struct.pack(">" + "H" * n, *starts)
    sub += struct.pack(">" + "H" * n, *deltas) + b"\0" * (2 * n)
    return struct.pack(">4HI", 0, 1, 3, 1, 12) + sub


def analysis_font(data: bytes, glyph_ids: list[int]) -> tuple[bytes, dict[int, str]]:
    """Generate an isolated synthetic cmap; never write or export this font."""
    tables, count = _read_sfnt(data)
    if b"cmap" in tables:
        raise ValueError("Use actual source cmap evidence before visual fallback.")
    if not isinstance(glyph_ids, list) or not 1 <= len(glyph_ids) <= MAX_GLYPHS or any(
        type(g) is not int or not 0 < g < count for g in glyph_ids
    ) or len(set(glyph_ids)) != len(glyph_ids):
        raise ValueError("Invalid or excessive observed glyph IDs.")
    ids = sorted(glyph_ids)
    tables[b"cmap"] = _synthetic_cmap(ids)
    head = bytearray(tables[b"head"])
    head[8:12] = b"\0" * 4
    tables[b"head"] = bytes(head)
    n = len(tables)
    search, entry, shift = _search_parameters(n, 16)
    header = struct.pack(">I4H", 0x00010000, n, search, entry, shift)
    entries = []
    payload = bytearray()
    head_off = None
    for tag, val in sorted(tables.items()):
        off = 12 + 16 * n + len(payload)
        if tag == b"head":
            head_off = off
        entries.append(struct.pack(">4sIII", tag, _checksum(val), off, len(val)))
        payload.extend(val)
        payload.extend(b"\0" * (-len(val) % 4))
    assembled = bytearray(header + b"".join(entries) + payload)
    if head_off is None or len(assembled) > MAX_FONT_BYTES + 4096:
        raise ValueError("Analysis font resource limit.")
    struct.pack_into(">I", assembled, head_off + 8, (0xb1b0afba - _checksum(bytes(assembled))) & 0xffffffff)
    return bytes(assembled), {gid: chr(0xe000 + i) for i, gid in enumerate(ids)}


def _mask(font, ch):
    from PIL import Image, ImageDraw
    import numpy as np
    image = Image.new("L", (CANVAS, CANVAS))
    ImageDraw.Draw(image).text((LEFT, BASELINE), ch, font=font, fill=255, anchor="ls")
    mask = np.asarray(image, dtype=np.float32) / 255
    width = float(font.getlength(ch)) / EM_PIXELS
    descends = bool(mask[BASELINE + 3:, :].max() > .15)
    return mask, width, descends


def _score(a, b):
    import numpy as np
    ma, wa, da = a
    mb, wb, db = b
    # Never let blank glyphs vote for a printed character.
    if not ma.any() or not mb.any():
        return abs(wa - wb) if not ma.any() and not mb.any() else 2 + abs(wa - wb)
    best = 1.0
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            shifted = np.roll(mb, (dx, dy), (0, 1))
            overlap = float(np.minimum(ma, shifted).sum())
            union = float(np.maximum(ma, shifted).sum())
            best = min(best, 1 - overlap / max(union, 1))
    return best + abs(wa - wb) + (0.20 if da != db else 0.0)


def rank_missing_unicode_glyphs(
    font_bytes: bytes, glyph_ids: list[int], reference_fonts: list[tuple[bytes, str]],
    alphabet: str, *, margin: float = 0.07, maximum_score: float = 0.35
) -> dict:
    """Return bounded ranked hypotheses, not trusted characters.

    References are byte-pinned by the caller; enforce the supplied digest here.
    This source-only candidate must be qualified on independent whole documents
    before being wired into a protected reader. Never infer an unsupported alphabet.
    """
    from PIL import ImageFont
    if not 1 <= len(reference_fonts) <= MAX_REFERENCES:
        raise ValueError("A bounded pinned reference font set is required.")
    if not isinstance(alphabet, str) or not 1 <= len(alphabet) <= MAX_ALPHABET or len(set(alphabet)) != len(alphabet):
        raise ValueError("Explicit bounded unique candidate alphabet required.")
    if not math.isfinite(margin) or not math.isfinite(maximum_score) or not 0 < margin < 1 or not 0 < maximum_score < 1:
        raise ValueError("Invalid candidate thresholds.")
    temporary, labels = analysis_font(font_bytes, glyph_ids)
    original = ImageFont.truetype(BytesIO(temporary), EM_PIXELS)
    refs = []
    hashes = []
    for data, expected in reference_fonts:
        if len(data) > MAX_FONT_BYTES or _digest(data) != expected:
            raise ValueError("Reference font digest or size mismatch.")
        ft = ImageFont.truetype(BytesIO(data), EM_PIXELS)
        refs.append({c: _mask(ft, c) for c in alphabet})
        hashes.append(expected)
    rows = []
    for gid, label in labels.items():
        a = _mask(original, label)
        ranked = sorted((min(_score(a, cands[ch]) for cands in refs), ch) for ch in alphabet)
        score, ch = ranked[0]
        separation = ranked[1][0] - score if len(ranked) > 1 else 0
        qualified = len(ranked) > 1 and score <= maximum_score and separation >= margin
        rows.append({
            "gid": gid, "candidate": ch if qualified else None,
            "status": "VISUAL_CANDIDATE" if qualified else "AMBIGUOUS_OR_UNSUPPORTED",
            "ranked": [{"character": c, "distance": round(value, 6)} for value, c in ranked[:4]],
            "margin": round(separation, 6), "font_sha256": _digest(font_bytes),
            "authority": "REVIEW_ONLY",
        })
    return {"schema": SCHEMA, "font_sha256": _digest(font_bytes),
            "reference_font_sha256s": hashes, "candidate_alphabet": alphabet,
            "rows": rows, "authority": "SOURCE_VISUAL_REVIEW_ONLY", "can_govern_truth": False}
