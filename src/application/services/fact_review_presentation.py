from __future__ import annotations

import json
import ntpath
import os
from typing import Any, Dict, Iterable, List, Optional


from src.domain.facts.models import EvidenceAnchor, FactInput


FAMILY_LABELS = {
    "document": "Document",
    "schedule": "Schedule",
    "cost": "Cost",
    "bim": "BIM",
    "compliance": "Compliance",
    "procurement": "Procurement",
    "field": "Field",
    "risk": "Risk",
    "register": "Register",
}

STATUS_META = {
    "CANDIDATE": {
        "label": "Candidate",
        "explanation": "Candidate — machine-produced support awaiting human review before it can govern answers.",
        "actions": "Certify promotes this candidate fact to Human Certified after manual review. Reject marks it as rejected and excluded from trusted use.",
    },
    "VALIDATED": {
        "label": "Validated",
        "explanation": "Validated — system-validated trusted fact. Review it carefully before deciding whether it also needs human certification.",
        "actions": "This fact is already trusted. Certify can elevate it to Human Certified if you want explicit human approval. Reject removes it from trusted use.",
    },
    "HUMAN_CERTIFIED": {
        "label": "Human Certified",
        "explanation": "Human Certified — approved by a reviewer and treated as the strongest trusted fact state.",
        "actions": "This fact is already human certified. Reject only if you want to explicitly withdraw it from trusted use.",
    },
    "REJECTED": {
        "label": "Rejected",
        "explanation": "Rejected — excluded from trusted use and should not govern answers.",
        "actions": "A rejected fact should remain rejected unless it is rebuilt or corrected outside this review packet.",
    },
}

INPUT_KIND_LABELS = {
    "deterministic": "Deterministic extraction",
    "structured": "Structured source",
    "ocr": "OCR / parser extraction",
    "parser": "OCR / parser extraction",
    "table": "Structured source",
    "graph": "Linked support",
    "analysis": "AI-supported origin",
    "ai": "AI-supported origin",
}


def _safe_json(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if value in (None, ""):
        return None
    if isinstance(value, (int, float, bool)):
        return value
    try:
        return json.loads(str(value))
    except Exception:
        return value


def _humanize_code(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = text.replace("_", " ").replace("-", " ")
    if text.lower() == text:
        text = " ".join(token.capitalize() for token in text.split())
    return text


def _shorten(value: Any, limit: int = 140) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "..."


def _family_and_type(fact_type: str) -> tuple[str, str, str]:
    raw = str(fact_type or "")
    if "." in raw:
        family, subtype = raw.split(".", 1)
    else:
        family, subtype = raw, raw
    family_label = FAMILY_LABELS.get(family, _humanize_code(family) or "General")
    type_label = _humanize_code(subtype) or _humanize_code(raw) or "Fact"
    return family, family_label, type_label


def _value_to_summary(value: Any, max_items: int = 4) -> str:
    parsed = _safe_json(value)
    if parsed is None:
        return "No recorded value."
    if isinstance(parsed, dict):
        parts: List[str] = []
        for key, val in parsed.items():
            if val in (None, "", [], {}):
                continue
            parts.append(f"{_humanize_code(key)}: {_value_to_summary(val, max_items=2)}")
            if len(parts) >= max_items:
                break
        return "; ".join(parts) if parts else "Structured fact value recorded."
    if isinstance(parsed, list):
        items = [str(_value_to_summary(item, max_items=2)) for item in parsed[:max_items] if item not in (None, "")]
        if not items:
            return "Listed value recorded."
        suffix = " ..." if len(parsed) > max_items else ""
        return "; ".join(items) + suffix
    text = str(parsed).strip()
    if not text:
        return "No recorded value."
    return text


def _source_label(source_path: str | None, location_json: Any) -> str:
    source_name = ntpath.basename(str(source_path or "").replace("/", "\\")).strip() or os.path.basename(str(source_path or "")).strip() or "Unknown source"
    anchor = _anchor_from_location(location_json)
    if anchor.page_or_slide is not None:
        base = f"{source_name} p.{anchor.page_or_slide}"
        if anchor.bbox:
            b = anchor.bbox
            if isinstance(b, (list, tuple)) and len(b) >= 4:
                return f"{base} [{b[0]:.0f},{b[1]:.0f}-{b[2]:.0f},{b[3]:.0f}]"
        return base
    if anchor.row_or_paragraph is not None:
        return f"{source_name} row {anchor.row_or_paragraph}"
    if anchor.activity_id:
        return f"{source_name} activity {anchor.activity_id}"
    if anchor.entity_handle:
        return f"{source_name} handle={anchor.entity_handle}"
    if anchor.element_id:
        return f"{source_name} element={anchor.element_id}"
    return source_name


def _origin_label(input_kind: Any, method_id: Any) -> str:
    key = str(input_kind or "").strip().lower()
    if key in INPUT_KIND_LABELS:
        return INPUT_KIND_LABELS[key]
    method_text = str(method_id or "").strip().lower()
    if "ocr" in method_text or "parser" in method_text:
        return "OCR / parser extraction"
    if "graph" in method_text or "link" in method_text:
        return "Linked / structured support"
    if "analysis" in method_text or "ai" in method_text or "llm" in method_text:
        return "AI-supported origin"
    if method_text:
        return _humanize_code(method_text)
    return "Origin not recorded"


def build_fact_review_view(row: Dict[str, Any]) -> Dict[str, str]:
    family, family_label, type_label = _family_and_type(str(row.get("fact_type") or ""))
    subject = _humanize_code(row.get("subject_id")) or "Project item"
    status = str(row.get("status") or "").strip().upper() or "CANDIDATE"
    status_meta = STATUS_META.get(status, STATUS_META["CANDIDATE"])

    value_candidate = row.get("value_text")
    if value_candidate in (None, ""):
        num = row.get("value_num")
        unit = str(row.get("unit") or "").strip()
        if num not in (None, ""):
            value_candidate = f"{num} {unit}".strip()
        else:
            value_candidate = row.get("value_json")

    value_summary = _value_to_summary(value_candidate)
    if row.get("fact_type") == "project.assertion.numeric" and row.get("unit"):
        value_summary = f"{value_summary} {row['unit']}"
    source_label = _source_label(row.get("source_path"), row.get("location_json"))
    origin_label = _origin_label(row.get("input_kind"), row.get("method_id"))

    value_for_title = _shorten(value_summary, limit=90)
    title = (
        f"{type_label} — {subject}: {value_for_title}"
        if subject and subject != type_label
        else f"{type_label}: {value_for_title}"
    )
    meaning = (
        f"This {family_label.lower()} fact records {type_label.lower()} for {subject}: {value_summary}"
    )
    review_question = (
        f"Can you verify from the cited source that {subject} has {type_label.lower()} recorded as: "
        f"{_shorten(value_summary, limit=180)}"
    )
    evidence_excerpt = f"Recorded value: {value_summary}"
    source_document = (
        ntpath.basename(str(row.get("source_path") or "").replace("/", "\\").strip())
        or os.path.basename(str(row.get("source_path") or "").strip())
        or "Unknown source"
    )
    source_warning = (
        "Source document is recorded."
        if source_document != "Unknown source"
        else "Source document is missing; do not certify unless lineage/evidence confirms the source."
    )
    certification_checklist = (
        "Before certifying, confirm: "
        "1) the source document is correct; "
        "2) the page/row/location matches the evidence; "
        "3) the recorded value matches the source; "
        "4) the fact type and subject are meaningful; "
        "5) there is no conflicting newer fact."
    )

    if row.get("fact_type")=="project.observation.written_drawing_dimension":
        payload=_safe_json(row.get("value_json")) or {}
        title="Selected written drawing dimension"
        value_summary=f"{payload.get('literal','')} → {payload.get('normalized_mm','?')} mm"
        meaning="Exact authored size, selected source only; not a measured or approved quantity."
        review_question="Check the written dimension and its selected source scope."
        evidence_excerpt="Native source chars: "+str(payload.get("source_char_range",""))+" | "+str(payload.get("scope",""))
        certification_checklist="Original source and scope must be verified. Gross envelope calculation remains review-only."
        status_meta={**status_meta,"explanation":"Written dimension observation only.","actions":"Review original evidence; certification unavailable."}
    if row.get("fact_type")=="project.observation.drawing_note_reconciliation":
        payload=_safe_json(row.get("value_json")) or {}
        pdf=payload.get("pdf",{});cad=payload.get("cad",{})
        title="Selected PDF/CAD note comparison"
        value_summary="Matching wording" if payload.get("relation")=="MATCHING_LITERAL_REVIEW_ONLY" else "Different wording — scope unresolved"
        meaning=value_summary+". Literal source evidence only, not an approved engineering conclusion."
        review_question="Check both exact source locations and resolve applicability before use."
        evidence_excerpt="PDF: "+str(pdf.get("literal",""))+"\nCAD: "+str(cad.get("plain_text",""))+" | "+str(cad.get("identity_kind",""))+" "+str(cad.get("handle",""))
        certification_checklist="Review the original source and drawing view. No dimension, quantity or shared element is established."
        status_meta={**status_meta,"explanation":"Source note comparison only.","actions":"Inspect both sources; certification unavailable."}
    if row.get("fact_type") in ("project.observation.pdf_visual_region","project.observation.raster_visual_region"):
        payload=_safe_json(row.get("value_json")) or {}
        title="Selected drawing visual observation"
        value_summary=payload.get("engineer_selected_literal","")
        meaning="Engineer-selected visible transcription; exact original pixels retained for review. Not certified text or physical size."
        review_question="Check the selected original against the transcription."
        evidence_excerpt="Selected visible text: "+str(value_summary)+"\nUnverified OCR: "+str(payload.get("ocr_reading",""))
        certification_checklist="Check the exact original source; no automatic certification or quantity."
        status_meta={**status_meta,"explanation":"Visual observation only.","actions":"Review original source; certification unavailable."}
    if row.get("fact_type") in ("project.observation.written_quantity_occurrence","project.observation.native_statement"):
        payload=_safe_json(row.get("value_json")) or {}
        title="Exact source observation"
        value_summary=payload.get("literal",payload.get("quote",""))
        meaning="Authored source observation only; no verified engineering subject, measured quantity or governing conclusion."
        review_question="Review the exact original source and applicable context."
        evidence_excerpt=payload.get("context",payload.get("quote",""))
        certification_checklist="Original source remains review-only; no automatic certification."
        status_meta={**status_meta,"explanation":"Source observation only.","actions":"Open original; certification unavailable."}
    if row.get("fact_type")=="project.observation.ruled_table_source":
        payload=_safe_json(row.get("value_json")) or {}
        table=payload.get("table",{})
        grid=table.get("grid") or {}
        title=f"Selected ruled table — page {payload.get('selection',{}).get('page','?')}"
        rows=grid.get("rows",[])
        value_summary=f"{len(rows)} grid rows; {sum(len(r.get('cells',[])) for r in rows)} source cells"
        meaning=value_summary+". Literal table observation only; no headers, item meaning, payment or quantity certified."
        review_question="Compare each native reading and separate OCR candidate with the exact selected original and unresolved grid boundaries."
        evidence_excerpt=table.get("status","Held") + "\n" + payload.get("source_native_binding","")
        for name,lane in (("Native source",table.get("native")),("OCR candidates",table.get("ocr"))):
            if lane is None:continue
            evidence_excerpt+="\n"+name
            for r in lane.get("rows",[]):
                evidence_excerpt+="\nRow "+str(r.get("row",0)+1)+": "+(" | ".join(
                    repr(c.get("native_literal"))+" "+str(c.get("native_reading_status")) if name=="Native source"
                    else repr(c.get("reading_candidates"))+" "+str(c.get("reading_status"))
                    for c in r.get("cells",[])) or str(r.get("status","Held")))
        independent=table.get("independent_cell_review")
        if independent:
            evidence_excerpt+="\nIndependent OCR consultant (not verified): "+str(independent.get("status","Held"))
            if independent.get("reason"):evidence_excerpt+="\n"+str(independent["reason"])
            for cell in independent.get("rows",[]):
                evidence_excerpt+=f"\nRow {cell['row']+1} C{cell['column']+1}: whole {cell['whole_cell']['literal']!r}; joined {cell['joined_literal']!r}"
        certification_checklist="Review the original selected region; source cell observation cannot be certified as engineering truth."
        status_meta={**status_meta,"explanation":"Source observation only.","actions":"Open exact original; certification unavailable."}
    if row.get("fact_type")=="project.observation.drawing_schedule_reconciliation":
        payload=_safe_json(row.get("value_json")) or {}
        title="Drawing schedule and plan tag reconciliation"
        value_summary=f"{len(payload.get('rows',[]))} selected schedule rows"
        meaning="Selected native cells and label enclosures. No physical count or element identity certified."
        review_question="Check the schedule and selected view on the original, including other enclosed labels."
        evidence_excerpt="\n".join(str(q.get("id",""))+" | "+str(q.get("status","")) for q in payload.get("rows",[]))
        certification_checklist="Review each source row and tag; no automatic certification."
        status_meta={**status_meta,"explanation":"Schedule reconciliation review only.","actions":"Open original; certification unavailable."}
    if row.get("fact_type")=="project.observation.drawing_view_register":
        payload=_safe_json(row.get("value_json")) or {}
        title="Selected drawing view register"
        value_summary=f"{len(payload.get('dimensions',[]))} numeric candidates; {len(payload.get('chains',[]))} candidate chains"
        meaning=value_summary+". View selection and source relationships only, not a physical measurement."
        review_question="Review original selected view, written labels and held relationships."
        evidence_excerpt="; ".join(str(q.get("literal",""))+" | "+str(q.get("status","")) for q in payload.get("dimensions",[])[:20])
        certification_checklist="No scale, quantity or engineering applicability certified."
        status_meta={**status_meta,"explanation":"View register review only.","actions":"Open the original; certification unavailable."}
    if row.get("fact_type")=="project.observation.drawing_sheet_register":
        payload=_safe_json(row.get("value_json")) or {}
        title=f"Drawing captions — page {payload.get('page','?')}"
        labels=payload.get("candidate_labels",[])
        value_summary=f"{len(labels)} native caption candidates"
        meaning=value_summary+". Review only; view boundaries and scale applicability not established."
        review_question="Compare each caption with the original sheet, including missing or outlined text."
        evidence_excerpt="\n".join(str(q.get("literal",""))+" | "+str(q.get("kind","")) for q in labels)
        certification_checklist="Open the original page; never infer physical size from a scale caption alone."
        status_meta={**status_meta,"explanation":"Sheet caption candidates only.","actions":"Review source; certification unavailable."}
    if row.get("fact_type")=="project.observation.pdf_drawing_region":
        payload=_safe_json(row.get("value_json")) or {}
        labels=[q["literal"] for q in payload.get("labels",[]) if "literal" in q]
        count=len(payload.get("parallel_stroke_candidates",[]))
        title=f"Drawing region — page {payload.get('page','?')}"
        value_summary=f"{len(labels)} text region(s), {count} possible parallel stroke pair(s)"
        meaning=value_summary+". Source page points only. No element classification or physical size."
        review_question="Review the highlighted original drawing region; are these observations useful?"
        evidence_excerpt="Native text: "+("; ".join(labels) or "None selected")
        certification_checklist="Open the exact original. Verify source locations; never infer physical size from these observations."
        status_meta={**status_meta,"explanation":"Unscaled drawing observation, review only.","actions":"Open the archived source; certification is not available."}
    if row.get("fact_type")=="project.observation.mpp_native_schedule":
        status_meta={**status_meta,"explanation":"Recorded native schedule evidence observation, not a certified engineering programme.",
                     "actions":"Inspect exact native reader receipt and original version. Do not certify calculated float or calendar semantics."}
        certification_checklist="Confirm native saved record identity and distinguish it from converted values or independent calculation."
    if row.get("fact_type")=="project.observation.raster_dimension":
        status_meta={**status_meta,"explanation":"Written number transcribed from a selected original image crop; not a certified measurement.",
                     "actions":"Review the original crop. Physical unit and selected scope require engineer confirmation; certification held."}
        certification_checklist="Inspect the exact original pixels, confirm the written number, units and its relationship to the drawing."
    if row.get("fact_type")=="project.observation.ifc_distribution_system_source":
        title="Authored distribution system property source: "+str(row.get("subject_id",""))
        review_question="Review the exact original IFC occurrence and property relationships; no formal system membership inferred."
        status_meta={**status_meta,"explanation":"Literal source labels only, not approved network or operating topology.","actions":"Inspect original STEP evidence; certification held."}
    if row.get("fact_type")=="project.observation.cobie_component_type_reference":
        title="Authored component type reference: "+str(row.get("subject_id",""))
        review_question="Verify the exact component GUID and direct type reference in the cited source; compare the other authored reference."
        status_meta={**status_meta,"explanation":"Source-specific type relationship observation, not an approved asset fact.","actions":"Review both originals; certification and governing-source selection unavailable."}
        certification_checklist="Same exact occurrence GUID, exact workbook Type row or native direct STEP relation. No inferred room or asset acceptance."
    if row.get("fact_type") in ("project.assertion.bid_current","project.assertion.bid_prior"):
        status_meta={**status_meta,"explanation":"Source-bound bid observation — not a governing payment entitlement.",
                     "actions":"Review the exact archived source and request issuer clarification where required. Certification is held."}
        certification_checklist="Confirm the issue, bid item, stated quantity and unit, drawing payment notes, and any issuer clarification. No automatic certification."
    return {
        "fact_id": str(row.get("fact_id") or ""),
        "fact_type": str(row.get("fact_type") or ""),
        "family_key": family,
        "family_label": family_label,
        "type_label": type_label,
        "title": title,
        "meaning": meaning,
        "value_summary": value_summary,
        "review_question": review_question,
        "evidence_excerpt": evidence_excerpt,
        "source_warning": source_warning,
        "certification_checklist": certification_checklist,
        "status_code": status,
        "status_label": status_meta["label"],
        "status_explanation": status_meta["explanation"],
        "action_explanation": status_meta["actions"],
        "source_label": source_label,
        "source_document": source_document,
        "origin_label": origin_label,
        "subject_label": subject,
        "location_label": format_evidence_citation(row.get("location_json")),
        "type_code": str(row.get("fact_type") or ""),
    }


def _anchor_from_location(location_json: Any) -> EvidenceAnchor:
    location = _safe_json(location_json)
    if not isinstance(location, dict):
        return EvidenceAnchor()
    return EvidenceAnchor.from_fact_input(
        FactInput(file_version_id="", location=location)
    )


def format_evidence_citation(location_json: Any) -> str:
    """
    Canonical evidence citation formatter.

    Converts a persisted location_json dict into a human-readable citation
    string using EvidenceAnchor as the intermediate representation.
    """
    anchor = _anchor_from_location(location_json)
    parts: List[str] = []
    if anchor.page_or_slide is not None:
        parts.append(f"page: {anchor.page_or_slide}")
    if anchor.row_or_paragraph is not None:
        parts.append(f"row: {anchor.row_or_paragraph}")
    if anchor.activity_id:
        parts.append(f"activity: {anchor.activity_id}")
    if anchor.sheet_or_section:
        parts.append(f"sheet: {anchor.sheet_or_section}")
    if anchor.bbox:
        if isinstance(anchor.bbox, (list, tuple)) and len(anchor.bbox) == 4:
            parts.append(f"bbox: ({anchor.bbox[0]},{anchor.bbox[1]}-{anchor.bbox[2]},{anchor.bbox[3]})")
        else:
            parts.append(f"bbox: {anchor.bbox}")
    if anchor.entity_handle:
        parts.append(f"handle: {anchor.entity_handle}")
    if anchor.element_id:
        parts.append(f"element: {anchor.element_id}")
    if anchor.cell_address:
        parts.append(f"cell: {anchor.cell_address}")
    return "; ".join(parts) if parts else "Location not recorded"


def _format_location(location_json: Any) -> str:
    return format_evidence_citation(location_json)


def filter_fact_rows(
    rows: Iterable[Dict[str, Any]],
    family_filter: str = "All families",
    type_filter: str = "All fact types",
    status_filter: str = "All states",
    source_filter: str = "All sources",
) -> List[Dict[str, Any]]:
    filtered: List[Dict[str, Any]] = []
    for row in rows:
        view = build_fact_review_view(row)
        if family_filter != "All families" and view["family_label"] != family_filter:
            continue
        if type_filter != "All fact types" and view["type_code"] != type_filter:
            continue
        if status_filter != "All states" and view["status_code"] != status_filter:
            continue
        if source_filter != "All sources" and view["source_document"] != source_filter:
            continue
        merged = dict(row)
        merged.update(view)
        filtered.append(merged)
    return filtered


def build_filter_options(rows: Iterable[Dict[str, Any]]) -> Dict[str, List[str]]:
    families = {"All families"}
    types = {"All fact types"}
    states = {"All states"}
    sources = {"All sources"}

    for row in rows:
        view = build_fact_review_view(row)
        families.add(view["family_label"])
        types.add(view["type_code"])
        states.add(view["status_code"])
        sources.add(view["source_document"])

    return {
        "families": sorted(families, key=str.lower),
        "types": sorted(types, key=str.lower),
        "states": sorted(states, key=str.lower),
        "sources": sorted(sources, key=str.lower),
    }
