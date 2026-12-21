"""Bind the hosted Windows installer payload to its staged sources; not legal clearance."""
import argparse
import hashlib
import json
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def files(root):
    if not root.is_dir():
        raise ValueError(f"Missing payload folder: {root}")
    result = {}
    casefold_names = set()
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink: {path}")
        if path.is_file():
            name = path.relative_to(root).as_posix()
            if name.casefold() in casefold_names:
                raise ValueError(f"Case-insensitive duplicate: {name}")
            casefold_names.add(name.casefold())
            result[name] = path
    return result


def receipt(path):
    return {"bytes": path.stat().st_size, "sha256": digest(path)}


def inventory(app, ocr, upstream, upstream_setup, setup, installed):
    app_files, ocr_files = files(app), files(ocr)
    required = {"tesseract.exe", "tessdata/eng.traineddata",
                "tessdata/ara.traineddata", "tessdata/LICENSE"}
    if not required <= ocr_files.keys() or "SerapeumAI.exe" not in app_files:
        raise ValueError("Missing staged app or language files")
    ocr_prefix = "optional_tools/tesseract/"
    expected = dict(app_files)
    for name, path in ocr_files.items():
        target = ocr_prefix + name
        if target.casefold() in {n.casefold() for n in expected}:
            raise ValueError(f"Overlapping staged payload: {target}")
        expected[target] = path
    uninstaller = "Uninstall-SerapeumAI.exe"
    actual = files(installed)
    if set(actual) != expected.keys() | {uninstaller} or uninstaller in expected:
        raise ValueError(f"Installed paths differ: missing {sorted(expected.keys()-actual.keys())}; "
                         f"unexpected {sorted(actual.keys()-expected.keys()-{uninstaller})}")
    checked = {}
    for name, path in expected.items():
        row = receipt(actual[name])
        if row != receipt(path):
            raise ValueError(f"Installed bytes differ: {name}")
        checked[name] = row
    source = files(upstream)
    ocr_rows = {}
    for name in ocr_files:
        row = dict(checked[ocr_prefix + name])
        if name.startswith("tessdata/"):
            row["origin"] = "pinned upstream tessdata_fast asset (checked during staging)"
        else:
            matches = [p for p, path in source.items() if path.name.casefold() == Path(name).name.casefold()
                       and receipt(path) == row]
            if not matches:
                raise ValueError(f"OCR payload not matched to upstream installer: {name}")
            row["upstream_members"] = matches
        ocr_rows[name] = row
    return {
        "scope": "Hosted setup payload and upstream receipt only; no distribution clearance",
        "review_required": True,
        "setup": receipt(setup),
        "upstream_tesseract_setup": receipt(upstream_setup),
        "matched_application_files": len(app_files),
        "generated_uninstaller": receipt(actual[uninstaller]),
        "installed_ocr_files": ocr_rows,
        "upstream_ocr_notice_files": [
            {"path": name, **receipt(path), "installed_matching_copy": any(
                name in row.get("upstream_members", []) for row in ocr_rows.values())}
            for name, path in source.items()
            if path.name.casefold().startswith(("license", "licence", "copying", "notice"))
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("app", "ocr", "upstream", "upstream_setup", "setup", "installed", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    result = inventory(args.app, args.ocr, args.upstream, args.upstream_setup, args.setup, args.installed)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Installed payload matched: {result['matched_application_files']} app files, "
          f"{len(result['installed_ocr_files'])} OCR files; redistribution review remains open.")
