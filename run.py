# -*- coding: utf-8 -*-
# Copyright (c) 2025 Ahmed Gaballa
# Licensed under the Apache License, Version 2.0 (the "License");

"""
run.py — Entry point for Serapeum AECO Desktop App

Responsibilities:
    • Detect APP_ROOT from this file’s location
    • Initialize canonical global app logging (file + console) with a session id
    • Initialize config manager rooted at APP_ROOT (creates <APP_ROOT>/.serapeum/config.yaml if missing)
    • Ensure canonical global DB under <APP_ROOT>/.serapeum/global.sqlite3
    • Launch Tk main window (MainApp)
"""

from __future__ import annotations

import sys
import multiprocessing

if __name__ == "__main__":
    multiprocessing.freeze_support()

from pathlib import Path
import logging
import os

# Force UTF-8 for Windows consoles to prevent emoji crashes
try:
    enc = (sys.stdout.encoding or "").lower()
    if "utf-8" not in enc:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass


def get_app_root() -> Path:
    """Return installation root where 'src' folder lives."""
    return Path(__file__).resolve().parent


def configure_bundled_ocr() -> bool:
    """Use installer-supplied OCR for this app process, not system PATH."""
    if not getattr(sys, "frozen", False):
        return False
    root=Path(sys.executable).resolve().parent
    ocr=root/"optional_tools"/"tesseract"
    data=ocr/"tessdata"
    if not (ocr/"tesseract.exe").is_file() or not all((data/(lang+".traineddata")).is_file() for lang in ("eng","ara")):
        return False
    import pytesseract
    pytesseract.pytesseract.tesseract_cmd=str((ocr/"tesseract.exe").resolve())
    os.environ["TESSDATA_PREFIX"]=str(data)
    return True


def missing_pdf_tools():
    """Return human-readable names of optional PDF tools not on PATH."""
    import shutil
    from src.infra.config.pdf_backend import application_pdf_backend
    missing=[]
    try:
        from src.engine.extractors.local_ocr import _ocr_runtime
        _ocr_runtime()
    except (OSError,RuntimeError):
        missing.append("Tesseract OCR")
    if application_pdf_backend()!="pdfium" and not shutil.which("pdfinfo"):
        missing.append("Poppler (pdfinfo)")
    return missing


def show_pdf_tools_warning(app, missing):
    """Show an owned, dismissible warning without blocking startup."""
    import tkinter as tk

    warning = tk.Toplevel(app)
    warning.title("PDF Tools Setup Required")
    warning.transient(app)
    tk.Label(
        warning,
        text="Some PDF features are unavailable: " + ", ".join(missing)
        + ".\nSee INSTALL.md for setup.",
        padx=20, pady=16, wraplength=460, justify="left",
    ).pack()
    tk.Button(warning, text="Close", command=warning.destroy).pack(pady=(0, 12))


def main() -> int:
    app_root = get_app_root()
    app_root_str = str(app_root)
    os.environ["SERAPEUM_APP_ROOT"] = app_root_str
    if app_root_str not in sys.path:
        sys.path.insert(0, app_root_str)

    from src.infra.telemetry.logging_setup import setup_logging
    setup_logging(app_root=app_root_str)
    log = logging.getLogger("run")
    log.info("Startup: logging initialized")
    if configure_bundled_ocr():
        log.info("Startup: app-local OCR enabled (eng+ara available in the installer directory)")

    from src.infra.services.managed_runtime import start_if_required,stop_session
    try:
        if getattr(sys,"frozen",False):
            managed=start_if_required(Path(sys.executable).resolve().parent)
            if managed is not None:
                log.info("App-local runtime: %s", managed.reason)
        from src.ui.styles.theme import Theme
        Theme.apply_to_all()

        from src.infra.config.configuration_manager import get_config
        get_config(app_root_str)
        from src.infra.persistence.global_db_initializer import ensure_global_db, global_db_path
        from src.ui.main_window import MainApp

        try:
            gdb_path = global_db_path(app_root)
            ensure_global_db(gdb_path, app_root)
            log.info("Global DB ready at %s", gdb_path)
        except Exception:
            log.exception("Failed to initialize Global DB")

        app = MainApp(app_root=app_root_str)

        def check_optional_tools_after_map():
            try:
                missing = missing_pdf_tools()
                if missing:
                    log.warning("Missing optional PDF tools: %s", ", ".join(missing))
                    show_pdf_tools_warning(app, missing)
            except Exception:
                log.exception("Could not display optional PDF tools status")

        def on_map(event):
            if event.widget is app:
                app.unbind("<Map>", map_handler)
                log.info("Startup: main window mapped")
                app.after_idle(check_optional_tools_after_map)

        map_handler = app.bind("<Map>", on_map, add="+")
        app.mainloop()
        log.info("Startup: main loop closed")
        return 0
    except Exception:
        log.exception("UI launch failed")
        return 2
    finally:
        stop_session()


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--document-reader-worker":
        from src.workers.document_reader_worker import worker_main
        raise SystemExit(worker_main(sys.argv[2]))
    raise SystemExit(main())
