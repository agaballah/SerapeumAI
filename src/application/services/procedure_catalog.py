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
    if target == "ETHICS": return {"ETHICS"}
    # Explicit reviewer selection of an exact procedural clause, not automatic
    # governing adoption. resolve_clause/adopt still bind source and context.
    if target == "PRACTICE": return {"PRACTICE","MANUAL","TECHNIQUE","STANDARD"}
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


GOVERNING_NOT_SELECTED={"state":"HOLD_NOT_SELECTED","authority":"NO_GOVERNING_REFERENCE","holds":["No explicit applicable governing reference selected; method-only provisional review."]}


def resolve_governing_clause(db,global_db,project_id,target,choice):
    """The governing role is never implied by method choice or a model proposal.

    The stored UI selection binds the engineer's exact context and reason to
    the source identity. Direct explicit review inputs remain source review
    only, not statutory or contractual adoption. Historical bare UI choices
    are marked invalid on capture and must be selected again.
    """
    if not isinstance(choice,dict) or choice.get("_invalid") or not choice.get("standard_id") or not choice.get("path"):
        raise ValueError("Missing explicit governing reference or stale selection")
    context=get_engineering_context(db,project_id)
    if not validate_current_context(context): raise ValueError("Current engineering context required for governing selection")
    source=resolve_clause(db,global_db,project_id,target,choice["standard_id"],choice["path"])
    meta=json.loads(global_db.get_standard(source["standard_id"])["meta"])
    from src.reference_service.approved_reference_catalog import SHA as NIST_SHA
    provenance=meta.get("reference_provenance") or {}
    if source["source_sha256"]==NIST_SHA or "consultative" in str(provenance.get("applicability","")).casefold():
        raise ValueError("Consultative reference only; not an applicable governing requirement")
    if source["source_sha256"]=="b368087be2bf5628edcb0926110fa59ac1fec1b96be0574b5ceeb822d0413fc7":
        raise ValueError("INDOT technique selected for consultation only; no governing applicability established")
    if choice.get("binding_version") is not None:
        if (choice.get("binding_version")!=1 or choice.get("project_id")!=project_id or choice.get("context")!=context
                or choice.get("source")!=source or not str(choice.get("reason","")).strip()):
            raise ValueError("Governing selection context, source edition/locator or explicit reason changed; select again")
        if ReferenceManager(db).get_governing_reference(project_id)!=choice:
            raise ValueError("Governing selection superseded or cleared; select again")
        return {**source,"governing_selection":choice}
    return source


def revalidate_governing_source(db,global_db,project_id,target,source):
    if source.get("state")=="HOLD_NOT_SELECTED":return source
    choice=source.get("governing_selection") or {"standard_id":source["standard_id"],"path":source["locator"]}
    return resolve_governing_clause(db,global_db,project_id,target,choice)


def governing_selection(db,global_db,project_id,standard_id,path,*,reason,confirmed=False):
    if confirmed is not True or not str(reason or "").strip() or len(str(reason))>1000:
        raise ValueError("Explicit engineer confirmation and governing applicability reason required")
    context=get_engineering_context(db,project_id)
    selection={"standard_id":int(standard_id),"path":str(path)}
    source=resolve_governing_clause(db,global_db,project_id,"U03",selection)
    return {**selection,"binding_version":1,"project_id":project_id,"context":context,"source":source,"reason":str(reason).strip()}


def resolve_reference_roles(db, global_db, project_id, *, governing_reference, method_reference,
                            target="U03", allow_same_source=False):
    """Resolve distinct method and governing roles. Legacy implicit-same calls
    indicate method-only review and never manufacture governing authority."""
    if not isinstance(method_reference,dict) or not method_reference.get("standard_id") or not method_reference.get("path"):
        raise ValueError("Missing explicit method reference role")
    method=resolve_clause(db,global_db,project_id,target,method_reference["standard_id"],method_reference["path"])
    if allow_same_source and (governing_reference is None or governing_reference==method_reference):
        return {"governing":dict(GOVERNING_NOT_SELECTED),"method":method}
    governing=resolve_governing_clause(db,global_db,project_id,target,governing_reference)
    if (governing["standard_id"],governing["locator"])==(method["standard_id"],method["locator"]) and not governing_reference.get("binding_version"):
        raise ValueError("Governing and method roles require separate explicit establishment")
    return {"governing":governing,"method":method}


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


# The minimum qualified implementations are specific deterministic workflows,
# not arbitrary method strings or authority granted by a model.
EXECUTABLE_METHODS={
    ("U01","EXPLICIT_WRITTEN_LIMIT_REVIEW_V1"): {
        "id":"U01_WRITTEN_LIMIT_V1","descriptor_key":"algorithm","descriptor_value":"EXPLICIT_WRITTEN_LIMIT_REVIEW_V1",
        "source_roles":["Exact current project written criterion","Explicit selected governing bound, separate selected technique; professional adoption not inferred"],
        "inputs":["Same expressly confirmed criterion/basis","Unique original excerpt, units and direction"],
        "steps":["Verify original excerpts and selected method/revision","Normalize both dimensional values","Subtract independently","Hold physical applicability/compliance"],
        "units":"Exact selected unit and common dimensional base; rounded alternate unit held",
        "tools":["unit_conversion.local","calculator.local"],"max_calls":3,"order":"TWO_CONVERSIONS_SUBTRACT",
        "checks":["exact source and reference original excerpts","independent conversion and arithmetic"],"scope":"Written numerical comparison, not physical compliance"},
    ("U02","BID_ADDENDUM_IMPACT"): {
        "id":"U02_ISSUER_BOQ_REPLACEMENT_V1","descriptor_key":"algorithm","descriptor_value":"Exact current native bid row and explicit issuer replacement review",
        "source_roles":["Exact current issuer addendum and identified prior source, explicit replacement wording","Project issue rule only; no inferred general contract hierarchy"],
        "inputs":["Exact named items, prior/current documents and explicit issuer instructions","Current source quantities and units"],
        "steps":["Check each issuer and original issue identity","Keep original and replacement rows separately","Compare compatible units only","Independently calculate same-unit difference","Expose contradictions and holds"],
        "units":"Exact source units only; incomparable units held",
        "tools":["calculator.local"],"max_calls":25,"order":"SUBTRACT_ONLY_OPTIONAL",
        "checks":["native bid row/current version and issuer relationship","same-unit arithmetic"],"scope":"Observed issue-chain review, not contract/payment adoption"},
    ("U03","AVERAGE_END_AREA_US_CY_REVIEW_V1"): {
        "id":"U03_AVERAGE_END_AREA_V1","descriptor_key":"skill_id","descriptor_value":"AVERAGE_END_AREA_US_CY_REVIEW_V1",
        "source_roles":["Selected INDOT earthwork technique exact PDF p44","Separate selected WisDOT worksheet convention exact PDF p20; no statutory authority"],
        "inputs":["Explicit source workbook station rows, positive intervals and authored cut/fill area cells","Exact rounded formula and saved value"],
        "steps":["Verify workbook cells, headers and selected controlling convention","Check station differences","Apply average end area to ft² and ft /27","Compare per-increment rounding to saved values","Hold adjusted and payable quantities"],
        "units":"ft², ft, yd³; nearest whole yd³ per increment",
        "tools":["calculator.local"],"max_calls":140,"order":"AEA_CALCULATOR",
        "checks":["original_and_project_register_cells","independent_recalculation_vs_saved_values"],"scope":"Unadjusted selected average-end-area quantities"},
    ("U04","NATIVE_PROPOSAL_MEASUREMENT_PAYMENT_REVIEW_V1"): {
        "id":"U04_PROPOSAL_PAYMENT_BASIS_V1","descriptor_key":"skill_id","descriptor_value":"NATIVE_PROPOSAL_MEASUREMENT_PAYMENT_REVIEW_V1",
        "source_roles":["Exact issued project proposal and project payment clause","Selected NCDOT 2012 exact supported measurement/payment article; project applicability separately held"],
        "inputs":["Unique proposal item/code/source cells","Matching unit and exact project/specification clause"],
        "steps":["Bind exact original proposal and project clause","Select exact published article","Check stated payment unit","Normalize LF to m only where applicable","Hold actual payable quantity"],
        "units":"Original LF/EA; exact LF→m when selected",
        "tools":["unit_conversion.local"],"max_calls":1,"order":"CONVERSION_ONLY_OPTIONAL",
        "checks":["Positioned original cells, exact project clause, selected published article and unit"],"scope":"Recorded tender quantity/payment basis review, not payment"},
    ("U03","IFC_COMPLETE_SPACE_PROFILE_TAKEOFF_V1"): {
        "id":"U03_IFC_SPACE_PROFILE_AREA_V1","descriptor_key":"skill_id","descriptor_value":"IFC_COMPLETE_SPACE_PROFILE_TAKEOFF_V1",
        "source_roles":["Exact current authored IFC2X3 swept space profiles and separate recorded COBie areas","No governing measurement or payment authority inferred"],
        "inputs":["Complete current IFC space population; valid authored vertical closed swept profiles and SI units","Exact COBie Space row inventory and unique GUID joins"],
        "steps":["Verify exact original source and immutable raw receipts","Compute straight polygon and circular analytic area with explicit inner voids","Independently check validity and compare profile arithmetic","Retain separate literal GSA and COBie observations and unresolved authority"],
        "units":"m² source projected profile geometry; no workbook unit or net/gross equivalence inferred",
        "tools":[],"max_calls":0,"order":"NO_CALCULATOR",
        "checks":["whole current native profile and worksheet source receipts","closed profile analytic arithmetic and independent polygon check with explicit holds"],"scope":"Complete selected model draft geometric space profiles, not payable quantity"},
    ("U04","TXDOT_RECORDED_ENGINEER_ESTIMATE_V1"): {
        "id":"U04_RECORDED_ESTIMATE_V1","descriptor_key":"skill_id","descriptor_value":"TXDOT_RECORDED_ENGINEER_ESTIMATE_V1",
        "source_roles":["Exact published EE CSV same project/item/quantity/unit/rate and sealed estimate","Selected TxDOT October 2024 PS&E §§5.1/5.4 physical pp69,80,82; no transfer to another project"],
        "inputs":["Complete single current source project register, exact matching unit-rate field, explicitly confirmed currency","No alternate/A+B/force account; exact published totals"],
        "steps":["Verify whole CSV and selected source method","Check unique complete item sequence, source and unit/rate identity","Multiply each quantity by unit rate; round nearest cent","Sum line extensions and compare published total","Hold allowances/rate adoption/authority"],
        "units":"Exact source unit and supplied USD confirmation, nearest cent HALF_UP, no FX",
        "tools":["calculator.local"],"max_calls":201,"order":"MULTIPLY_ROWS_THEN_SUM",
        "checks":["exact original quantity/identity/unit and same item rate","independent line extensions and recorded sealed total"],"scope":"Recorded source-backed estimate check only, not new rate or commercial approval"},
    ("U05","SCHEDULE_REVISION_COMPARISON"): {
        "id":"U05_XER_REVISION_SOURCE_FIELDS_V1","descriptor_key":"algorithm","descriptor_value":"EXACT_XER_REVISION_SOURCE_FIELDS_V1",
        "source_roles":["Exact prior/current versioned native XER originals of same logical source","Distinct recorded project identity and lag-calendar option; project authority not inferred"],
        "inputs":["Identified prior/current archived original hashes and native project/activity/relationship/calendar/source rows","Exact native raw field-presence and source line evidence"],
        "steps":["Verify current and archived exact versions and native identity","Reconcile independently retained native raw rows with original","Compare source fields using authored identity, preserve blank vs absent","Record source differences and explicitly held relation identity or schedule interpretation","Re-execute same exact source register before review draft"],
        "units":"Authored native dates, hours, lag/calendar basis and literal fields only; no recalculated scheduling",
        "tools":[],"max_calls":0,"order":"NO_CALCULATOR",
        "checks":["exact source and activity identity","exact native XER prior/current field and source-line register re-executed"],"scope":"Bounded source revision register; not CPM, progress or contractual authority"},
    ("U05","SCHEDULE_CURRENT_REVIEW"): {
        "id":"U05_GAO_NATIVE_LOGIC_V1","descriptor_key":"algorithm","descriptor_value":"GAO_16_89G_BP2_LOGIC_REVIEW_V1",
        "source_roles":["Exact native MSPDI or XER project/task/edge/calendar source","Selected GAO-16-89G December 2015 BP2 exact PDF physical page61 consultation checklist"],
        "inputs":["Current native project identity and selected exact GAO method; authored status/calendar/constraint records"],
        "steps":["Verify native original and each activity/relationship ID","Apply exact recorded logic presence screen","Separate authored calendars/status/constraints and held scope","No calculated float, critical path, delay or approval"],
        "units":"Authored date/duration/lag formats retained; no new time arithmetic",
        "tools":[],"max_calls":0,"order":"NO_CALCULATOR",
        "checks":["exact source and activity identity","exact native dependency source and selected GAO checklist re-executed"],"scope":"Recorded programme logic and controls, no computed CPM"},
}

EXECUTABLE_METHODS[("U02","PARTIAL_TENDER_TABLE_RECONCILIATION_V1")]={"id":"U02_PARTIAL_TENDER_SOURCE_COMPARISON_V1","descriptor_key":"algorithm","descriptor_value":"PARTIAL_TENDER_TABLE_RECONCILIATION_V1","source_roles":["Engineer-selected complete drawing table immutable raw source review","Exact issued native proposal and selected project measurement/payment clauses"],"inputs":["All issuer item rows with current source/identity and separate literal candidate drawing rows"],"steps":["Verify exact current drawing receipt, issuer proposal and selected project measurement clauses","Enumerate all issuer rows, identical explicit item candidates only, preserve missing or duplicate identities","Compare source description/unit and subtract numeric written quantities only when same literal basis","Hold OCR, physical measurement, governing applicability and payment"],"units":"Preserve exact authored unit and candidate spelling; no inferred conversions","tools":["calculator.local"],"max_calls":64,"order":"SUBTRACT_ONLY_OPTIONAL","checks":["Exact current original source and every issuer row disposition","Deterministic same-written-unit candidate subtraction"],"scope":"Estimated source comparison only, no physical/payable quantity or approval"}

def executable_method(journey,intent,descriptor,context,allowed_tools,max_calls):
    spec=EXECUTABLE_METHODS.get((journey,intent))
    if spec is None:return None
    if not isinstance(descriptor,dict) or descriptor.get(spec["descriptor_key"])!=spec["descriptor_value"]:
        # Native schedule generic current review is permissible but explicitly
        # not the GAO-method-qualified procedure.
        if journey=="U05":return None
        raise ValueError("Selected bounded implementation does not match the versioned procedure.")
    if sorted(allowed_tools)!=sorted(spec["tools"]) or max_calls!=spec["max_calls"]:
        raise ValueError("Selected implementation tool scope differs from the versioned procedure.")
    if not validate_current_context(context):raise ValueError("Current role/stage/discipline required.")
    stages={"U02_ISSUER_BOQ_REPLACEMENT_V1":LEGACY_STAGES,
            "U02_PARTIAL_TENDER_SOURCE_COMPARISON_V1":("TENDER",),
            "U03_AVERAGE_END_AREA_V1":LEGACY_STAGES,
            "U04_PROPOSAL_PAYMENT_BASIS_V1":("TENDER","CONSTRUCTION"),
            "U04_RECORDED_ESTIMATE_V1":("TENDER","DESIGN")}.get(spec["id"],STAGES)
    roles=LEGACY_ROLES if "OPERATIONS_MAINTENANCE" not in stages else ROLES
    if context["stage"] not in stages or context["role"] not in roles:
        raise ValueError("Selected bounded procedure is outside this role/stage scope; no method authority assumed.")
    value={"schema":"bounded-executable-procedure/v1","journey":journey,"intent":intent,"version":"1.0","descriptor":descriptor,
           "context":context,"applicable_stages":list(stages),"eligible_roles":list(roles),**spec,"authority":"BOUNDED_EXECUTABLE_METHOD_REVIEW_ONLY","can_govern_truth":False}
    return {**value,"contract_sha256":_sha(value)}

def verify_executable_method(envelope,*,terminal=False):
    recorded=envelope.get("executable_procedure")
    if recorded is None:
        if envelope.get("contract_version")==3 and envelope.get("method") is not None:
            spec=EXECUTABLE_METHODS.get((envelope.get("journey"),envelope.get("intent")))
            if spec and (envelope["journey"]!="U05" or envelope["method"].get(spec["descriptor_key"])==spec["descriptor_value"]):
                raise ValueError("Required executable procedure identity is missing.")
            if envelope.get("method_qualification")!="OTHER_SOURCE_REVIEW_NO_MINIMUM_METHOD_CLAIM":
                raise ValueError("Method qualification disposition missing.")
        return
    if envelope.get("contract_version")==3 and envelope.get("method_qualification")!="BOUNDED_EXECUTABLE_METHOD_REVIEW_ONLY":
        raise ValueError("Executable method qualification disposition changed.")
    current=executable_method(envelope["journey"],envelope["intent"],envelope["method"],envelope["context"],recorded["tools"],recorded["max_calls"])
    if recorded!=current:raise ValueError("Versioned executable procedure changed; regenerate.")
    inputs=envelope.get("evidence_plan",[])
    if any(t["stage"]=="EVIDENCE_BOUND" for t in envelope["transitions"]) and not inputs:
        raise ValueError("Exact current source evidence required by the executable procedure.")
    attempts=envelope.get("attempts",[])
    if len(attempts)>recorded["max_calls"] or any(a["tool_id"] not in recorded["tools"] for a in attempts):
        raise ValueError("Tool attempts outside executable method scope.")
    tools=[a["tool_id"] for a in attempts];ops=[a.get("arguments",{}).get("operation") for a in attempts]
    order=recorded["order"]
    if order=="TWO_CONVERSIONS_SUBTRACT" and (tools!=["unit_conversion.local","unit_conversion.local","calculator.local"][:len(tools)] or (len(tools)==3 and ops[2]!="subtract")):
        raise ValueError("Wrong ordered written-limit tool sequence.")
    if order=="SUBTRACT_ONLY_OPTIONAL" and any(x!="subtract" for x in ops):raise ValueError("Issuer comparison only allows same-unit subtraction.")
    if order=="AEA_CALCULATOR":
        pattern=("subtract","average","multiply","divide","average","multiply","divide")
        if any(op!=pattern[i%len(pattern)] for i,op in enumerate(ops)):
            raise ValueError("Average-end-area must use ordered station difference and cut/fill average, product, conversion.")
    if order=="MULTIPLY_ROWS_THEN_SUM" and (any(op!="multiply" for op in ops[:-1]) or (ops and ops[-1] not in ("multiply","sum"))):
        raise ValueError("Estimate procedure requires item extensions then subtotal.")
    if terminal:
        if order=="TWO_CONVERSIONS_SUBTRACT" and len(tools)!=3:raise ValueError("Incomplete written-limit tool sequence.")
        if order=="AEA_CALCULATOR" and (not ops or len(ops)%7):raise ValueError("Incomplete average-end-area interval sequence.")
        if order=="MULTIPLY_ROWS_THEN_SUM" and (len(tools)<2 or ops[-1]!="sum"):raise ValueError("Incomplete estimate extension and subtotal sequence.")
        if any(a["status"]!="SUCCEEDED" for a in attempts):raise ValueError("Executable procedure has unsuccessful tool attempts.")
        passed={x.get("check") for x in envelope.get("checks",[]) if x.get("status")=="PASS"}
        if not set(recorded["checks"])<=passed:raise ValueError("Required independent executable-procedure checks are incomplete.")
