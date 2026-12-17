"""Automated UI interaction on the hosted Windows runner; not a clean-user VM."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from PIL import ImageGrab
from pywinauto import Desktop
from pywinauto.keyboard import send_keys
from pywinauto.mouse import click
from rapidocr_onnxruntime import RapidOCR
import numpy as np

root = Path(sys.argv[1]).resolve()
evidence = Path(sys.argv[2]).resolve()
evidence.mkdir(parents=True, exist_ok=True)
project = evidence.parent / "Synthetic_Project"
project.mkdir(exist_ok=True)
original = project / "fixture.txt"
original.write_text("Synthetic fixture. No project or customer data.\n", encoding="utf-8")
initial_bytes = original.read_bytes()
exe = root / "SerapeumAI.exe"
ocr = RapidOCR()
desktop = Desktop(backend="win32")
uia = Desktop(backend="uia")

def wait(predicate, desc, timeout=60):
    until = time.monotonic() + timeout
    last = None
    while time.monotonic() < until:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:
            last = str(exc)
        time.sleep(0.4)
    raise RuntimeError(f"Timed out: {desc}; last error: {last}")

def window(pid, title):
    for w in desktop.windows(process=pid, visible_only=True):
        if title in w.window_text():
            return w
    return None

def record(name, **data):
    print(json.dumps({"gate": name, **data}), flush=True)

def screenshot(w, name):
    r = w.rectangle()
    img = ImageGrab.grab((r.left, r.top, r.right, r.bottom))
    img.save(evidence / f"{name}.png")
    return r, img

def locate_text(w, text, stage_name):
    # Prefer real accessibility names; CTk canvas widgets may have no UIA name.
    try:
        for child in uia.window(handle=w.handle).descendants():
            if child.window_text().strip().casefold() == text.casefold():
                r = child.rectangle()
                if r.width() > 0 and r.height() > 0:
                    return r.mid_point().x, r.mid_point().y
    except Exception:
        pass
    r, img = screenshot(w, stage_name)
    result, _ = ocr(np.array(img))
    for entry in result or []:
        quad, label, score = entry
        if " ".join(label.split()).casefold() == text.casefold() and score >= 0.75:
            return (r.left + int(sum(p[0] for p in quad) / 4),
                    r.top + int(sum(p[1] for p in quad) / 4))
    return None

def open_project(proc, main, cycle):
    main.set_focus()
    # Locate the exact displayed Open Project Folder control; never guess coordinates.
    pos = wait(lambda: locate_text(main, "Open Project Folder", f"{cycle}-main"), 
               "Open Project Folder button", timeout=25)
    click(coords=pos)
    dlg = wait(lambda: window(proc.pid, "Select SerapeumAI Project Folder"), "native folder dialog", 25)
    dlg.set_focus()
    screenshot(dlg, f"{cycle}-folder-dialog")
    # Windows common folder picker: enter folder in address bar and choose it.
    send_keys("%d")
    send_keys(str(project), with_spaces=True, pause=0.01)
    send_keys("{ENTER}")
    time.sleep(1.0)
    dlg = window(proc.pid, "Select SerapeumAI Project Folder")
    if dlg:
        u = uia.window(handle=dlg.handle)
        buttons = [b for b in u.descendants(control_type="Button")
                   if b.window_text().strip() in ("Select Folder", "OK")]
        if len(buttons) == 1:
            buttons[0].click_input()
        else:
            point = wait(lambda: locate_text(dlg, "Select Folder", f"{cycle}-select"),
                         "Select Folder button", 10)
            click(coords=point)
    wait(lambda: not window(proc.pid, "Select SerapeumAI Project Folder"),
         "folder dialog closed", 20)
    db = wait(lambda: next(iter((project / ".serapeum").glob("serapeum_*.sqlite3")), None),
              "project-local database created", 45)
    status = f"Project: {project.name}"
    wait(lambda: locate_text(main, status, f"{cycle}-loaded"), "project-loaded status displayed", 35)
    screenshot(main, f"{cycle}-loaded-confirmed")
    record("project-selected-in-ui", cycle=cycle, database=db.name)
    return db

def one_cycle(cycle):
    proc = subprocess.Popen([str(exe)], cwd=root)
    try:
        main = wait(lambda: window(proc.pid, "Serapeum AI | Engineering Truth Engine"), "main window")
        warning = wait(lambda: window(proc.pid, "PDF Tools Setup Required"), "optional tools warning", 30)
        screenshot(warning, f"{cycle}-optional-warning")
        # WM_CLOSE is the actual window close action (same effect as its X button).
        warning.post_message(0x0010)
        wait(lambda: not window(proc.pid, "PDF Tools Setup Required"), "warning dismissal", 20)
        if proc.poll() is not None:
            raise RuntimeError("Dismissing warning exited application")
        record("warning-dismissed", cycle=cycle)
        db = open_project(proc, main, cycle)
        main.post_message(0x0010)
        if proc.wait(timeout=30) != 0:
            raise RuntimeError("Nonzero process exit")
        record("clean-exit", cycle=cycle)
        return db
    finally:
        if proc.poll() is None:
            try:
                main = window(proc.pid, "Serapeum AI | Engineering Truth Engine")
                if main:
                    screenshot(main, f"{cycle}-failure")
                    record("window-tree", cycle=cycle, controls=[
                        {"name": c.window_text(), "class": c.class_name()}
                        for c in main.descendants()[:100]])
            except Exception:
                pass
            proc.terminate()
            proc.wait(timeout=15)

def inspect(db):
    if not db.exists():
        raise RuntimeError("Project database not preserved")
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as conn:
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)]:
            raise RuntimeError(f"Integrity check failed: {integrity}")
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )]
        if "file_versions" not in tables:
            raise RuntimeError("Expected project schema missing")
        return tables

first = one_cycle("first")
before = inspect(first)
second = one_cycle("reopen")
after = inspect(second)
if first != second or before != after or original.read_bytes() != initial_bytes:
    raise RuntimeError("Project DB path/schema or original changed across reopen")
record("project-reopen-and-integrity", database=second.name, tables=len(after), original_unchanged=True)
record("scope", status="PASS", limitation="Hosted Windows interactive automation of warning, folder selection, reopen and integrity. Full clean VM acceptance and real document processing not qualified.")
