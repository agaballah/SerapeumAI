"""Versioned internal procedure templates and explicit external authority binding.

These are application workflow contracts, not published Codes of Practice.
A human must select the external source and exact clause; source contents
remain outside model weights and cannot approve engineering work.
"""
import hashlib
import json
import uuid
from src.application.services.engineering_context import (
    get_engineering_context,validate_current_context,require_same_context,ROLES,DISCIPLINES,STAGES,POLICY_VERSION,LEGACY_ROLES,LEGACY_DISCIPLINES,LEGACY_STAGES)
from src.reference_service.reference_manager import ReferenceManager
from src.reference_service.reference_authority import identity_holds
from src.infra.persistence.original_archive import resolve_archive,sha256_file

CATALOG_VERSION="1.0"
BASE={"version":CATALOG_VERSION,"roles":list(LEGACY_ROLES),"disciplines":list(LEGACY_DISCIPLINES),"stages":list(LEGACY_STAGES),
      "authority":"INTERNAL_WORKFLOW_TEMPLATE_ONLY","decision_authority":"HUMAN_ENGINEER",
      "allowed_assumptions":["Clearly record missing information; no unverified input may become a certified fact."]}
PROCEDURES={
 "U01":{**BASE,"title":"Applicable requirement review","purpose":"Identify exact applicable requirement and source conflict",
        "inputs":["Current project context","Source document and version","Selected code/standard and exact clause"],
        "tools":["Current evidence search","Selected reference lookup","Exact source inspector"],
        "outputs":["Requirement excerpt, edition and locator","Applicability and uncertainty"],
        "checks":["Correct project and role","Exact selected version and source hash","Explicit conflicting or missing evidence"],
        "holds":["No governing source","Unresolved issue or obsolete edition"]},
 "U02":{**BASE,"title":"Document and specification revision comparison","purpose":"Compare issues without replacing originals",
        "inputs":["Two identified source versions","Current project context","Applicable comparison method"],
        "tools":["Exact source inspector","Version registry","Read-only comparison"],
        "outputs":["Source-linked change register","Affected items and unresolved differences"],
        "checks":["Same scope and identified revisions","Distinguish issued from approved","Preserve original bytes"],
        "holds":["Missing counterpart","Unresolved document hierarchy or conflict"]},
 "U03":{**BASE,"title":"Bounded quantity measurement","purpose":"Produce auditable quantities within supported geometry and formula scope",
        "inputs":["Current source measurements with units","Selected measurement method","Project stage and purpose"],
        "tools":["Current evidence search","Unit conversion","Quantity formula","Reviewed result register"],
        "outputs":["Provisional calculation, units, formula and exact input citations"],
        "checks":["Verify source scale, units and revision","Independent deterministic calculation","Classify estimate vs measured"],
        "holds":["Missing measurement, unknown scale or unsupported geometry","Conflicting input values"]},
 "U04":{**BASE,"title":"BOQ and specification reconciliation","purpose":"Identify quantity/unit/specification discrepancies without overwriting BOQ",
        "inputs":["Issued BOQ version","Current quantity and specification evidence","Selected measurement/comparison method"],
        "tools":["Workbook source reader","Versioned source lookup","Unit conversion","Separate workbook/CSV output"],
        "outputs":["Matched and unmatched items, quantities, units, specifications and source locations"],
        "checks":["Do not equate unsupported materials","Preserve original quantities and formulas","Record differences and omissions"],
        "holds":["Missing item, incompatible units or unproven equivalence"]},
 "U05":{**BASE,"title":"Programme evidence review","purpose":"Review read-only programme evidence and schedule risks",
        "inputs":["Identified programme version","Calendar and relationship evidence","Selected schedule review method"],
        "tools":["MPP/MSPDI/XER source readers","Schedule query","Source-linked report"],
        "outputs":["Activity/WBS review, dependency and calendar/float evidence, findings"],
        "checks":["Preserve unknown values","Check source calendar/relationship and duration units","No fabricated critical path"],
        "holds":["Unknown float/calendar","Missing predecessor or invalid source revision"]},
 "U06":{**BASE,"title":"Inspection request draft","purpose":"Prepare an unissued inspection request for identified work",
        "inputs":["Current construction context","Engineer-supplied item and location","Exact current project requirement","Adopted inspection procedure and practice/ethics sources"],
        "tools":["Current evidence search","Selected method lookup","Separate draft output"],
        "outputs":["Unissued inspection request with source requirements and unresolved fields"],
        "checks":["Exact current item and method evidence","No assertion of work readiness or acceptance"],
        "holds":["Missing/conflicting project evidence, method, location or context","Inspection status requires engineer confirmation"]},
 "U07":{**BASE,"title":"Method statement draft","purpose":"Prepare a source-backed unissued method statement for identified work",
        "inputs":["Current engineering context","Engineer-supplied item and location","Exact project requirement","Adopted method and practice/ethics sources"],
        "tools":["Current evidence search","Selected method lookup","Separate draft output"],
        "outputs":["Draft method statement with exact project and method excerpts and open fields"],
        "checks":["No invented sequence, equipment, hazards, tests or acceptance criteria","Engineer checks actual applicability"],
        "holds":["Missing/conflicting source evidence or adopted method","Work sequence, safety, resources and approval require engineer verification"]},
}
POLICY_TARGETS={"ETHICS":"Professional ethics source","PRACTICE":"Code of Practice source"}
TARGETS=(*POLICY_TARGETS,*PROCEDURES)


def _sha(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")).hexdigest()


def _contract(target,context=None):
    if target in POLICY_TARGETS:
        return {"version":CATALOG_VERSION,"target":target,"title":POLICY_TARGETS[target],
                "internal_policy_version":POLICY_VERSION,"authority":"EXTERNAL_SOURCE_REQUIRED"}
    if target not in PROCEDURES:
        raise ValueError("Unknown engineering procedure")
    spec=PROCEDURES[target]
    if context and (context.get("role") not in LEGACY_ROLES or context.get("discipline") not in LEGACY_DISCIPLINES
                    or context.get("stage") not in LEGACY_STAGES):
        # This is a new context-bound review template, not retroactive
        # alteration of v1 records or automatic method/discipline authority.
        return {**spec,"version":"1.1-context","roles":list(ROLES),"disciplines":list(DISCIPLINES),
                "stages":list(STAGES),
                "holds":[*spec["holds"],"Expanded context requires explicit method applicability; no specialist method inferred."]}
    return spec


def allowed_types(target):
    if target in POLICY_TARGETS: return {target}
    _contract(target)
    return {"PRACTICE","TECHNIQUE","MANUAL","STANDARD","CODE"}


def selected_sources(db,global_db,project_id,target):
    """Choices are only project-selected, declared references; never auto-adopt."""
    active=ReferenceManager(db).get_active(project_id) or {}
    if (active.get("meta") or {}).get("project_id")!=project_id:
        return []
    return [dict(i) for i in active.get("items",[]) if i.get("status")=="SELECTED" and
            i.get("type")=="standard" and i.get("source_type") in allowed_types(target)]


def resolve_clause(db,global_db,project_id,target,standard_id,locator):
    if not global_db or not str(locator or "").strip():
        raise ValueError("Exact selected source clause is required")
    choices=[i for i in selected_sources(db,global_db,project_id,target) if i["standard_id"]==standard_id]
    if len(choices)!=1:
        raise ValueError("Source is not selected or not appropriate for this authority type")
    choice=choices[0]
    standard=global_db.get_standard(standard_id)
    meta=json.loads((standard or {}).get("meta") or "{}")
    fields=("source_sha256","file_version_id","edition","region","publisher","source_type","code")
    if identity_holds(meta) or any(meta.get(k)!=choice.get(k) for k in fields):
        raise ValueError("Selected reference identity is unavailable or changed")
    digest=meta["source_sha256"]
    archive=resolve_archive(global_db.root_dir,digest,meta["archive_relpath"])
    if not archive.is_file() or sha256_file(archive)!=digest:
        raise ValueError("Reference original is missing or corrupt")
    rows=global_db.execute("SELECT path,text,meta FROM clauses WHERE standard_id=? AND lower(trim(path))=lower(trim(?))",
                           (standard_id,str(locator))).fetchall()
    if not rows or len({r[1] for r in rows})!=1 or any(str(p).strip().casefold()==str(locator).strip().casefold() for p in meta.get("conflict_locators",[])):
        raise ValueError("Reference clause missing or conflicting")
    path,text,raw=rows[0]
    clause=json.loads(raw or "{}")
    if clause.get("source_sha256")!=digest or not str(text).strip():
        raise ValueError("Clause lacks exact source binding")
    from src.reference_service.native_reference_pages import verify_indexed_clause
    try:verify_indexed_clause(archive,meta["source_path"],path,text,clause)
    except (OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:raise ValueError("Reference clause original verification unavailable.") from exc
    return {**{k:meta[k] for k in fields},"standard_id":standard_id,"locator":path,"clause_sha256":hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "excerpt":text,"quality":clause.get("quality"),"authority":"ENGINEER_SELECTED_SOURCE_REVIEW_ONLY"}


def resolve_reference_roles(db, global_db, project_id, *, governing_reference, method_reference,
                            target="U03", allow_same_source=False):
    """Resolve explicit governing and method roles independently."""
    resolved={}
    for role, ref in (("governing", governing_reference), ("method", method_reference)):
        if not isinstance(ref, dict) or not ref.get("standard_id") or not ref.get("path"):
            raise ValueError(f"Missing explicit {role} reference role")
        resolved[role]=resolve_clause(db,global_db,project_id,target,ref["standard_id"],ref["path"])
    if not allow_same_source and (resolved["governing"]["standard_id"],resolved["governing"]["locator"]) == (resolved["method"]["standard_id"],resolved["method"]["locator"]):
        raise ValueError("Governing and method roles require separate explicit establishment")
    return resolved


def _decode(row):
    if not row: return None
    result=dict(row)
    result["context"]=json.loads(result.pop("context_json"))
    result["source"]=json.loads(result.pop("source_json"))
    return result


def current_binding(db,project_id,target):
    return _decode(db.execute("SELECT * FROM engineering_procedure_bindings WHERE project_id=? AND target=? ORDER BY revision DESC LIMIT 1",
                              (project_id,target)).fetchone())


def review_binding_snapshot(db,project_id,journey):
    """Exact local procedure/policy choices bound to a review attempt."""
    return {target:current_binding(db,project_id,target)
            for target in (journey,*POLICY_TARGETS)}


def verify_review_bindings(db,global_db,project_id,journey,snapshot):
    if review_binding_snapshot(db,project_id,journey)!=snapshot:
        raise ValueError("Review method changed or professional policy changed; regenerate.")
    for target,record in snapshot.items():
        if record is None:continue
        if global_db is None:
            raise ValueError("Bound professional reference library unavailable; regenerate or open the library.")
        source=record["source"]
        try:
            current=resolve_clause(db,global_db,project_id,target,source["standard_id"],source["locator"])
        except (ValueError,OSError,KeyError) as exc:
            raise ValueError("Review method changed or professional reference source changed: "+str(exc)) from exc
        if record["catalog_sha256"]!=_sha(_contract(target,record.get("context"))) or current!=source:
            raise ValueError("Review method changed or professional reference source changed.")


def adopt(db,global_db,project_id,target,standard_id,locator,*,reason,confirmed=False):
    if confirmed is not True or not str(reason or "").strip() or len(str(reason))>1000:
        raise ValueError("Explicit engineer confirmation and selection reason are required")
    context=get_engineering_context(db,project_id)
    if not validate_current_context(context):
        raise ValueError("Current engineering context must be configured")
    spec=_contract(target,context)
    source=resolve_clause(db,global_db,project_id,target,standard_id,locator)
    with db.transaction() as conn:
        require_same_context(conn,project_id,context)
        prior=conn.execute("SELECT MAX(revision) FROM engineering_procedure_bindings WHERE project_id=? AND target=?",(project_id,target)).fetchone()[0] or 0
        conn.execute("INSERT INTO engineering_procedure_bindings VALUES (?,?,?,?,?,?,?,?,?)",
                     (uuid.uuid4().hex,project_id,target,prior+1,json.dumps(context,ensure_ascii=False),_sha(spec),
                      json.dumps(source,ensure_ascii=False),str(reason).strip(),db._ts()))
    return current_binding(db,project_id,target)


def status(db,global_db,project_id,target,*,include_policies=True):
    context=get_engineering_context(db,project_id)
    spec=_contract(target,context)
    record=current_binding(db,project_id,target)
    holds=[]
    if not validate_current_context(context): holds.append("Engineering context is missing or outdated")
    if not record: holds.append("No explicitly adopted exact source")
    else:
        if record["context"]!=context: holds.append("Engineering context changed since selection")
        if record["catalog_sha256"]!=_sha(spec): holds.append("Procedure template version changed")
        try:
            source=resolve_clause(db,global_db,project_id,target,record["source"]["standard_id"],record["source"]["locator"])
            if source!=record["source"]: holds.append("Reference clause or source identity changed")
        except (ValueError,OSError,KeyError) as exc:
            holds.append(str(exc))
    if target in PROCEDURES and include_policies:
        for policy in POLICY_TARGETS:
            if status(db,global_db,project_id,policy,include_policies=False)["state"]!="BOUND_REVIEW_ONLY":
                holds.append("Professional "+policy.lower()+" source is not current")
    return {"target":target,"contract":spec,"binding":record,"state":"HOLD" if holds else "BOUND_REVIEW_ONLY",
            "holds":holds,"can_certify":False}
