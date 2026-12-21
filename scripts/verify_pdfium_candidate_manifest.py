"""Verify the pinned PDFium DLL and notices in a candidate ZIP or installed app."""
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path, PurePosixPath
import sys
from zipfile import ZipFile


PDFIUM_WHEEL = "74d1bace34fb01c660d0b64344d5a4b7d276942b7c6623c88ab59ea21c5acfbd"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def inventory(candidate, wheel):
    candidate, wheel = Path(candidate), Path(wheel)
    require(sha(wheel.read_bytes()) == PDFIUM_WHEEL, "Pinned PDFium wheel hash mismatch")
    with ExitStack() as stack:
        source = stack.enter_context(ZipFile(wheel))
        if candidate.is_dir():
            paths = {p.relative_to(candidate).as_posix(): p for p in candidate.rglob("*") if p.is_file()}
            for p in paths.values():
                require(not p.is_symlink(), f"Unexpected installed symlink: {p.name}")
            read = lambda name: paths[name].read_bytes()
            root = "_internal/"
            scope = "installed-app"
        else:
            app = stack.enter_context(ZipFile(candidate))
            paths = set(app.namelist())
            read = app.read
            root = "SerapeumAI_Portable/_internal/"
            scope = "portable-zip"
        require(read(root + "serapeum_pdf_backend.txt").strip() == b"pdfium", "Candidate backend is not PDFium")
        binary = "pypdfium2_raw/pdfium.dll"
        dll_hash = sha(read(root + binary))
        require(dll_hash == sha(source.read(binary)), "PDFium runtime differs from wheel")
        blocked = sorted(name for name in paths if any(
            part.casefold().startswith(("fitz", "pymupdf", "mupdf"))
            for part in PurePosixPath(name).parts))
        require(not blocked, f"Unexpected MuPDF members: {blocked}")
        notices = sorted(name for name in source.namelist()
                         if ".dist-info/licenses/" in name and not name.endswith("/"))
        require(len(notices) == 37, "Expected exactly 37 notices in the pinned wheel")
        mismatched = [name for name in notices
                      if root + name not in paths or sha(read(root + name)) != sha(source.read(name))]
        require(not mismatched, f"Installed or packaged PDFium notices differ: {mismatched}")
        return {"pdf_backend": "pdfium", "dll_sha256": dll_hash,
                "wheel_notices_verified": len(notices), "pymupdf_members": blocked,
                "package_scope": scope, "scope": "Candidate package inventory only, not legal clearance"}


if __name__ == "__main__":
    print(json.dumps(inventory(*sys.argv[1:]), indent=2))
