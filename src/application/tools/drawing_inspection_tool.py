"""Drawing inspection support contract. Explicit engineer-selected native
source review is executable; broader inspection categories remain metadata.
The unrestricted model/tool harness stays disabled; no truth is certified."""

from __future__ import annotations

from typing import Any

from src.application.tools.tool_registry import (
    ToolAuthorityLevel,
    ToolDefinition,
    ToolScope,
    ToolSideEffect,
)


TOOL_ID = "drawing_inspection.skill"
TOOL_VERSION = "1.7"

INSPECTION_TYPES = (
    "scale_check",
    "text_legibility",
    "completeness_review",
    "revision_control",
    "selected_native_region",
    "selected_visual_region",
    "selected_note_pair",
    "sheet_caption_register",
    "sheet_visual_navigation",
    "selected_view_register",
    "selected_schedule_reconciliation",
)


class DrawingInspectionToolError(ValueError):
    """Raised when drawing inspection input is invalid."""


def drawing_inspection_tool_definition() -> ToolDefinition:
    """Return the source-defined drawing inspection tool definition."""

    definition = ToolDefinition(
        tool_id=TOOL_ID,
        display_name="Drawing Inspection Skill",
        description=(
            "Review a native drawing region or sheet caption candidates; other categories "
            "remain readiness metadata. Results cannot govern truth."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "inspection_type": {
                    "type": "string",
                    "enum": list(INSPECTION_TYPES),
                    "description": "Drawing inspection support category to request.",
                },
                "selection": {
                    "type":"object",
                    "properties":{
                        "file_version_id":{"type":"string"},
                        "page":{"type":"integer"},
                        "view_bbox":{"type":"array","items":{"type":"number"},"minItems":4,"maxItems":4},
                        "region_user_points":{"type":"array","items":{"type":"number"},"minItems":4,"maxItems":4},
                        "language":{"type":"string"},"rotation":{"type":"integer"},"psm":{"type":"integer"},
                    },
                    "required":["file_version_id","page","region_user_points"],
                    "additionalProperties":False,
                },
                "view_selection":{"type":"object","properties":{"file_version_id":{"type":"string"},"page":{"type":"integer"},"view_bbox":{"type":"array","items":{"type":"number"},"minItems":4,"maxItems":4}},"required":["file_version_id","page","view_bbox"],"additionalProperties":False},
                "file_version_id":{"type":"string"},
                "page":{"type":"integer"},
                "language":{"type":"string"},
                "cad_version": {"type":"string"},
                "cad_handle": {"type":"string"},
                "document_id": {
                    "type": "string",
                    "description": "Optional project document identifier.",
                },
            },
            "required": ["inspection_type"],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {
                "inspection_type": {"type": "string"},
                "status": {"type": "string"},
                "findings": {"type": "array"},
                "recommendations": {"type": "array"},
                "provenance": {"type": "array"},
                "limitations": {"type": "array"},
                "supporting_only": {"type": "boolean"},
                "can_govern_truth": {"type": "boolean"},
                "tool_id": {"type": "string"},
                "tool_version": {"type": "string"},
            },
            "required": [
                "inspection_type",
                "status",
                "findings",
                "recommendations",
                "provenance",
                "limitations",
                "supporting_only",
                "can_govern_truth",
                "tool_id",
                "tool_version",
            ],
            "additionalProperties": False,
        },
        authority_level=ToolAuthorityLevel.SUPPORT_RETRIEVAL,
        scope=ToolScope.PROJECT,
        side_effects=(ToolSideEffect.READ_PROJECT_DB,),
        requires_consent=False,
        can_govern_truth=False,
        audit_log_required=True,
        enabled_by_default=False,
        requires_project=True,
        requires_snapshot=False,
        result_provenance_required=True,
        version=TOOL_VERSION,
    )
    definition.validate()
    return definition


def build_drawing_inspection_not_executed_result(
    inspection_type: str,
    document_id: str | None = None,
) -> dict[str, Any]:
    """Return an honest non-executed envelope for future tool wiring tests."""

    if inspection_type not in INSPECTION_TYPES:
        raise DrawingInspectionToolError(f"Unsupported inspection type: {inspection_type}")

    provenance = []
    if document_id:
        provenance.append({"kind": "requested_document", "document_id": document_id})

    return {
        "inspection_type": inspection_type,
        "status": "not_executed",
        "findings": [],
        "recommendations": [],
        "provenance": provenance,
        "limitations": [
            "Drawing inspection execution is not implemented in this metadata packet.",
            "This result is supporting-only and cannot certify drawing truth.",
        ],
        "supporting_only": True,
        "can_govern_truth": False,
        "tool_id": TOOL_ID,
        "tool_version": TOOL_VERSION,
    }


def inspect_selected_native_region(db,selection):
    """Execute only the explicit engineer-region lane through the existing skill.
    Not a model-callable arbitrary file reader. Save/approval remain separate.
    """
    if not isinstance(selection,dict) or set(selection)!={"file_version_id","page","region_user_points"}:
        raise DrawingInspectionToolError("Exact engineer-selected source version, page and region required.")
    from src.application.services.pdf_drawing_source_review import review_region
    r=review_region(db,selection["file_version_id"],selection["page"],selection["region_user_points"])
    return {"inspection_type":"selected_native_region","status":"review_only","findings":[r],
            "recommendations":["Review the original region; do not scale or classify the strokes."],
            "provenance":[{"file_version_id":r["file_version_id"],"source_sha256":r["source_sha256"],"page":r["page"],"region_user_points":r["region_user_points"]}],
            "limitations":["Selected source observations only: not visibility certification, element recognition or physical measurement."],
            "supporting_only":True,"can_govern_truth":False,"tool_id":TOOL_ID,"tool_version":TOOL_VERSION}


def inspect_selected_visual_region(db,selection):
    """Explicitly selected original visual text, not arbitrary model OCR."""
    if not isinstance(selection,dict) or set(selection)!={"file_version_id","page","region_user_points","language","rotation","psm"}:
        raise DrawingInspectionToolError("Exact engineer-selected source region and OCR settings required.")
    from src.application.services.pdf_visual_region_review import review_region
    image,r=review_region(db,selection["file_version_id"],selection["page"],selection["region_user_points"],language=selection["language"],rotation=selection["rotation"],psm=selection["psm"])
    return image,{"inspection_type":"selected_visual_region","status":"review_only","findings":[r],"recommendations":["Check the original crop, then enter the exact visible text."],"provenance":[{"file_version_id":r["file_version_id"],"source_sha256":r["source_sha256"],"page":r["page"]}],"limitations":["Unverified OCR; no scale, element recognition, or governing quantity."],"supporting_only":True,"can_govern_truth":False,"tool_id":TOOL_ID,"tool_version":TOOL_VERSION}

def inspect_selected_note_pair(db,selection,cad_version,cad_handle):
    """Explicitly selected source pair, no semantic or quantity promotion."""
    from src.application.services.drawing_note_review import compare_selected
    r=compare_selected(db,selection,cad_version,cad_handle)
    return {"inspection_type":"selected_note_pair","status":"review_only","findings":[r],
        "recommendations":["Reconcile selected source wording; verify applicability and the drawing view before use."],
        "provenance":[{"file_version_id":r["pdf"]["file_version_id"],"page":r["pdf"]["page"],"region_user_points":r["pdf"]["region_user_points"]},
                      {"file_version_id":r["cad"]["file_version_id"],"identity_kind":r["cad"]["identity_kind"],"handle":r["cad"]["handle"]}],
        "limitations":[r["limitations"]],"supporting_only":True,"can_govern_truth":False,"tool_id":TOOL_ID,"tool_version":TOOL_VERSION}


def inspect_sheet_captions(db,file_version_id,page):
    """Review selected physical source sheet; no automatic scale or view authority."""
    from src.application.services.drawing_sheet_review import review_sheet
    r=review_sheet(db,file_version_id,page)
    return {"inspection_type":"sheet_caption_register","status":"review_only","findings":[r],
            "recommendations":["Review the original sheet and use Read visible text for missing captions."],
            "provenance":[{"file_version_id":file_version_id,"page":page,"source_sha256":r["source_sha256"]}],
            "limitations":[r["limitations"]],"supporting_only":True,"can_govern_truth":False,
            "tool_id":TOOL_ID,"tool_version":TOOL_VERSION}


def inspect_sheet_navigation(db,file_version_id,page,language):
    from src.application.services.drawing_sheet_review import review_sheet_navigation
    r=review_sheet_navigation(db,file_version_id,page,language)
    return {"inspection_type":"sheet_visual_navigation","status":"review_only","findings":[r],
            "recommendations":["Open the indicated original crop and review or correct its wording before saving."],
            "provenance":[{"file_version_id":file_version_id,"page":page,"source_sha256":r["source_sha256"]}],
            "limitations":[r["limitations"]],"supporting_only":True,"can_govern_truth":False,
            "tool_id":TOOL_ID,"tool_version":TOOL_VERSION}


def inspect_selected_view(db,selection):
    from src.application.services.drawing_view_review import review_view
    r=review_view(db,selection)
    return {"inspection_type":"selected_view_register","status":"review_only","findings":[r],
            "recommendations":["Inspect the selected complete view and candidate written chains before using results."],
            "provenance":[{"file_version_id":selection["file_version_id"],"page":selection["page"],"source_sha256":r["source_sha256"]}],
            "limitations":r["holds"],"supporting_only":True,"can_govern_truth":False,
            "tool_id":TOOL_ID,"tool_version":TOOL_VERSION}


def inspect_selected_schedule(db,selection):
    """Explicit engineer-selected native schedule and plan, using incumbent skill."""
    from src.application.services.drawing_schedule_review import reconcile
    r=reconcile(db,selection)
    return {"inspection_type":"selected_schedule_reconciliation","status":"review_only","findings":[r],
            "recommendations":["Review the native cells, matched labels and held occurrences on the original."],
            "provenance":[{"file_version_id":selection["file_version_id"],"source_sha256":r["source_sha256"],"page":selection["page"]}],
            "limitations":r["holds"],"supporting_only":True,"can_govern_truth":False,"tool_id":TOOL_ID,"tool_version":TOOL_VERSION}


def inspect_selected_ruled_table(db,selection):
    """Read the original selected ruled table, using the existing inspection skill."""
    from src.application.services.ruled_table_source_review import review_current_pdf_table
    r=review_current_pdf_table(db,selection)
    return {"inspection_type":"selected_ruled_table_source","status":"review_only","findings":[r],
            "recommendations":["Review the original source table, unconfirmed grid rules and any held cell readings."],
            "provenance":[{"file_version_id":selection["file_version_id"],"source_sha256":r["source_sha256"],
                           "page":selection["page"],"region_user_points":selection["region_user_points"]}],
            "limitations":["Source cell reading only; native and OCR lanes remain separate. No contractual quantity, fact authority or engineering approval inferred."],
            "supporting_only":True,"can_govern_truth":False,"tool_id":TOOL_ID,"tool_version":TOOL_VERSION}
