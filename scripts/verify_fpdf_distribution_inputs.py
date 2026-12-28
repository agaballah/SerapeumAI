"""Exact source policy for the PDF-report dependency; not installed qualification."""
import ast
import hashlib
from importlib import metadata
import json
from pathlib import Path

WHEEL = "e57f9eb183a61bbfc1a16ccb3eb68654f9ef3de0d9a78e37015a0df2eb29ab89"
SOURCE = {
    "path": "python/fpdf2-2.9.0.tar.gz",
    "url": "https://files.pythonhosted.org/packages/ec/be/440da8ede1cf7aaff73be5c5a6d0dc6f2938df6604ffbc313f9c6dc63f55/fpdf2-2.9.0.tar.gz",
    "sha256": "af2e7e06a5a2f9e32e24b146b56f58166142dfff45f55370ab03bfac9c8e3e21",
    "bytes": 408671,
}
NOTICES = {
    "fpdf2-2.9.0.dist-info/licenses/LICENSE": "f97bc4bb9b7ae8a653941073678b5c7775e8de44a01c3bcc21e7cdc148b90e61",
    "fpdf/data/color_profiles/sRGB2014.icc.LICENSE": "5ed7fe3efa59b84b47fa22f5c67c9e9934ab9f07961a0d795812282347b88196",
}


def require(condition, reason):
    if not condition:
        raise RuntimeError("PDF report distribution preflight: " + reason)


def verify_source_policy(root):
    lines = (root / "packaging/distribution-build-win-py312.lock").read_text().splitlines()
    pins = [line for line in lines if line.lower().startswith("fpdf2==")]
    require(pins == ["fpdf2==2.9.0 --hash=sha256:" + WHEEL], "exact wheel pin missing")
    for package in ("pillow==13.0.0", "fonttools==4.69.1"):
        require(sum(line.startswith(package + " --hash=sha256:") for line in lines) == 1,
                "locked dependency missing: " + package)
    manifest = json.loads((root / "docs/internal/SERAPEUMAI_CANDIDATE_SOURCE_BUNDLE_MANIFEST.json").read_text())
    require([row for row in manifest["archives"] if row["path"] == SOURCE["path"]] == [SOURCE],
            "exact corresponding source manifest missing")
    tree = ast.parse((root / "packaging/hooks/hook-fpdf.py").read_text())
    modes = [ast.literal_eval(node.value) for node in tree.body
             if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and
                 t.id == "module_collection_mode" for t in node.targets)]
    require(modes == ["py"], "external source collection mode missing")
    require((root / "packaging/FPDF2_REPLACEMENT.md").is_file(), "replacement instructions missing")


def verify_installed(dist):
    meta = dist.metadata
    require(meta["Name"].lower() == "fpdf2" and dist.version == "2.9.0", "wrong distribution identity")
    require(meta["License-Expression"] == "LGPL-3.0-only", "wrong or missing license expression")
    require(sorted(r for r in meta.get_all("Requires-Dist", []) if ";" not in r) ==
            ["Pillow!=9.2.*,>=8.3.2", "fonttools>=4.34.0"], "unexpected runtime dependencies")
    for rel, expected in NOTICES.items():
        source = Path(dist.locate_file(rel))
        require(source.is_file() and not source.is_symlink() and
                hashlib.sha256(source.read_bytes()).hexdigest() == expected,
                "missing or changed exact notice: " + rel)


def verify_analysis(pure, datas):
    """Require external package source and exact notices before executable creation."""
    require(not any(name == "fpdf" or name.startswith("fpdf.") for name, *_ in pure),
            "fpdf is embedded in PYZ")
    entries = {name.replace("\\", "/"): Path(source) for name, source, _ in datas}
    for name in ("fpdf/__init__.py", "fpdf/fpdf.py"):
        require(name in entries and entries[name].is_file(), "external module absent: " + name)
    for name, expected in NOTICES.items():
        require(name in entries and entries[name].is_file() and
                hashlib.sha256(entries[name].read_bytes()).hexdigest() == expected,
                "exact notice absent from Analysis: " + name)


def verify(root):
    verify_source_policy(Path(root))
    verify_installed(metadata.distribution("fpdf2"))


if __name__ == "__main__":
    verify(Path(__file__).resolve().parents[1])
