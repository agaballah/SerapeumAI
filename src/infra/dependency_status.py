# -*- coding: utf-8 -*-
"""
dependency_status.py — Centralized dependency health reporting.

Monitors critical optional dependencies and reports their status
to enable transparent capability visibility in the UI.

This module does NOT modify any extractor or processor.
It only reads import state and reports what is available.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class DependencyStatus:
    """Health status of a single optional dependency."""
    name: str
    status: str  # "installed" | "missing" | "unavailable"
    version: str = ""
    required_for: List[str] = field(default_factory=list)
    install_command: str = ""
    error_message: str = ""
    severity: str = "info"  # "info" | "warning" | "critical"


class DependencyHealthChecker:
    """Checks and reports the health of optional dependencies."""

    # Registry of known dependencies with their metadata
    REGISTRY: Dict[str, Dict[str, str]] = {
        "ifcopenshell": {
            "required_for": [".ifc"],
            "install_command": "pip install ifcopenshell",
            "severity": "critical",
        },
        "native_dwg": {"required_for": [".dwg"], "install_command": "App-owned native DWG reader", "severity": "critical"},
        "native_rvt": {"required_for": [".rvt", ".rfa"], "install_command": "App-owned native Revit reader", "severity": "critical"},
        "ezdgn": {"required_for": [".dgn"], "install_command": "App-owned native DGN reader", "severity": "critical"},
        "mpxj": {
            "required_for": [".mpp"],
            "install_command": "Install the approved app-owned Java schedule reader",
            "severity": "critical",
        },
        "xlrd": {
            "required_for": [".xls"],
            "install_command": "pip install xlrd",
            "severity": "critical",
        },
        "tesseract": {
            "required_for": [".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"],
            "install_command": "Install Tesseract OCR from https://github.com/UB-Mannheim/tesseract/wiki",
            "severity": "warning",
            "check_cmd": "tesseract --version",
        },
        "poppler": {
            "required_for": [".pdf"],
            "install_command": "Install poppler from https://poppler.freedesktop.org/",
            "severity": "warning",
            "check_cmd": "pdftoppm -v",
        },
        "rapidocr": {
            "required_for": [".pdf", ".png", ".jpg"],
            "install_command": "pip install rapidocr",
            "severity": "info",
        },
    }

    @classmethod
    def check_all(cls) -> List[DependencyStatus]:
        """Check all registered dependencies and return status list."""
        results = []
        for name, meta in cls.REGISTRY.items():
            results.append(cls._check_one(name, meta))
        return results

    @classmethod
    def _check_one(cls, name: str, meta: Dict[str, str]) -> DependencyStatus:
        """Check a single dependency."""
        # The MPP route launches the app-owned Java helper, not py-mpxj.
        # An optional visual consultant is deliberately disabled in frozen builds.
        import sys
        if name in ("mpxj", "rapidocr", "tesseract", "native_dwg", "native_rvt") or (name=="ifcopenshell" and getattr(sys,"frozen",False)):
            installed = False
            try:
                if name == "mpxj":
                    from src.engine.extractors.mpxj_wrapper import helper_paths, VERSION
                    installed = helper_paths() is not None
                    version = VERSION
                elif name in ("native_dwg","native_rvt"):
                    from src.engine.extractors.native_reader import available
                    installed=available(".dwg" if name=="native_dwg" else ".rvt")
                    version="app-owned native helper"
                elif name=="ifcopenshell":
                    from pathlib import Path
                    base=(Path(sys.executable).resolve().parent/"native_readers"/"ifc").resolve()
                    installed=base.is_relative_to(Path(sys.executable).resolve().parent) and all(p.is_file() and p.resolve().is_relative_to(base) for p in (base/"python.exe",base/"read_ifc.py"))
                    version="app-owned IFC sidecar"
                elif name == "rapidocr":
                    from src.engine.extractors.independent_ocr import source_candidate_enabled, asset_paths
                    import os
                    installed = source_candidate_enabled() and bool(asset_paths(os.environ["SERAPEUM_RAPID_OCR_SOURCE_ASSETS"]))
                    version = "source review only"
                else:
                    from src.engine.extractors.local_ocr import _ocr_runtime
                    installed = bool(_ocr_runtime())
                    version = "local OCR runtime"
            except Exception:
                installed = False
            return DependencyStatus(name=name, status="installed" if installed else "missing",
                                    version=version if installed else "", required_for=meta.get("required_for", []),
                                    install_command=meta.get("install_command", ""), severity=meta.get("severity", "info"))
        # Try importing the Python package
        try:
            mod = __import__(name)
            version = getattr(mod, "__version__", "unknown")
            return DependencyStatus(
                name=name,
                status="installed",
                version=str(version),
                required_for=meta.get("required_for", []),
                install_command=meta.get("install_command", ""),
                severity=meta.get("severity", "info"),
            )
        except ImportError:
            pass

        # Try system command check (for tesseract, poppler)
        check_cmd = meta.get("check_cmd")
        if check_cmd:
            import subprocess
            try:
                result = subprocess.run(
                    check_cmd.split(),
                    capture_output=True, text=True, timeout=5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                )
                if result.returncode == 0:
                    version = result.stdout.strip().split()[0] if result.stdout else "found"
                    return DependencyStatus(
                        name=name,
                        status="installed",
                        version=version,
                        required_for=meta.get("required_for", []),
                        install_command=meta.get("install_command", ""),
                        severity=meta.get("severity", "info"),
                    )
            except Exception:
                pass

        # Missing
        return DependencyStatus(
            name=name,
            status="missing",
            required_for=meta.get("required_for", []),
            install_command=meta.get("install_command", ""),
            severity=meta.get("severity", "info"),
        )

    @classmethod
    def get_summary(cls) -> Dict[str, int]:
        """Return counts by status."""
        deps = cls.check_all()
        counts = {"installed": 0, "missing": 0, "unavailable": 0}
        for d in deps:
            counts[d.status] = counts.get(d.status, 0) + 1
        return counts

    @classmethod
    def get_critical_missing(cls) -> List[str]:
        """Return list of critical missing dependency names."""
        return [
            d.name for d in cls.check_all()
            if d.status == "missing" and d.severity == "critical"
        ]

    @classmethod
    def get_missing_formats(cls) -> List[str]:
        """Return list of file extensions that cannot be processed."""
        missing = cls.get_critical_missing()
        formats = set()
        for name in missing:
            meta = cls.REGISTRY.get(name, {})
            for fmt in meta.get("required_for", []):
                formats.add(fmt)
        return sorted(formats)

    @classmethod
    def get_dependency_info_for_extension(cls, ext: str) -> Optional[Dict[str, str]]:
        """Return missing dependency info for a specific file extension, or None if available."""
        ext_lower = ext.lower() if ext else ""
        for dep in sorted(cls.check_all(), key=lambda d: {"critical":0,"warning":1,"info":2}.get(d.severity,3)):
            if ext_lower in dep.required_for and dep.status == "missing":
                return {
                    "dependency": dep.name,
                    "install_command": dep.install_command,
                    "severity": dep.severity,
                }
        return None
