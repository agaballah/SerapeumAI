# -*- coding: utf-8 -*-
"""
JsonExtractor — BaseExtractor wrapper for .json files.

Extracts deterministic structured evidence from JSON files.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Optional

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)


class JsonExtractor(BaseExtractor):
    """Extracts structured data from .json files."""

    maturity = "PRODUCTION"

    @property
    def id(self) -> str:
        return "json-extractor-v1"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def supported_extensions(self) -> List[str]:
        return [".json"]

    def extract(self, file_path: str, context: Optional[Dict[str, Any]] = None) -> ExtractionResult:
        from src.engine.extractors.structured_source import extract_literal
        return extract_literal(self, file_path, context)
