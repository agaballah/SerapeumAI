import logging
import csv
from typing import List, Dict, Any, Optional
import io
import math
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)

class P6Extractor(BaseExtractor):
    """
    Extracts data from Primavera P6 XER and XML files.
    Focuses on: PROJECT, WBSS, TASK (Activity), TASKPRED (Relationship).
    """
    maturity = "PRODUCTION"

    @property
    def id(self) -> str:
        return "p6-extractor-standard"
        
    @property
    def version(self) -> str:
        return "1.2.0"
        
    @property
    def supported_extensions(self) -> List[str]:
        return [".xer"] # XML validation later

    def extract(self, file_path: str, context: Dict[str, Any] = None) -> ExtractionResult:
        records = []
        diagnostics = []
        
        try:
            from src.engine.extractors.document_preflight import check_source_size,MAX_XER_BYTES
            check_source_size(file_path,MAX_XER_BYTES,"XER")
            with open(file_path, 'r', encoding='latin-1') as f: # XER often latin-1 or cp1252
                content = f.read(MAX_XER_BYTES+1)
                if len(content)>MAX_XER_BYTES:raise ValueError("XER source exceeds local reader budget")
                
            raw_rows = []
            tables = self._parse_xer(content, raw_rows=raw_rows)
            
            # Keep every source row before the derived projection mutates task
            # fields or joins relationships. The original byte archive remains
            # authoritative; the Latin-1 decode is reversible.
            context = context or {}
            for raw in raw_rows:
                records.append({
                    "type": "p6_raw_row",
                    "data": {**raw, "run_id": context.get("run_id")},
                    "provenance": {"table": raw["source_table"], "line": raw["source_line"]},
                })

            # Raw evidence is independent of projection. A malformed or
            # ambiguous required ID cannot cause the entire input to roll back.
            source_lines = defaultdict(list)
            for raw in raw_rows:
                source_lines[raw["source_table"]].append(raw["source_line"])
            holds = []
            def hold(table, index, reason):
                holds.append({"table": table, "source_line": source_lines[table][index], "reason": reason})
            def qualified(table, id_key, extra_required=()):
                rows = tables.get(table, [])
                counts = Counter(row.get(id_key) for row in rows)
                valid = []
                for i, row in enumerate(rows):
                    identity = row.get(id_key)
                    if not identity or counts[identity] != 1 or any(not row.get(field) for field in extra_required):
                        hold(table, i, "MISSING_OR_AMBIGUOUS_PROJECTION_IDENTITY")
                        continue
                    valid.append(dict(row))
                return valid

            projects = qualified("PROJECT", "proj_id")
            project_ids = {r["proj_id"] for r in projects}
            for row in projects:
                records.append({"type": "p6_project", "data": row, "provenance": {"table": "PROJECT"}})
            for row in qualified("PROJWBS", "wbs_id", ("proj_id",)):
                records.append({"type": "p6_wbs", "data": row, "provenance": {"table": "PROJWBS"}})

            tasks = qualified("TASK", "task_id", ("proj_id",))
            # A blank WBS is source evidence, not an invalid activity ID.
            # Keep the normalized activity (empty projection sentinel only);
            # do not insert a fictitious WBS parent.
            eligible_ids = {r["task_id"] for r in tasks}
            for i,row in enumerate(tables.get("TASK", [])):
                if row.get("task_id") in eligible_ids and not row.get("wbs_id"):
                    hold("TASK", i, "ACTIVITY_WBS_NOT_DECLARED")
            task_map = {r["task_id"]: r for r in tasks}
            relations = []
            for i, raw in enumerate(tables.get("TASKPRED", [])):
                row = dict(raw)
                succ_id, pred_id = row.get("task_id"), row.get("pred_task_id")
                succ, pred = task_map.get(succ_id), task_map.get(pred_id)
                project_id = row.get("proj_id")
                if not succ_id or not pred_id:
                    hold("TASKPRED", i, "MISSING_RELATION_ENDPOINT"); continue
                if not project_id:
                    # TASKPRED project identity can be absent. Only derive it
                    # from unambiguous local successor/predecessor source rows;
                    # cross-project or incomplete linkage remains raw evidence.
                    if not succ or not pred or succ["proj_id"] not in project_ids or pred["proj_id"] != succ["proj_id"]:
                        hold("TASKPRED", i, "RELATION_PROJECT_ID_UNRESOLVED"); continue
                    project_id = succ["proj_id"]
                    row["projection_project_basis"] = "UNIQUE_SAME_PROJECT_TASK_ENDPOINTS"
                elif succ and project_id != succ["proj_id"]:
                    hold("TASKPRED", i, "RELATION_PROJECT_CONTRADICTS_SUCCESSOR"); continue
                else:
                    row["projection_project_basis"] = "EXPLICIT_SOURCE_PROJECT_ID"
                row["projection_project_id"] = project_id
                row["source_line"] = source_lines["TASKPRED"][i]
                # Preserve the native XER lag in hours, or explicitly unknown.
                a, b = row.get("lag_hr_cnt"), row.get("lag")
                present = [v for v in (a,b) if v not in (None,"")]
                try:
                    values = [Decimal(str(v)) for v in present]
                    if any(not v.is_finite() for v in values) or len(set(values)) > 1:
                        raise InvalidOperation
                    row["projection_lag"] = float(values[0]) if values else None
                    if row["projection_lag"] is not None and not math.isfinite(row["projection_lag"]):
                        raise InvalidOperation
                except (InvalidOperation, ValueError, OverflowError):
                    row["projection_lag"] = None
                    hold("TASKPRED", i, "INVALID_OR_CONTRADICTORY_LAG")
                if not present:
                    hold("TASKPRED", i, "RELATION_LAG_NOT_DECLARED")
                relations.append(row)
                if succ and pred:
                    succ.setdefault("predecessor_ids", []).append(pred_id)
                    pred.setdefault("successor_ids", []).append(succ_id)

            if tasks:
                for row in tasks:
                    # Refine Float & Critical Path Logic
                    float_hr = row.get("total_float_hr_cnt")
                    is_critical = None
                    row["total_float_hours"] = None
                    row["total_float"] = None
                    row["total_float_days"] = None

                    try:
                        if float_hr not in (None, ""):
                            f_val = float(float_hr)
                            total_float_days = round(f_val / 8.0, 2)
                            is_critical = f_val <= 0
                            row["total_float_hours"] = f_val
                            row["total_float"] = total_float_days
                            row["total_float_days"] = total_float_days
                            row["total_float_basis"] = "8-hour equivalent; calendar not verified"
                    except (ValueError, TypeError):
                        row["total_float_hours"] = None
                        row["total_float"] = None
                        row["total_float_days"] = None

                    row["is_critical"] = is_critical
                    
                    # Create Activity Record
                    records.append({
                        "type": "p6_activity",
                        "data": row,
                        "provenance": {
                            "table": "TASK", 
                            "has_logic": "predecessor_ids" in row
                        }
                    })

            # Project only qualified relationships; raw TASKPRED rows are
            # still retained regardless of projection disposition.
            for row in relations:
                records.append({"type":"p6_relation", "data":row,
                    "provenance":{"table":"TASKPRED","line":row["source_line"],
                                  "project_basis":row["projection_project_basis"]}})
            # Latin-1 preserves byte identity; it does not prove the original
            # P6 export code page. Unqualified high bytes (e.g. in currency
            # symbols) must never be represented as certified Unicode text.
            non_ascii_count=0
            non_ascii_locations=[]
            for raw in raw_rows:
                for index,value in enumerate(raw["field_values"]):
                    if not value.isascii():
                        non_ascii_count+=1
                        if len(non_ascii_locations)<50:
                            non_ascii_locations.append({"source_table":raw["source_table"],
                                "source_line":raw["source_line"],"field_index":index,
                                "field":raw["field_names"][index]})
            metadata={"raw_xer_row_count":len(raw_rows),
                      "raw_xer_table_counts":{k:len(v) for k,v in tables.items()},
                      "raw_xer_encoding":"latin-1",
                      "calendar_status":"RAW_SOURCE_ONLY_NOT_INTERPRETED",
                      "projection_holds":holds,
                      "raw_xer_text_disposition":{"status":"UNDECLARED_CODEPAGE_BYTE_REVERSIBLE" if non_ascii_count else "ASCII_LITERAL",
                                "fields_requiring_codepage_review":non_ascii_count,"preview_locations":non_ascii_locations}}
            if holds or not projects or not tasks:
                metadata.update(partial=True,coverage_holds=["Some XER source rows lack unambiguous projection data; exact raw rows retained."])
            if non_ascii_count:
                metadata["partial"]=True
                metadata.setdefault("coverage_holds",[]).append("XER non-ASCII source bytes retained reversibly; original export code page is unqualified. Do not treat affected field text or symbols as certified Unicode.")
            return ExtractionResult(records=records, diagnostics=diagnostics, success=True, metadata=metadata)            
        except Exception as e:
            logger.error(f"P6 Extraction failed: {e}")
            return ExtractionResult(success=False, diagnostics=[str(e)])

    def _parse_xer(self, content: str, *, raw_rows=None) -> Dict[str, List[Dict[str, str]]]:
        """
        Custom XER Parser.
        XER structure:
        %T  TableName
        %F  Field1  Field2 ...
        %R  Val1    Val2 ...
        """
        tables = {}
        lines = content.splitlines()
        
        current_table = None
        fields = []
        
        for line_no, line in enumerate(lines, 1):
            if not line.strip(): continue
            
            parts = line.split('\t')
            type_code = parts[0]
            
            if type_code == '%T':
                current_table = parts[1]
                tables.setdefault(current_table, [])
                fields = []
            elif type_code == '%F':
                fields = parts[1:]
            elif type_code == '%R':
                if not current_table or not fields:
                    continue
                values = parts[1:]
                if len(values)>len(fields):
                    raise ValueError(f'XER row has extra fields in {current_table}')
                # Omitted trailing fields remain unknown, not zero or inferred.
                if raw_rows is not None:
                    raw_rows.append({"source_table":current_table,"source_line":line_no,
                                     "field_names":list(fields),"field_values":list(values)})
                values += ['']*(len(fields)-len(values))
                row = dict(zip(fields, values))
                tables[current_table].append(row)
                
        return tables
