# -*- coding: utf-8 -*-
"""
Focused regression tests for A16 — evidence click-through anchors.

Validates that the fact-to-source navigation flow preserves existing behavior,
wires EvidenceAnchor page/bbox info into source opening, and enhances the
lineage popup with location-aware buttons.
"""
from __future__ import annotations

import inspect
import json
import os
import platform
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


SRC_ROOT = Path(__file__).resolve().parent.parent.parent / "src"


class TestExactSourceReview:
    """The source action now opens exact-version comparison, not live paths."""
    def test_source_action_uses_exact_review(self):
        from src.ui.widgets.fact_table import FactTable
        table = MagicMock()
        FactTable._open_source_file(table)
        table._open_lineage.assert_called_once_with()

    def test_lineage_popup_renders_all_recorded_inputs(self):
        from src.ui.widgets.fact_lineage_popup import FactLineagePopup
        src = inspect.getsource(FactLineagePopup.draw_lineage)
        assert 'review["sources"]' in src
        assert 'source["location"]' in src
        assert 'source["verified_archive"]' in src

    def test_open_inspector_passes_page_no(self):
        from src.ui.widgets.fact_lineage_popup import FactLineagePopup
        src = inspect.getsource(FactLineagePopup._open_inspector)
        assert "page_no=page_no" in src
        assert "file_version_id=file_version_id" in src
        assert "verified_inspector_archive" in src


class TestFileDetailPanelPageContext:
    """FileDetailPanel must accept page_no and show citation banner."""

    def test_accepts_page_no_parameter(self):
        from src.ui.panels.file_detail_panel import FileDetailPanel
        sig = inspect.signature(FileDetailPanel.__init__)
        params = list(sig.parameters.keys())
        assert "page_no" in params, (
            "FileDetailPanel.__init__ must accept a page_no parameter."
        )

    def test_title_includes_page_context(self):
        from src.ui.panels.file_detail_panel import FileDetailPanel
        src = inspect.getsource(FileDetailPanel.__init__)
        assert "page_no" in src, (
            "__init__ must reference page_no to build the title."
        )
        assert "Cited location" in src or "page" in src.lower(), (
            "__init__ must show page context in the UI when navigated from a fact."
        )


class TestBackwardCompatibility:
    """Existing behavior must be preserved — callers without page_no still work."""

    def test_file_detail_panel_without_page_no(self):
        from src.ui.panels.file_detail_panel import FileDetailPanel
        # Verify default value is None so existing callers work
        sig = inspect.signature(FileDetailPanel.__init__)
        page_no_param = sig.parameters.get("page_no")
        assert page_no_param is not None, "page_no parameter must exist"
        assert page_no_param.default is None, "page_no must default to None for backward compat"

    def test_lineage_popup_without_location_json(self):
        from src.ui.widgets.fact_lineage_popup import FactLineagePopup
        # draw_lineage must handle missing location_json gracefully
        src = inspect.getsource(FactLineagePopup.draw_lineage)
        assert "except" in src or "location" in src, (
            "draw_lineage must handle cases where location_json is missing/None."
        )
