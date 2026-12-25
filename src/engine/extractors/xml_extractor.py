# -*- coding: utf-8 -*-
"""
XmlExtractor — BaseExtractor wrapper for .xml files.

Extracts deterministic structured evidence from XML files.
"""
from __future__ import annotations

import logging
import os
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)


class XmlExtractor(BaseExtractor):
    """Extracts structured data from .xml files."""

    maturity = "PRODUCTION"

    @property
    def id(self) -> str:
        return "xml-extractor-v1"

    @property
    def version(self) -> str:
        return "1.0.1"

    @property
    def supported_extensions(self) -> List[str]:
        return [".xml"]

    def extract(self, file_path: str, context: Optional[Dict[str, Any]] = None) -> ExtractionResult:
        from src.engine.extractors.structured_source import extract_literal
        return extract_literal(self, file_path, context)
