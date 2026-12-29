# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for SerapeumAI portable Windows build.

Packet 9 packaging entrypoint.

Rules:
- Build from run.py.
- Do not include local runtime state (.serapeum), models, build, or dist.
- Include runtime data needed by the app: migrations, prompt templates, README/docs.
- Keep packaging Windows-first and one-folder for easier inspection/debugging.
"""

from pathlib import Path
import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata

block_cipher = None

ROOT = Path(SPECPATH).resolve()

# Fail closed before Analysis if the PDF report component is not the approved input.
import runpy
fpdf_policy = runpy.run_path(str(ROOT / "scripts" / "verify_fpdf_distribution_inputs.py"))
fpdf_policy["verify"](ROOT)


def _add_tree(datas, source_dir: Path, dest_dir: str, allowed_suffixes=None):
    if not source_dir.exists():
        return
    allowed = {s.lower() for s in allowed_suffixes} if allowed_suffixes else None
    for path in source_dir.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = set(part.lower() for part in path.relative_to(ROOT).parts)
        if any(part in rel_parts for part in {".serapeum", "build", "dist", "models", "__pycache__"}):
            continue
        if allowed is not None and path.suffix.lower() not in allowed:
            continue
        rel_parent = path.parent.relative_to(source_dir)
        dest = str(Path(dest_dir) / rel_parent)
        datas.append((str(path), dest))


def _add_file(datas, source_file: Path, dest_dir: str):
    if source_file.exists() and source_file.is_file():
        datas.append((str(source_file), dest_dir))


datas = []
pdf_backend = os.environ.get("SERAPEUM_BUILD_PDF_BACKEND", "pymupdf")
if pdf_backend not in {"pymupdf", "pdfium"}:
    raise ValueError("Unknown build PDF backend")
pdf_binaries = []
pdf_excludes = []
if pdf_backend == "pdfium":
    pdf_binaries += collect_dynamic_libs("pypdfium2_raw")
    if not pdf_binaries:
        raise RuntimeError("Pinned PDFium binary was not found")
    datas += collect_data_files("pypdfium2_raw")
    datas += copy_metadata("pypdfium2")
    pdf_excludes += ["fitz", "pymupdf", "pymupdf4llm", "pymupdf_layout"]
else:
    pdf_excludes += ["pypdfium2", "pypdfium2_raw"]

# Runtime data used through filesystem paths.
_add_tree(
    datas,
    ROOT / "src" / "infra" / "persistence" / "migrations",
    "src/infra/persistence/migrations",
    allowed_suffixes={".sql"},
)
_add_tree(
    datas,
    ROOT / "src" / "infra" / "persistence" / "global_migrations",
    "src/infra/persistence/global_migrations",
    allowed_suffixes={".sql"},
)
_add_tree(
    datas,
    ROOT / "src" / "domain" / "templates",
    "src/domain/templates",
    allowed_suffixes={".yaml", ".yml", ".json", ".txt", ".md"},
)
_add_tree(
    datas,
    ROOT / "src" / "compliance",
    "src/compliance",
    allowed_suffixes={".yaml", ".yml", ".json", ".txt", ".md", ".csv"},
)
_add_file(datas, ROOT / "README.md", ".")
_add_file(datas, ROOT / "packaging" / "FPDF2_REPLACEMENT.md", ".")
_add_file(datas, ROOT / "packaging" / "third_party" / "ezdgn-0.3.2" / "LICENSE.txt", "third_party/ezdgn-0.3.2")

# Some UI/runtime packages carry data files; collect when installed.
for package_name in ("customtkinter",):
    try:
        datas += collect_data_files(package_name)
    except Exception:
        pass
try:
    datas += copy_metadata("ezdgn")
except Exception:
    pass

# Native IFC runs in the separately built app-local interpreter.
# Do not duplicate a failing native runtime inside the GUI.

hiddenimports = []
try:
    # Keep broad app-module discovery for the current portable build, but never
    # bundle test modules into the shipped application.
    hiddenimports += [
        name
        for name in collect_submodules("src")
        if not name.startswith("src.tests")
    ]
except Exception:
    pass

# Explicit hidden imports for modules that collect_submodules might miss
hiddenimports += [
    "ezdgn",
    "fpdf",
    "src.ui.widgets.fact_table",
    "src.ui.widgets.fact_lineage_popup",
    "src.ui.widgets.smart_import_wizard",
    "src.ui.widgets.vram_monitor",
]


a = Analysis(
    [str(ROOT / "run.py")],
    pathex=[str(ROOT)],
    binaries=pdf_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[str(ROOT / "packaging" / "hooks")],
    hooksconfig={},
    runtime_hooks=[
        str(ROOT / "packaging" / "runtime_hooks" / "serapeum_runtime_log_hygiene.py"),
    ],
    excludes=[
        "ifcopenshell",
        "rapidocr",
        "rapidocr_onnxruntime",
        "onnxruntime",
        "pytest",
        "_pytest",
        "src.tests",
        "setuptools.tests",
        "pip._vendor.pytest",
    ] + pdf_excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# Filter only independently verified redundant wheel data; reject every
# unexpected staged path before compiling the app rather than weakening the
# final reader-runtime security manifest.
from scripts.verify_portable_collection import audit_collection
a.datas, collection_result = audit_collection(
    a.datas, a.binaries, a.zipfiles,
    os.environ.get("SERAPEUM_PRIVATE_COLLECTION_ANALYSIS_RECEIPT"),
)
print("Portable collection preflight:", collection_result["retained_count"],
      "retained,", collection_result["excluded_count"], "exact non-runtime exclusions")
fpdf_policy["verify_analysis"](a.pure, a.datas)
# Private trial: check the actual Analysis TOC (not a mutable runner image
# assumption) before constructing a PYZ, EXE or COLLECT artifact. The existing
# post-freeze removal still validates exact staged hashes and manifest identity.
private_dll_receipt = os.environ.get("SERAPEUM_PRIVATE_DLL_ANALYSIS_RECEIPT")
private_dll_upx_exclude = []
if private_dll_receipt:
    policy = runpy.run_path(str(ROOT / "scripts" / "preflight_private_windows_inputs.py"))
    result = policy["verify_dll_analysis"](
        a.binaries, ROOT / "docs/internal/SERAPEUMAI_MS_RUNTIME_PROVENANCE_RECEIPT.json",
        Path(private_dll_receipt),
    )
    private_dll_upx_exclude = list(result["observed"])
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SerapeumAI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=private_dll_upx_exclude,
    name="SerapeumAI_Portable",
)
