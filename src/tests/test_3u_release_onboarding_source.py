from pathlib import Path


def test_pdf_dependency_warning_gives_actionable_windows_steps(monkeypatch):
    from types import SimpleNamespace
    import run
    import shutil
    from src.infra.config import pdf_backend
    from src.engine.extractors import local_ocr
    from src.ui.main_window import MainApp
    monkeypatch.setattr(local_ocr,"_ocr_runtime",lambda:(_ for _ in ()).throw(OSError("missing")))
    monkeypatch.setattr(shutil,"which",lambda name:None)
    monkeypatch.setattr(pdf_backend,"application_pdf_backend",lambda:"pdfium")
    assert run.missing_pdf_tools()==["Tesseract OCR"]
    monkeypatch.setattr(pdf_backend,"application_pdf_backend",lambda:"pymupdf")
    missing=run.missing_pdf_tools()
    assert missing==["Tesseract OCR","Poppler (pdfinfo)"]
    events=[]
    label=SimpleNamespace(configure=lambda **kw:events.append(kw["text"]),
        pack=lambda **kw:events.append("shown"),pack_forget=lambda:events.append("hidden"))
    app=SimpleNamespace(lbl_pdf_tools=label)
    app.set_optional_pdf_tools_status=lambda values:MainApp.set_optional_pdf_tools_status(app,values)
    run.show_pdf_tools_warning(app,missing)
    assert events==["Scanned PDF/image text: OCR unavailable.\nPDF page rendering: Poppler unavailable.\nSee INSTALL.md for setup.","shown"]
    run.show_pdf_tools_warning(app,[])
    assert events[-1]=="hidden"


def test_project_opening_explains_folder_workspace_model():
    source = Path("src/ui/main_window.py").read_text(encoding="utf-8")
    assert "Open Project Folder" in source
    assert "Choose a folder that contains the project documents" in source
    assert "not a one-file viewer" in source
    assert "Select SerapeumAI Project Folder" in source


def test_runtime_manager_distinguishes_detected_selected_and_recommended_models():
    source = Path("src/ui/dialogs/runtime_manager_dialog.py").read_text(encoding="utf-8")
    assert "Detected/listed model = model found locally" in source
    assert "Selected model = model SerapeumAI is configured to use" in source
    assert "Recommended model = advisory guidance" in source
    assert "not a forced download" in source
    assert "does not start providers, download, load, or unload models" in source
