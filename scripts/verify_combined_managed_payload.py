"""Verify exact installed payload from independently audited staging directories.

The PDFium wheel and OCR native/source-notice checks are separate upstream
provenance gates. This receipt proves installed bytes, not redistribution
permission. Nothing is published by this script.
"""
import argparse
import json
from pathlib import Path

try:
    from .verify_offline_setup_payload import files, receipt
except ImportError:
    from verify_offline_setup_payload import files, receipt


def verify(app, ocr, runtime, installed, setup, *, verify_runtime=None):
    if verify_runtime is None:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from src.infra.services.managed_runtime import verify_payload as verify_runtime
    verify_runtime(runtime)
    verify_runtime(installed / "managed_runtime")
    expected = {}
    seen = set()
    for prefix, root in (("", app), ("optional_tools/tesseract/", ocr), ("managed_runtime/", runtime)):
        for name, path in files(root).items():
            key = prefix + name
            if key.casefold() in seen:
                raise ValueError(f"Overlapping staged file: {key}")
            seen.add(key.casefold())
            expected[key] = path
    marker = "managed-runtime.required"
    uninstaller = "Uninstall-SerapeumAI.exe"
    actual = files(installed)
    if set(actual) != set(expected) | {marker, uninstaller}:
        raise ValueError("Installed path inventory differs from staged sources")
    if "Pinned offline candidate" not in actual[marker].read_text(encoding="utf-8"):
        raise ValueError("Missing managed runtime marker")
    for name, path in expected.items():
        if receipt(path) != receipt(actual[name]):
            raise ValueError(f"Installed bytes differ: {name}")
    return {
        "scope": "Exact staging-to-installed payload, not distribution clearance",
        "setup": receipt(setup),
        "app": len(files(app)),
        "ocr": len(files(ocr)),
        "runtime": len(files(runtime)),
        "marker": receipt(actual[marker]),
        "uninstaller": receipt(actual[uninstaller]),
        "installed_file_hashes": {key: receipt(actual[key]) for key in sorted(expected)},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("app", "ocr", "runtime", "installed", "setup", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = verify(args.app, args.ocr, args.runtime, args.installed, args.setup)
    args.output.write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    print("Exact full PDFium/OCR/runtime payload matched:", result["app"],result["ocr"],result["runtime"])
