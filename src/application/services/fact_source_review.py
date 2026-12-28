"""Review source assertions without turning matching text into engineering truth.

The raw extraction remains unchanged. Matching occurs only against version-bound
native records from current project documents; the selected fact's exact lineage
may still be historical and is available separately for audit.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal

from src.application.services.file_inspector_presentation import verified_inspector_archive

# Deliberately bounded: same explicit label, same stated unit, different number.
# This is a possible conflict for an engineer, not a claim of equivalent scope.
_NUMERIC = re.compile(
    r"(?P<label>[^:\n]{12,120}):\s*(?:shall be\s+|must be\s+)?"
    r"(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>mm|cm|m|m²|m³|kg|kPa|MPa|kN)\s*\.?$"
)
_MAX_RECORDS = 2000
_MAX_MATCHES = 100


def _dict(value):
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _normal(text):
    # Ignore layout whitespace only. Do not remove negation or case, units,
    # punctuation, clause numbers or qualifiers.
    return " ".join(str(text or "").split()).strip(" \t\r\n-•*")


def _native_location(row):
    meta = _dict(row["metadata_json"])
    ext = str(row["file_ext"]).lower()
    if ext == ".pdf" and meta.get("evidence_quality") == "NATIVE" and meta.get("composition") == "vector":
        from src.engine.extractors.pdfium_text_evidence import mode_scope
        if not mode_scope(meta.get("pdfium_raw_text_manifest") or {}):
            return f"Page {row['page_no']}"
    if ext == ".docx" and meta.get("evidence_quality") == "NATIVE_LOGICAL" and meta.get("location_kind") == "paragraph":
        return meta.get("location") or None
    if ext in (".txt", ".md", ".log") and meta.get("source_type") == "text" and meta.get("extractor") == "text-extractor-v1":
        return "Native text"
    return None


def _lines(text):
    for match in re.finditer(r"[^\r\n]+", text or ""):
        literal = match.group()
        if _normal(literal):
            yield literal, match.start(), match.end()


def _verified(db, row, cache, *, current=True):
    key = (row["sha256"], row["archive_relpath"], row["source_path"] if current else None)
    if key not in cache:
        try:
            verified_inspector_archive(db, row)
            from src.infra.persistence.original_archive import current_mounted_source_matches
            cache[key] = not current or current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"])
        except (ValueError, OSError):
            cache[key] = False
    return cache[key]


def fact_source_review(db, fact_id):
    """Exact source inputs + related current evidence for a selected fact.

    No write, no AI, no authority promotion. Related matches show original
    extracted literal and offsets, preserving copied/repeated occurrences.
    """
    project = getattr(db, "project_id", None)
    result = {"status": "HOLD", "reason": "EXACT_PROJECT_FACT_REQUIRED",
              "sources": [], "matches": [], "unique_matching_hashes": 0,
              "review_only": True, "truncated": False}
    if not project or not fact_id:
        return result
    fact = db.execute("SELECT * FROM facts WHERE fact_id=? AND project_id=?",
                      (fact_id, project)).fetchone()
    if not fact:
        return result
    fact = dict(fact)
    result["fact"] = fact
    cache = {}
    inputs = db.execute("""
        SELECT fi.location_json, fi.input_kind, fv.*, fr.project_id,
        EXISTS(SELECT 1 FROM documents d WHERE d.project_id=fr.project_id
          AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256) AS is_current,
        (SELECT status FROM extraction_runs er WHERE er.file_version_id=fv.file_version_id
            ORDER BY er.rowid DESC LIMIT 1) AS extraction_status
        FROM fact_inputs fi JOIN file_versions fv ON fv.file_version_id=fi.file_version_id
        JOIN file_registry fr ON fr.file_id=fv.file_id
        WHERE fi.fact_id=? AND fr.project_id=? ORDER BY fv.source_path,fi.location_json
        """, (fact_id, project)).fetchall()
    seed = None
    for raw in inputs:
        row = dict(raw)
        location = _dict(row["location_json"])
        page = location.get("page_or_slide", location.get("page"))
        page = page if type(page) is int and page > 0 else None
        verified = _verified(db, row, cache,current=False)
        actual_current=bool(row["is_current"]) and _verified(db,row,cache)
        source = {"file_version_id": row["file_version_id"], "source_path": row["source_path"],
                  "sha256": row["sha256"], "page_no": page, "location": location,
                  "verified_archive": verified, "is_current": actual_current,
                  "extraction_status": row["extraction_status"]}
        result["sources"].append(source)
        if not (verified and actual_current and row["extraction_status"] == "SUCCESS"
                and page and isinstance(location.get("snippet"), str)):
            continue
        record = db.execute("SELECT * FROM pdf_pages WHERE file_version_id=? AND page_no=?",
                            (row["file_version_id"], page)).fetchone()
        if not record:
            continue
        rec = dict(record)
        rec["file_ext"] = row["file_ext"]
        if not _native_location(rec):
            continue
        wanted = _normal(location["snippet"])
        # A truncated or inferred snippet cannot seed full-literal matching.
        if not 12 <= len(wanted) < 500:
            continue
        if any(_normal(literal) == wanted for literal, _, _ in _lines(rec["text_content"])):
            if seed is not None and seed != wanted:
                result["reason"] = "MULTIPLE_DISTINCT_SOURCE_ASSERTIONS"
                return result
            seed = wanted

    if fact["fact_type"]=="project.observation.native_statement":
        from src.application.services.related_evidence_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.written_quantity_occurrence":
        from src.application.services.source_quantity_observations import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.ifc_workbook_quantity_reconciliation":
        from src.application.services.quantity_register_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.drawing_note_reconciliation":
        from src.application.services.drawing_note_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.pdf_visual_region":
        from src.application.services.pdf_visual_region_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.ruled_table_source":
        from src.application.services.ruled_table_source_review import review_saved_table_fact
        return review_saved_table_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.tender_schedule_item":
        from src.application.services.tender_schedule_reconciliation import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.door_workgroup":
        from src.application.services.door_workgroup_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.drawing_schedule_reconciliation":
        from src.application.services.drawing_schedule_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.drawing_view_register":
        from src.application.services.drawing_view_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.drawing_sheet_register":
        from src.application.services.drawing_sheet_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.pdf_drawing_region":
        from src.application.services.pdf_drawing_source_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.written_drawing_dimension":
        from src.application.services.drawing_quantity_inputs import review_written_dimension_fact
        return review_written_dimension_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.written_requirement_value":
        from src.application.services.requirement_limit_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.schedule_logic_screen":
        from src.application.services.authoritative_schedule_skill import review_logic_fact
        return review_logic_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.explicit_revision_difference":
        from src.application.services.engineering_document_workflow import review_revision_fact
        return review_revision_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.space_area_source":
        from src.application.services.ifc_space_takeoff_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.ifc_material_assignment_source":
        from src.application.services.ifc_material_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.ifc_distribution_system_source":
        from src.application.services.ifc_distribution_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"]=="project.observation.cobie_component_type_reference":
        from src.application.services.cobie_component_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"] in ("project.observation.cobie_space_reconciliation","project.observation.cobie_door_reconciliation"):
        from src.application.services.cobie_space_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"] == "project.observation.printed_programme_label":
        from src.application.services.schedule_print_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"] == "project.observation.mpp_native_schedule":
        from src.application.services.mpp_programme_review import review_fact
        return review_fact(db,fact,result)
    if fact["fact_type"] == "project.observation.raster_visual_region":
        from src.application.services.raster_dimension_review import review_visual_fact
        return review_visual_fact(db,fact,result)
    if fact["fact_type"] == "project.observation.raster_dimension":
        from src.application.services.raster_dimension_review import review_raster_dimension_fact
        return review_raster_dimension_fact(db,fact,result)
    if fact["fact_type"] in ("project.assertion.bid_current","project.assertion.bid_prior"):
        from src.application.services.bid_fact_review import review_bid_fact
        return review_bid_fact(db,fact,result)
    if seed is None:
        result["reason"] = "NO_CURRENT_EXACT_NATIVE_ASSERTION"
        return result

    return _compare_assertion(db, project, seed, result, cache)


def _compare_assertion(db, project, seed, result, cache):
    numeric = _NUMERIC.fullmatch(seed)
    label = numeric.group("label") if numeric else seed
    # A search prefilter only; final matching is exact on full line.
    token = max(re.findall(r"[^\W_]+", label), key=len, default="")
    if not token:
        result["reason"] = "NO_SEARCHABLE_LITERAL"
        return result
    rows = db.execute("""
        SELECT p.*, fv.source_path, fv.file_ext, fv.sha256, fv.archive_relpath, fr.file_id, er.status AS extraction_status
        FROM pdf_pages p JOIN file_versions fv ON fv.file_version_id=p.file_version_id
        JOIN file_registry fr ON fr.file_id=fv.file_id
        JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
        LEFT JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs
                                             WHERE file_version_id=fv.file_version_id)
        WHERE fr.project_id=? AND fv.file_ext IN ('.pdf','.docx','.txt','.md','.log')
          AND instr(p.text_content,?)>0 ORDER BY fv.source_path,p.page_no LIMIT ?
        """, (project, token, _MAX_RECORDS + 1)).fetchall()
    result["truncated"] = len(rows) > _MAX_RECORDS
    coverage_holds = []
    for raw in rows[:_MAX_RECORDS]:
        row = dict(raw)
        loc = _native_location(row)
        for literal, start, end in _lines(row["text_content"]):
            line = _normal(literal)
            relation = None
            if line == seed:
                relation = "EXACT_TEXT"
            elif numeric:
                other = _NUMERIC.fullmatch(line)
                if (other and other.group("label") == numeric.group("label")
                        and other.group("unit") == numeric.group("unit")
                        and Decimal(other.group("number")) != Decimal(numeric.group("number"))):
                    relation = "POSSIBLE_DIFFERING_VALUE"
            if not relation:
                continue
            if not loc or row["extraction_status"] != "SUCCESS" or not _verified(db, row, cache):
                hold={"source_path": row["source_path"],
                      "file_version_id": row["file_version_id"],
                      "record_id": row["page_id"],
                      "reason": "RELATED_SOURCE_NOT_VERIFIED_NATIVE"}
                if len(coverage_holds)<_MAX_MATCHES and hold not in coverage_holds:
                    coverage_holds.append(hold)
                elif hold not in coverage_holds:
                    result["truncated"]=True
                continue
            if len(result["matches"]) >= _MAX_MATCHES:
                result["truncated"] = True
                break
            result["matches"].append({
                "relation": relation, "literal": literal, "char_start": start, "char_end": end,
                "record_id": row["page_id"], "page_no": row["page_no"],
                "location_label": (f"Line {row['text_content'].count(chr(10),0,start)+1}"
                                   if loc == "Native text" else loc),
                "file_version_id": row["file_version_id"], "source_path": row["source_path"],
                "sha256": row["sha256"], "file_id": row["file_id"],
            })
        if result["truncated"] and len(result["matches"]) >= _MAX_MATCHES:
            break
    result.update(status="REVIEW_ONLY", reason="SOURCE_ASSERTIONS_NOT_PROJECT_APPROVAL",
                  coverage_holds=coverage_holds,
                  unique_matching_hashes=len({r["sha256"] for r in result["matches"] if r["relation"] == "EXACT_TEXT"}))
    return result


def compare_selected_block(db, project_id, selected):
    """Reconcile only full literals in the exact current selected native block.

    A selected FTS block is not itself a source identity: require the bound
    current native record and exact archived version before comparing. This
    result is persisted and re-derived before a requirement review is approved.
    """
    out = {"status": "HOLD", "reason": "NO_EXACT_CURRENT_NATIVE_ASSERTION",
           "assertions": [], "review_only": True}
    if not project_id or getattr(db, "project_id", None) != project_id:
        return out
    row = db.execute("""
        SELECT b.text AS block_text,b.page_index,p.*,fv.source_path,fv.file_ext,
               fv.sha256,fv.archive_relpath,fr.file_id,er.status AS extraction_status
        FROM doc_blocks b JOIN documents d ON d.doc_id=b.doc_id
        JOIN file_versions fv ON fv.file_version_id=b.file_version_id
            AND d.file_hash=fv.sha256 AND d.abs_path=fv.source_path
        JOIN file_registry fr ON fr.file_id=fv.file_id AND fr.project_id=d.project_id
        JOIN pdf_pages p ON p.file_version_id=fv.file_version_id AND p.page_no=b.page_index+1
        JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs
                                             WHERE file_version_id=fv.file_version_id)
        WHERE d.project_id=? AND b.doc_id=? AND b.block_id=? AND b.file_version_id=?
        AND er.status='SUCCESS'
        """, (project_id, selected["doc_id"], selected["block_id"], selected["file_version_id"])).fetchone()
    if not row:
        return out
    row = dict(row)
    cache = {}
    quote = selected["quote"]
    if (row["block_text"] != quote or row["sha256"] != selected["source_sha256"]
            or row["archive_relpath"] != selected["archive_relpath"]
            or not _native_location(row) or not _verified(db, row, cache)):
        return out
    source_lines = {_normal(literal) for literal, _, _ in _lines(row["text_content"])}
    # Every selected substantive line must be traceable to the native record;
    # do not reconstruct an assertion from joined fragments or pick just one
    # favorable line in a multi-clause block.
    chosen = list(dict.fromkeys(_normal(literal) for literal, _, _ in _lines(quote)
                                if len(_normal(literal)) >= 12))
    if not chosen or len(chosen) > 20 or any(line not in source_lines or len(line) >= 500 for line in chosen):
        out["reason"] = "SELECT_NARROWER_EXACT_NATIVE_CLAUSE"
        return out
    for seed in chosen:
        compared = _compare_assertion(db, project_id, seed,
            {"status": "HOLD", "matches": [], "review_only": True, "truncated": False}, cache)
        out["assertions"].append({"assertion": seed, **compared})
    if any(a["status"] != "REVIEW_ONLY" or a["truncated"] or a.get("coverage_holds")
           or not any(m["relation"] == "EXACT_TEXT" and m["file_version_id"] == selected["file_version_id"]
                      and m["record_id"] == row["page_id"] for m in a["matches"])
           for a in out["assertions"]):
        out["reason"] = "RELATED_SOURCE_COMPARISON_INCOMPLETE"
        return out
    if any(m["relation"] == "POSSIBLE_DIFFERING_VALUE" for a in out["assertions"] for m in a["matches"]):
        out["reason"] = "POSSIBLE_PROJECT_SOURCE_DISAGREEMENT"
        return out
    out.update(status="REVIEW_ONLY", reason="EXACT_TEXT_REVIEW_NO_DETECTED_DIFFERING_VALUE")
    return out


# A deliberately narrow first automatic project-fact layer. Generic document
# facts describe the document itself; they are not shared project subjects.
ASSERTION_TYPE = "project.assertion.numeric"
ASSERTION_METHOD = "native_source_assertion.v1"


def build_numeric_source_assertions(db, project_id, snapshot_id):
    """Build candidate-only explicit numeric assertions, preserving occurrences.

    Exact full native line, literal label and stated unit are required. A
    matching label is a possible shared subject, not engineering equivalence.
    """
    import hashlib
    from src.domain.facts.models import Fact, FactInput, FactStatus, ValueType

    if getattr(db, "project_id", None) != project_id:
        return []
    rows = db.execute("""
        SELECT p.*,fv.source_path,fv.file_ext,fv.sha256,fv.archive_relpath,
               fr.file_id,er.status AS extraction_status
        FROM pdf_pages p JOIN file_versions fv ON fv.file_version_id=p.file_version_id
        JOIN file_registry fr ON fr.file_id=fv.file_id
        JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path
                         AND d.file_hash=fv.sha256
        JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs
                                             WHERE file_version_id=fv.file_version_id)
        WHERE fr.project_id=? AND fv.file_version_id=? AND er.status='SUCCESS'
        AND fv.file_ext IN ('.pdf','.docx','.txt','.md','.log')
        ORDER BY p.page_no
        """, (project_id, snapshot_id)).fetchall()
    if not rows:
        return []
    cache, facts = {}, {}
    now = db._ts()
    for raw in rows:
        row = dict(raw)
        location = _native_location(row)
        if not location:
            continue
        if not _verified(db,row,cache):
            raise ValueError("Native assertion archive failed source verification")
        for literal, start, end in _lines(row["text_content"]):
            match = _NUMERIC.fullmatch(_normal(literal))
            if not match:
                continue
            label, unit = match["label"], match["unit"]
            # Keep labels exact, including qualifiers; don't normalize case,
            # remove identifiers, or convert between potentially different units.
            value = format(Decimal(match["number"]).normalize(), "f")
            identity = json.dumps([project_id,snapshot_id,label,unit,value],ensure_ascii=False)
            fid = "fact_assertion_" + hashlib.sha256(identity.encode()).hexdigest()
            if fid not in facts:
                facts[fid] = Fact(
                    fact_id=fid, project_id=project_id, fact_type=ASSERTION_TYPE,
                    subject_kind="explicit_source_label", subject_id=label,
                    as_of={"file_version_id":snapshot_id},
                    scope={"comparison":"EXACT_LABEL_AND_UNIT_REVIEW_ONLY"},
                    value_type=ValueType.NUM, value=value, unit=unit,
                    status=FactStatus.CANDIDATE, method_id=ASSERTION_METHOD,
                    created_at=now, updated_at=now,
                )
            occurrence = {"source_file":row["source_path"], "source_type":row["file_ext"],
                "page_or_slide":row["page_no"], "record_id":row["page_id"],
                "location_label":location, "snippet":literal,
                "char_start":start, "char_end":end}
            # Existing fact_inputs key is (fact_id,file_version_id).
            # Keep all occurrences in the existing location payload, with
            # the first location as the normal inspector navigation anchor.
            if not facts[fid].inputs:
                facts[fid].inputs.append(FactInput(snapshot_id,{**occurrence,"occurrences":[]}))
            facts[fid].inputs[0].location["occurrences"].append(occurrence)
    return list(facts.values())


def current_numeric_assertion_group(db, project_id, label, unit):
    """Read eligible current persisted members with exact source lineage."""
    if getattr(db,"project_id",None)!=project_id:
        return []
    rows=db.execute("""
        SELECT f.*,fv.source_path,fv.sha256,fv.archive_relpath
        FROM facts f JOIN file_versions fv
          ON fv.file_version_id=json_extract(f.as_of_json,'$.file_version_id')
        JOIN file_registry fr ON fr.file_id=fv.file_id AND fr.project_id=f.project_id
        JOIN documents d ON d.project_id=f.project_id AND d.abs_path=fv.source_path
                        AND d.file_hash=fv.sha256
        JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs
                                             WHERE file_version_id=fv.file_version_id)
        WHERE f.project_id=? AND f.fact_type=? AND f.method_id=?
          AND f.subject_kind='explicit_source_label' AND f.subject_id=? AND f.unit=?
          AND f.status IN ('CANDIDATE','VALIDATED','HUMAN_CERTIFIED') AND er.status='SUCCESS'
        ORDER BY f.fact_id
        """,(project_id,ASSERTION_TYPE,ASSERTION_METHOD,label,unit)).fetchall()
    cache, result = {}, []
    for raw in rows:
        row=dict(raw)
        if not _verified(db,row,cache):
            continue
        inputs=[]
        for inp in db.execute("SELECT * FROM fact_inputs WHERE fact_id=? ORDER BY location_json",
                              (row["fact_id"],)):
            loc=_dict(inp["location_json"])
            if inp["file_version_id"]!=_dict(row["as_of_json"]).get("file_version_id"):
                inputs=[];break
            occurrences=loc.get("occurrences")
            if not isinstance(occurrences,list) or not occurrences:
                inputs=[];break
            valid=True
            for occurrence in occurrences:
                record=db.execute("SELECT text_content FROM pdf_pages WHERE page_id=? AND file_version_id=?",
                                  (occurrence.get("record_id"),inp["file_version_id"])).fetchone()
                a,b=occurrence.get("char_start"),occurrence.get("char_end")
                if (not record or type(a) is not int or type(b) is not int or not 0<=a<b<=len(record[0] or "")
                        or record[0][a:b]!=occurrence.get("snippet")):
                    valid=False;break
                m=_NUMERIC.fullmatch(_normal(occurrence["snippet"]))
                if (not m or m["label"]!=label or m["unit"]!=unit
                        or Decimal(m["number"])!=Decimal(row["value_json"])):
                    valid=False;break
            if not valid:
                inputs=[];break
            inputs.append({"file_version_id":inp["file_version_id"],"location":loc})
        if inputs:
            result.append({"fact_id":row["fact_id"],"project_id":project_id,
                "fact_type":ASSERTION_TYPE,"subject_kind":row["subject_kind"],"subject_id":label,
                "unit":unit,"value":row["value_json"],"status":row["status"],
                "confidence":row["confidence"],"method_id":row["method_id"],"inputs":inputs})
    return result


def _label_query_match(label,query):
    """Lexical, identifier-preserving relevance; never fuzzy entity linking."""
    pattern=r"[^\W_]+(?:[-_][^\W_]+)*"
    a=set(re.findall(pattern,label.casefold(),re.UNICODE))
    b=set(re.findall(pattern,query.casefold(),re.UNICODE))
    if a and a<=b:
        return "EXACT_LABEL_TOKENS"
    ids={x for x in a if re.search(r"[a-z]",x,re.I) and re.search(r"\d",x)}
    generic={"door","wall","window","beam","column","element","item","requirement","value","dimension"}
    properties=a-ids-generic
    if ids and ids<=b and properties and properties&b:
        return "PARTIAL_LABEL_REVIEW_ONLY"
    return None


def relevant_project_assertions(db,project_id,query):
    """Read relevant current assertion groups; hold if any source is unverified.

    Returns None for an unrelated request, not a generic 'no conflict' verdict.
    Exact source membership is recalculated, not inferred from the saved flag.
    """
    if getattr(db,"project_id",None)!=project_id:
        return None
    list_conflicts=bool(re.fullmatch(r"\s*(?:show|list|review)\s+(?:all\s+|current\s+|project\s+)*"
                                    r"(?:conflicts|contradictions|disagreements)\s*[?.!]?\s*",query,re.I))
    labels=db.execute("""
        SELECT DISTINCT subject_id,unit FROM facts WHERE project_id=? AND fact_type=? AND method_id=?
        ORDER BY subject_id,unit
        """,(project_id,ASSERTION_TYPE,ASSERTION_METHOD)).fetchall()
    groups=[]
    for label,unit in labels:
        match="CONFLICT_REGISTER" if list_conflicts else _label_query_match(label,query)
        if not match:continue
        members=current_numeric_assertion_group(db,project_id,label,unit)
        # Compare against all active current source-bound candidates, including
        # ones whose archive or literal verification failed. Do not hide these.
        expected=db.execute("""
            SELECT DISTINCT f.fact_id FROM facts f
            JOIN file_versions fv ON fv.file_version_id=json_extract(f.as_of_json,'$.file_version_id')
            JOIN file_registry fr ON fr.file_id=fv.file_id AND fr.project_id=f.project_id
            JOIN documents d ON d.project_id=f.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
            WHERE f.project_id=? AND f.fact_type=? AND f.method_id=? AND f.subject_id=? AND f.unit=?
              AND f.status IN ('CANDIDATE','VALIDATED','HUMAN_CERTIFIED')
            """,(project_id,ASSERTION_TYPE,ASSERTION_METHOD,label,unit)).fetchall()
        unavailable=set(r[0] for r in expected)-{m["fact_id"] for m in members}
        # Prior related sources revised since their source assertion pass.
        # A current candidate or a completed fact-pass receipt is sufficient
        # to show the new extraction was considered, even if the label vanished.
        queue_exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_queue'").fetchone()
        receipt_clause="""AND NOT EXISTS (SELECT 1 FROM job_queue j WHERE j.project_id=f.project_id AND j.type_name='BUILD_FACTS'
                              AND j.status='COMPLETED' AND json_extract(j.payload_json,'$.snapshot_id')=fv2.file_version_id
                              AND json_extract(j.result_json,'$.source_assertion_v1')=1)""" if queue_exists else ""
        incomplete=db.execute("""
            SELECT DISTINCT d.abs_path,d.file_hash,fv2.file_version_id
            FROM facts f JOIN file_versions old ON old.file_version_id=json_extract(f.as_of_json,'$.file_version_id')
            JOIN file_registry fr ON fr.file_id=old.file_id AND fr.project_id=f.project_id
            JOIN documents d ON d.project_id=f.project_id AND d.abs_path=old.source_path AND d.file_hash<>old.sha256
            LEFT JOIN file_versions fv2 ON fv2.source_path=d.abs_path AND fv2.sha256=d.file_hash
            WHERE f.project_id=? AND f.fact_type=? AND f.method_id=? AND f.subject_id=? AND f.unit=?
              AND NOT EXISTS (SELECT 1 FROM facts updated WHERE updated.project_id=f.project_id
                              AND updated.fact_type=f.fact_type AND updated.method_id=f.method_id
                              AND json_extract(updated.as_of_json,'$.file_version_id')=fv2.file_version_id)
            """+receipt_clause,(project_id,ASSERTION_TYPE,ASSERTION_METHOD,label,unit)).fetchall()
        values={m["value"] for m in members}
        if list_conflicts and len(values)<2 and not unavailable and not incomplete:
            continue
        groups.append({"label":label,"unit":unit,"match":match,"members":members,
                       "unverified_fact_count":len(unavailable),
                       "pending_related_sources":[r[0] for r in incomplete]})
    if not groups and not list_conflicts:
        return None
    return groups


def answer_project_assertions(db,project_id,query):
    """Direct source evidence response, without model choosing a disputed value."""
    from pathlib import Path
    import sqlite3
    try:
        groups=relevant_project_assertions(db,project_id,query)
    except (ValueError,TypeError,KeyError,ArithmeticError,sqlite3.Error):
        return {"answer":"Current assertion evidence could not be verified. Review project source records before using a value.",
                "mode":"refused","citations":[],"support_facts":[],"supporting_only":True,
                "compliance_status":"PROJECT_ASSERTION_VERIFICATION_HOLD"}
    bid_lines=[];bid_citations=[]
    if re.fullmatch(r"\s*(?:show|list|review)\s+(?:all\s+|current\s+|project\s+)*(?:conflicts|contradictions|disagreements)\s*[?.!]?\s*",query,re.I):
        from src.application.services.bid_fact_review import bid_conflict_register
        bid_lines,bid_citations=bid_conflict_register(db,project_id)
    if groups is None:
        return None
    if not groups and bid_lines:
        return {"answer":"\n".join(bid_lines),"mode":"refused","citations":bid_citations,"support_facts":[],
                "supporting_only":True,"compliance_status":"PROJECT_ASSERTION_CONFLICT"}
    if not groups:
        return {"answer":"No current disagreements were found by the exact numeric assertion comparison. Other document or semantic conflicts may still exist.",
                "mode":"answered","citations":[],"support_facts":[],"supporting_only":True,
                "compliance_status":"BOUNDED_ASSERTION_REGISTER"}
    uncertain=any(g["unverified_fact_count"] or g["pending_related_sources"] or not g["members"] or g["match"]=="PARTIAL_LABEL_REVIEW_ONLY" for g in groups)
    differing=any(len({m["value"] for m in g["members"]})>1 for g in groups)
    by_label={}
    for group in groups:by_label.setdefault(group["label"],set()).add(group["unit"])
    mixed=any(len(units)>1 for units in by_label.values())
    lines=list(bid_lines);citations=list(bid_citations)
    if differing:
        lines.append("Conflicting current project source statements. Do not select a value until the engineer reviews the sources.")
    elif uncertain:
        lines.append("Relevant source evidence is incomplete. Do not rely on a single value.")
    elif mixed:
        lines.append("Different explicit units are present; equivalence has not been established.")
    else:
        lines.append("Current recorded source statements. These are source observations, not a determination of the governing requirement.")
    # Bound UI response size while keeping all members accessible in the
    # persisted fact/evidence review. Never claim omitted conflicts are absent.
    for g in groups[:12]:
        lines.append("\n"+g["label"]+" ("+g["unit"]+")")
        for m in g["members"][:12]:
            for inp in m["inputs"]:
                for o in inp["location"]["occurrences"][:4]:
                    name=Path(o["source_file"].replace("\\","/")).name
                    lines.append(f"- {o['snippet'].strip()} [{name} | {o['location_label']}]")
                    citations.append({"source_path":o["source_file"],"location":o["location_label"],
                        "file_version_id":inp["file_version_id"],"fact_id":m["fact_id"],
                        "record_id":o["record_id"],"char_start":o["char_start"],"char_end":o["char_end"],
                        "authority":"support_only"})
                if len(inp["location"]["occurrences"])>4:
                    lines.append("Additional agreeing occurrences retained in fact lineage.")
        if len(g["members"])>12:lines.append("Additional current source observations are in Project Facts.")
        if g["unverified_fact_count"]:
            lines.append(f"{g['unverified_fact_count']} current source assertion(s) failed verification; review required.")
        for pending in g["pending_related_sources"]:
            lines.append("Related newer source awaiting fact verification: "+Path(pending.replace("\\","/")).name)
        if g["match"]=="PARTIAL_LABEL_REVIEW_ONLY":
            lines.append("Possible label match only; confirm the exact element and property.")
    if len(groups)>12:lines.append("Additional matching groups are in Project Facts.")
    lines.append("\nReview the recorded source locations and contradictions in Project Facts before use.")
    return {"answer":"\n".join(lines),"mode":"refused" if uncertain or differing or mixed or bid_lines else "answered",
            "citations":citations,"support_facts":[],"supporting_only":True,
            "compliance_status":"PROJECT_ASSERTION_CONFLICT" if differing or bid_lines else "PROJECT_ASSERTION_REVIEW_ONLY"}
