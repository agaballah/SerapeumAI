"""Public PDF source/annotation benchmark; Poppler inventory is not semantic truth."""
import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import time
import unicodedata
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.engine.extractors.pdf_extractor import UniversalPdfExtractor

EXPECTED = {
    "Duplex_A_20110907_optimized.pdf": (1, "/3D", 1),
    "Duplex_MEP_20110907_optimized.pdf": (1, "/3D", 1),
    "Std501-1.pdf": (2, "/Widget", 6),
    "Std601.pdf": (16, "/Widget", 48),
}


def acquire(directory, names, fetch):
    rows = {r["file"]: r for r in json.loads(
        (ROOT / "benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json").read_text()
    )["artifacts"]}
    directory.mkdir(parents=True, exist_ok=True)
    archives = {}
    for name in names:
        row = rows[name]
        path = directory / name
        if fetch and not path.exists():
            url = row["source_url"]
            if not url.startswith("https://"):
                raise ValueError("Expected public HTTPS source")
            if url not in archives:
                with urllib.request.urlopen(url, timeout=90) as response:
                    data = response.read(16 * 1024 * 1024 + 1)
                if len(data) > 16 * 1024 * 1024:
                    raise ValueError("Source budget exceeded")
                archives[url] = data
            data = archives[url]
            if row.get("archive_member"):
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    member = row["archive_member"]
                    if Path(member).name != member or archive.getinfo(member).file_size != row["bytes"]:
                        raise ValueError("Publisher member changed")
                    data = archive.read(member)
            if hashlib.sha256(data).hexdigest() != row["sha256"]:
                raise ValueError("Publisher source hash changed")
            path.write_bytes(data)
        if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Pinned public source hash mismatch: " + name)
        yield path


def inventory(text, glyph=False):
    normalized = unicodedata.normalize("NFKC", text)
    return Counter(c for c in normalized if not c.isspace()) if glyph else Counter(re.findall(r"\S+", normalized))


def count_overlap(expected, actual):
    return [sum((expected & actual).values()), sum(expected.values()), sum(actual.values())]


def probe(path, poppler):
    expected_pages, subtype, annotation_count = EXPECTED[path.name]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    oracle = None
    if poppler:
        output = subprocess.run(
            ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
            capture_output=True, check=True
        ).stdout.decode("utf-8").split("\f")
        if not output[-1]:
            output.pop()
        assert len(output) == expected_pages
        oracle = output
    start = time.monotonic()
    result = UniversalPdfExtractor(page_backend="pdfium").extract(str(path))
    records = {r["data"]["page_no"]: r["data"] for r in result.records if r["type"] == "pdf_page"}
    assert result.success and sorted(records) == list(range(1, expected_pages + 1))
    holds = result.metadata.get("pdf_annotation_holds", [])
    assert sum(h["count"] for h in holds) == annotation_count
    assert {t for h in holds for t in h["types"]} == {subtype}
    assert result.metadata["partial"] is True
    pages = []
    for i, rec in sorted(records.items()):
        metadata = json.loads(rec["metadata"])
        if subtype == "/3D":
            assert metadata["composition"] == "interactive"
            assert metadata["evidence_quality"] == "ANNOTATION_UNVERIFIED"
            assert metadata["native_annotation_hold"]["types"] == ["/3D"]
            assert not rec["text_content"]
        page = {"page": i, "evidence_quality": metadata.get("evidence_quality"),
                "raw_vector_status": (metadata.get("pdfium_raw_vector_manifest") or {}).get("status")}
        if oracle is not None:
            actual = rec["text_content"].split("\n--OCR--\n", 1)[0]
            for measure, glyph in (("glyph_inventory", True), ("token_inventory", False)):
                page[measure] = count_overlap(inventory(oracle[i-1], glyph), inventory(actual, glyph))
        pages.append(page)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    report = {"file": path.name, "source_sha256": digest, "pages": pages,
              "expected_pages": expected_pages, "actual_pages": len(records),
              "annotation_holds": holds, "vector_holds": result.metadata.get("pdfium_raw_vector_holds"),
              "partial": True, "seconds": round(time.monotonic() - start, 2)}
    if oracle is not None:
        for name in ("glyph_inventory", "token_inventory"):
            report[name+"_matched_expected_actual"] = [
                sum(p[name][i] for p in pages) for i in range(3)]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--publisher-3d-only", action="store_true",
                        help="Bounded Windows annotation-only check; no Poppler or government-source download")
    args = parser.parse_args()
    names = [n for n in EXPECTED if not args.publisher_3d_only or EXPECTED[n][1] == "/3D"]
    reports = [probe(p, not args.publisher_3d_only) for p in acquire(args.directory, names, args.fetch)]
    print(json.dumps({"scope": "3D annotation holds only" if args.publisher_3d_only else
                      "four source files, annotation holds and per-page Poppler inventory; no engineering measurement or layout acceptance",
                      "results": reports}, indent=2))
