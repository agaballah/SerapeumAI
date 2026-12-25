# -*- coding: utf-8 -*-
"""
TextExtractor — BaseExtractor wrapper for .txt, .md, .log files.

Extracts deterministic text evidence from plain-text files.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)


class TextExtractor(BaseExtractor):
    """Extracts text from .txt, .md, .log files."""

    maturity = "PRODUCTION"

    @property
    def id(self) -> str:
        return "text-extractor-v1"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def supported_extensions(self) -> List[str]:
        return [".txt", ".md", ".log"]

    def extract(self, file_path: str, context: Optional[Dict[str, Any]] = None) -> ExtractionResult:
        from src.engine.extractors.structured_source import extract_literal
        return extract_literal(self, file_path, context)
