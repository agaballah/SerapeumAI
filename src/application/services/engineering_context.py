"""Local project engineering context and versioned internal conduct rules.

This is application governance, not a substitute for a professional body's
Code of Practice. External codes/standards remain the selected references.
No role selection grants professional approval/signature authority.
"""
import json
import uuid

# Preserve the original roster for immutable v1 procedure digests.
LEGACY_ROLES=("Owner","Technical Consultant","PMC","Contractor")
LEGACY_DISCIPLINES=("Arch","Str","Mech","Elec","Project Manager")
LEGACY_STAGES=("TENDER","DESIGN","CONSTRUCTION")
ROLES=(*LEGACY_ROLES,"Facility Operator")
DISCIPLINES=(*LEGACY_DISCIPLINES,"Civil / Infrastructure","Quantity Surveying","QA/QC",
             "HSE","Planning / Controls","Facilities / O&M","Process / Petroleum","Other AECO")
STAGES=(*LEGACY_STAGES,"OPERATIONS_MAINTENANCE")
POLICY_VERSION="internal-engineering-conduct-v1"
POLICY_RULES=(
    "Use project-controlled current evidence and selected references; never invent citations.",
    "Classify facts, assumptions and provisional results separately.",
    "Use approved deterministic tools for calculations; retain units and input lineage.",
    "Hold missing, conflicting or inapplicable evidence rather than guess.",
    "Human engineer retains decisions; local review is not professional certification.",
)

def _require_project(db,project_id):
    if not project_id or (db.project_id and db.project_id!=project_id) or not db.get_project(project_id):
        raise ValueError("Engineering context project mismatch")

def _from_row(row):
    if row is None:
        return None
    return dict(zip(("context_id","project_id","revision","role","discipline","stage","substage","policy_version","policy_rules","reason","created_at"),
                    (*row[:8],json.loads(row[8]),*row[9:])))

SELECT_CONTEXT="""SELECT context_id,project_id,revision,role,discipline,stage,substage,policy_version,policy_rules_json,reason,created_at
FROM engineering_project_contexts WHERE project_id=? ORDER BY revision DESC LIMIT 1"""

def get_engineering_context(db,project_id):
    _require_project(db,project_id)
    return _from_row(db.execute(SELECT_CONTEXT,(project_id,)).fetchone())

def validate_current_context(context):
    return bool(context and context.get("policy_version")==POLICY_VERSION
                and tuple(context.get("policy_rules") or ())==POLICY_RULES
                and context.get("role") in ROLES and context.get("discipline") in DISCIPLINES
                and context.get("stage") in STAGES and str(context.get("substage") or "").strip())


def quantity_use_basis(context):
    """Classify how a review-only calculation may be used, never sign it off."""
    if not validate_current_context(context):
        raise ValueError("Missing current engineering role, discipline, stage or substage")
    stage, role = context["stage"], context["role"]
    if stage == "TENDER":
        return ("CONTRACTOR_TENDER_ESTIMATE_REVIEW" if role=="Contractor" else "TENDER_QUANTITY_REVIEW",
                "Provisional tender quantity only; identify assumptions and missing tender evidence.")
    if stage == "DESIGN":
        return ("CONSULTANT_DESIGN_QUANTITY_REVIEW" if role=="Technical Consultant" else "DESIGN_QUANTITY_REVIEW",
                "Design-stage quantity check only; identify design assumptions and changes.")
    if stage == "OPERATIONS_MAINTENANCE":
        return ("OPERATIONS_MAINTENANCE_QUANTITY_REVIEW",
                "Operations and maintenance quantity review only; verify current asset conditions, maintenance scope and adopted method. Not an instruction to operate or maintain equipment.")
    return ("CONSTRUCTION_QUANTITY_REVIEW",
            "Construction-stage review only; verify the current issued evidence and adopted method. Not for execution.")

def set_engineering_context(db,project_id,*,role,discipline,stage,substage,reason):
    _require_project(db,project_id)
    if role not in ROLES or discipline not in DISCIPLINES or stage not in STAGES:
        raise ValueError("Explicit supported role, discipline and project stage are required")
    substage=str(substage or "").strip()
    reason=str(reason or "").strip()
    if not substage or len(substage)>120 or not reason or len(reason)>1000:
        raise ValueError("Enter the project substage and selection reason")
    with db.transaction() as conn:
        previous=_from_row(conn.execute(SELECT_CONTEXT,(project_id,)).fetchone())
        if validate_current_context(previous) and all(previous[k]==v for k,v in
              (("role",role),("discipline",discipline),("stage",stage),("substage",substage))):
            return previous
        context_id=uuid.uuid4().hex
        revision=(previous["revision"]+1) if previous else 1
        conn.execute("""INSERT INTO engineering_project_contexts
            (context_id,project_id,revision,role,discipline,stage,substage,policy_version,policy_rules_json,reason,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(context_id,project_id,revision,role,discipline,stage,substage,
            POLICY_VERSION,json.dumps(POLICY_RULES,ensure_ascii=False),reason,db._ts()))
        return _from_row(conn.execute(SELECT_CONTEXT,(project_id,)).fetchone())

def require_same_context(conn,project_id,snapshot):
    current=_from_row(conn.execute(SELECT_CONTEXT,(project_id,)).fetchone())
    if not validate_current_context(current) or not snapshot or current!=snapshot:
        raise ValueError("Engineering context changed or is missing; regenerate under the current context before approval")
    return current
