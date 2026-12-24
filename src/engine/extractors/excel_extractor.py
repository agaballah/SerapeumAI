# -*- coding: utf-8 -*-
"""
ExcelExtractor — BaseExtractor wrapper for .xls, .xlsx, .xlsm files.

Uses openpyxl for .xlsx/.xlsm and xlrd for .xls.
Returns register_row records compatible with ExtractJob persistence.
"""
from __future__ import annotations

import logging
import os
import zipfile
from typing import Any, Dict, List, Optional

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)


class ExcelExtractor(BaseExtractor):
    """Extracts structured data from Excel files."""

    maturity = "VERIFIED"

    @property
    def id(self) -> str:
        return "excel-extractor-v1"

    @property
    def version(self) -> str:
        return "1.0.1"

    @property
    def supported_extensions(self) -> List[str]:
        return [".xls", ".xlsx", ".xlsm"]

    def extract(self, file_path: str, context: Optional[Dict[str, Any]] = None) -> ExtractionResult:
        context = context or {}
        source_path = os.path.abspath(file_path or "")
        file_name = os.path.basename(source_path)
        doc_id = context.get("doc_id", "unknown")
        ext = os.path.splitext(source_path)[1].lower()

        records: List[Dict[str, Any]] = []
        diagnostics: List[str] = []
        external={"hyperlinks":0,"linked_content":0}

        def update_stage(stage: str, msg: str = "", **extra: Any) -> None:
            cb = context.get("on_stage")
            if callable(cb):
                cb(stage, msg, **extra)

        try:
            if not os.path.exists(source_path):
                raise FileNotFoundError(f"File not found: {source_path}")

            update_stage("INITIALIZING", f"Loading Excel file: {ext}", source_path=source_path)

            if ext == ".xls":
                records, diagnostics = self._extract_xls(source_path, doc_id)
            elif ext in (".xlsx", ".xlsm"):
                from src.engine.extractors.document_preflight import validate_office_package
                external=validate_office_package(source_path)
                records, diagnostics, formula_holds = self._extract_xlsx(source_path, doc_id)
            else:
                raise ValueError(f"Unsupported Excel extension: {ext}")

            holds=["Legacy binary workbook cache/formulas cannot be distinguished by xlrd"] if ext==".xls" else self._xlsx_coverage(source_path)
            from src.engine.extractors.document_preflight import external_content_holds
            holds.extend(external_content_holds(external))
            if ext in (".xlsx", ".xlsm"):
                holds.extend(formula_holds)
            update_stage("FINALIZING", f"Extracted {len(records)} row record(s)")

            return ExtractionResult(
                records=records,
                diagnostics=diagnostics,
                metadata={
                    "row_count": len(records),
                    "external_relationship_counts":external,
                    "doc_id": doc_id,
                    "source_path": source_path,
                    "file_name": file_name,
                    "file_size": self._safe_size(source_path),
                    "partial":bool(holds),
                    "coverage_holds":holds,
                },
                success=True,
            )

        except Exception as exc:
            logger.exception("[ExcelExtractor] Failed on %s", source_path)
            return ExtractionResult(
                success=False,
                diagnostics=[str(exc)],
                metadata={
                    "row_count": 0,
                    "doc_id": doc_id,
                    "source_path": source_path,
                    "file_name": file_name,
                    "file_size": self._safe_size(source_path),
                },
            )

    def _extract_xls(self, source_path: str, doc_id: str) -> tuple[list[dict], list[str]]:
        """Extract data from .xls using xlrd."""
        records: List[Dict[str, Any]] = []
        diagnostics: List[str] = []

        try:
            import xlrd
        except ImportError:
            raise RuntimeError("xlrd is not installed. Cannot parse .xls files.")

        try:
            wb = xlrd.open_workbook(source_path)
            for sheet in wb.sheets():
                sheet_name = sheet.name
                for row_idx in range(sheet.nrows):
                    row_data = {}
                    for col_idx in range(sheet.ncols):
                        cell = sheet.cell(row_idx, col_idx)
                        value = cell.value
                        if value != "":
                            row_data[f"col_{col_idx}"] = {"saved_value":value,"status":"LEGACY_VALUE_OR_CACHE_UNVERIFIED"}
                    if row_data:
                        records.append({
                            "type": "register_row",
                            "data": {
                                "sheet_name": sheet_name,
                                "row_index": row_idx + 1,
                                "content": row_data,
                            },
                            "provenance": {"sheet": sheet_name, "row": row_idx + 1},
                        })
            diagnostics.append(f"xlrd parsed {len(records)} row(s) from {len(wb.sheets())} sheet(s)")
        except Exception as e:
            raise RuntimeError(f"xlrd failed: {e}") from e

        return records, diagnostics

    @staticmethod
    def _xlsx_coverage(source_path):
        # Native cells are not the whole workbook. Explicitly identify package
        # parts requiring a separate visual/semantic reader; never execute macros
        # or fetch external workbook links.
        with zipfile.ZipFile(source_path) as archive:
            names=archive.namelist()
        groups={
            "Workbook drawings, images or charts":"xl/drawings/",
            "Workbook charts":"xl/charts/",
            "Workbook comments":"xl/comments",
            "Workbook external links":"xl/externalLinks/",
            "Workbook embedded objects":"xl/embeddings/",
            "Workbook pivot tables":"xl/pivot",
            "Workbook macro code (not executed)":"xl/vbaProject",
            "Workbook printer settings":"xl/printerSettings/",
        }
        return [label+" not interpreted" for label,prefix in groups.items() if any(n.startswith(prefix) for n in names)]

    def _extract_xlsx(self, source_path: str, doc_id: str) -> tuple[list[dict], list[str], list[str]]:
        """Extract data from .xlsx/.xlsm using openpyxl."""
        records: List[Dict[str, Any]] = []
        diagnostics: List[str] = []

        import openpyxl
        from datetime import date, datetime, time
        from src.engine.extractors.excel_array_evidence import array_evidence
        formula_holds=[]

        def safe(value):
            return value.isoformat() if isinstance(value, (date, datetime, time)) else value
        # Preserve formula expression and its saved cache separately. Never
        # evaluate or represent that cache as a verified current calculation.
        wb = openpyxl.load_workbook(source_path, read_only=True, data_only=False, keep_links=False)
        cache = None
        archive = None
        try:
            archive=zipfile.ZipFile(source_path)
            cache = openpyxl.load_workbook(source_path, read_only=True, data_only=True, keep_links=False)
            for sheet_name in wb.sheetnames:
                ws=wb[sheet_name]
                cached=cache[sheet_name]
                memberships,holds=array_evidence(archive,getattr(ws,"_worksheet_path",None))
                formula_holds.extend(f"{sheet_name}: {hold}" for hold in holds)
                # Spreadsheet dimension hints may be stale or deliberately
                # undersized; stream the actual stored rows rather than trust them.
                ws.reset_dimensions()
                cached.reset_dimensions()
                from itertools import zip_longest
                for row_idx,(row,cache_row) in enumerate(zip_longest(ws.iter_rows(),cached.iter_rows()),1):
                    if row is None or cache_row is None or len(row)!=len(cache_row):
                        raise ValueError(f"Formula/cache source row mismatch at {sheet_name}!{row_idx}")
                    row_data={}
                    for col_idx,(cell,cached_cell) in enumerate(zip(row,cache_row),1):
                        value=cell.value
                        membership=memberships.get((row_idx,col_idx))
                        if membership and membership["status"]=="ARRAY_FORMULA_FOLLOWER":
                            row_data[f"col_{col_idx}"]={
                                "formula":None,"cached_value":safe(cached_cell.value),"status":"CACHE_UNVERIFIED",
                                "array_formula_membership":membership}
                        elif membership and membership["status"]=="ARRAY_RELATIONSHIP_HELD" and cell.data_type!="f":
                            row_data[f"col_{col_idx}"]={
                                "saved_value":safe(value),"status":"ARRAY_RELATIONSHIP_HELD",
                                "array_formula_membership":membership}
                        elif cell.data_type=="f":
                            if isinstance(value,str):
                                formula=value
                            elif hasattr(value,"__dict__"):
                                # openpyxl ArrayFormula/DataTableFormula are
                                # objects: str(object) is a non-source address.
                                formula={"kind":type(value).__name__,"attributes":dict(value.__dict__)}
                            else:
                                raise ValueError(f"Unsupported formula representation at {sheet_name}!{row_idx}:{col_idx+1}")
                            row_data[f"col_{col_idx}"]={"formula":formula,
                                "cached_value":safe(cached_cell.value),"status":"CACHE_UNVERIFIED"}
                            if membership:
                                if membership["status"]=="ARRAY_RELATIONSHIP_HELD":
                                    # Preserve genuine nonempty expressions, but never a
                                    # synthesized bare equals placeholder.
                                    if formula=="=":
                                        row_data[f"col_{col_idx}"]["formula"]=None
                                    row_data[f"col_{col_idx}"]["status"]="ARRAY_RELATIONSHIP_HELD"
                                row_data[f"col_{col_idx}"]["array_formula_membership"]=membership
                        elif value is not None and value!="":
                            row_data[f"col_{col_idx}"]=safe(value)
                    if row_data:
                        records.append({"type":"register_row","data":{"sheet_name":sheet_name,
                            "row_index":row_idx,"content":row_data},"provenance":{"sheet":sheet_name,"row":row_idx}})
            diagnostics.append(f"openpyxl parsed {len(records)} row(s) from {len(wb.sheetnames)} sheet(s), including hidden sheets: "+", ".join(f"{ws.title} ({ws.sheet_state})" for ws in wb.worksheets))
        finally:
            wb.close()
            if archive is not None:
                archive.close()
            if cache is not None:
                cache.close()
        return records, diagnostics, formula_holds

    def _safe_size(self, path: str) -> int:
        try:
            return int(os.path.getsize(path))
        except Exception:
            return 0
