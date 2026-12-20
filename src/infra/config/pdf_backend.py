"""Select the PDF reader recorded by the trusted application build."""
from pathlib import Path
import sys


def application_pdf_backend() -> str:
    """Source/legacy builds keep their known reader; no project config overrides it."""
    root = getattr(sys, "_MEIPASS", None)
    if not getattr(sys, "frozen", False) or root is None:
        return "pymupdf"
    marker = Path(root) / "serapeum_pdf_backend.txt"
    if not marker.is_file():
        return "pymupdf"
    selected = marker.read_text(encoding="ascii").strip()
    if selected not in ("pymupdf", "pdfium"):
        raise RuntimeError("Invalid PDF reader recorded by the application build.")
    return selected
