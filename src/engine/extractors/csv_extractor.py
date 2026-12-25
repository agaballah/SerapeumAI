# -*- coding: utf-8 -*-
"""
CsvExtractor — BaseExtractor wrapper for .csv and .tsv files.

Extracts deterministic tabular evidence from CSV/TSV files.
"""
from __future__ import annotations

import csv
import io
import logging
import os
from typing import Any, Dict, List, Optional

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)


class CsvExtractor(BaseExtractor):
    """Extracts tabular data from .csv and .tsv files."""

    maturity = "PRODUCTION"

    @property
    def id(self) -> str:
        return "csv-extractor-v1"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def supported_extensions(self) -> List[str]:
        return [".csv", ".tsv"]

    def extract(self, file_path: str, context: Optional[Dict[str, Any]] = None) -> ExtractionResult:
        from src.engine.extractors.structured_source import extract_literal
        return extract_literal(self, file_path, context)
