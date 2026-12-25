# -*- coding: utf-8 -*-
"""
YamlExtractor — BaseExtractor wrapper for .yaml and .yml files.

Extracts deterministic structured evidence from YAML files.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

import yaml

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)


class YamlExtractor(BaseExtractor):
    """Extracts structured data from .yaml/.yml files."""

    maturity = "PRODUCTION"

    @property
    def id(self) -> str:
        return "yaml-extractor-v1"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def supported_extensions(self) -> List[str]:
        return [".yaml", ".yml"]

    def extract(self, file_path: str, context: Optional[Dict[str, Any]] = None) -> ExtractionResult:
        from src.engine.extractors.structured_source import extract_literal
        return extract_literal(self, file_path, context)
