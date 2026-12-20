"""Verify the exact alternate ZIP contains PDFium, all pinned wheel notices, and no PyMuPDF files."""
import hashlib
import json
from pathlib import PurePosixPath
import sys
from zipfile import ZipFile


def sha(data):
    return hashlib.sha256(data).hexdigest()


archive, wheel = sys.argv[1:]
with ZipFile(archive) as app, ZipFile(wheel) as source:
    files = set(app.namelist())
    root = "SerapeumAI_Portable/_internal/"
    assert app.read(root + "serapeum_pdf_backend.txt").strip() == b"pdfium"
    binary = "pypdfium2_raw/pdfium.dll"
    assert sha(app.read(root+binary)) == sha(source.read(binary))
    blocked = [name for name in files if any(
        part.casefold().startswith(("fitz", "pymupdf", "mupdf"))
        for part in PurePosixPath(name).parts)]
    assert not blocked, blocked
    notices = [name for name in source.namelist()
               if ".dist-info/licenses/" in name and not name.endswith("/")]
    assert len(notices) >= 35
    mismatched=[name for name in notices if root+name not in files or sha(app.read(root+name)) != sha(source.read(name))]
    assert not mismatched, mismatched
    print(json.dumps({"pdf_backend": "pdfium", "dll_sha256": sha(app.read(root+binary)),
                      "wheel_notices_verified": len(notices), "pymupdf_members": blocked,
                      "scope": "Candidate package inventory only, not legal clearance"}, indent=2))
