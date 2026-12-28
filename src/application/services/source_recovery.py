"""Deterministic source gap assessment and approved raw recovery registry.

Source receipts precede fact construction. No engineering interpretation,
model-transcribed values, FTS merge, fact writes or replacement of original
extraction records. Only explicit evidence of a gap makes a recovery eligible.
"""
import hashlib
import json
from pathlib import Path
from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
from src.infra.persistence.original_archive import current_mounted_source_matches
from src.engine.extractors.pdfium_vector_evidence import canonical

VERSION="SOURCE_RECOVERY_CONTRACT_V1"
PDF_VISUAL_TEXT="PDF_VISUAL_SOURCE_TEXT"
PDF_EMBEDDED_FONT="PDF_EMBEDDED_FONT_CANDIDATES"
PDF_NATIVE_BUDGET="PDF_NATIVE_PAGE_BUDGET_RECOVERY"
PDF_TAGGED_CELL="PDF_TAGGED_NATIVE_CELL_TEXT"
WORKBOOK_NATIVE_DEFINITIONS="WORKBOOK_NATIVE_DEFINITION_SOURCE_RECOVERY"
OFFICE_PICTURE_CUSTODY="OFFICE_NATIVE_PICTURE_CUSTODY_RECOVERY"
NATIVE_CONTINUATION_SKILLS=frozenset((PDF_NATIVE_BUDGET,PDF_TAGGED_CELL,WORKBOOK_NATIVE_DEFINITIONS,OFFICE_PICTURE_CUSTODY))
DGN_DIMENSION_MARKERS="DGN_DIMENSION_SOURCE_MARKERS"
MAX_AUTO_PAGES=4
MAX_NATIVE_AUTO_SOURCE_PAGES=32
MAX_NATIVE_AUTO_BYTES=24*1024*1024
PENDING_NATIVE="PENDING_NATIVE_CONTINUATION"
MAX_RECEIPT_BYTES=4*1024*1024

def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()

def _source(db,vid):
    row=resolve_inspector_version(db,file_version_id=vid)
    if row["registry_project_id"]!=db.project_id or not db.execute(
        "SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",
        (db.project_id,row["source_path"],row["sha256"])).fetchone():
        raise ValueError("Source is not current in this project.")
    archive=verified_inspector_archive(db,row)
    if not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"]):
        raise ValueError("Current source bytes changed. Refresh intake.")
    run=db.execute("SELECT run_id,status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
    if not run or run["status"] not in ("SUCCESS","PARTIAL"):
        raise ValueError("Original extraction has not completed.")
    ident={"project_id":db.project_id,"file_version_id":vid,"source_sha256":row["sha256"],
           "source_path":row["source_path"],"file_ext":row["file_ext"].lower(),"extraction_run_id":run["run_id"],
           "extraction_status":run["status"]}
    return ident,archive,json.loads(run["diagnostics_json"] or "{}")

def _pdf_assessment(db,ident,meta,page=None):
    params=[ident["file_version_id"]]
    sql="SELECT page_no,text_content,metadata_json FROM pdf_pages WHERE file_version_id=?"
    if page is not None:sql+=" AND page_no=?";params.append(page)
    rows=db.execute(sql+" ORDER BY page_no",tuple(params)).fetchall()
    if not rows:raise ValueError("No current raw page record for selected source.")
    out=[]
    # Actual persisted table hierarchy proves a bounded source scope exists;
    # lack of a table tag elsewhere does not prove absence of untagged tables.
    first=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=1",(ident["file_version_id"],)).fetchone()
    table_manifest=json.loads(first[0]).get("pdf_authored_table_source") if first else None
    tagged_pages={ref.get("page") for r in (table_manifest or {}).get("records",[]) if r.get("mapped_role") in ("/TH","/TD") for ref in r.get("content_refs",[])}
    for r in rows:
        n,text,raw=r;pm=json.loads(raw or "{}");composition=pm.get("composition")
        quality=pm.get("evidence_quality");manifest=pm.get("pdfium_raw_text_manifest") or {}
        reasons=[]
        from src.engine.extractors.pdfium_text_evidence import mode_scope
        mode_hold=quality=="NATIVE_RENDER_MODE_UNVERIFIED" or (manifest.get("status")=="NATIVE_TEXT_CAPTURED" and "render_command_spans" in manifest and mode_scope(manifest))
        if mode_hold:reasons.append("NATIVE_RENDER_COMMAND_REVIEW_REQUIRED")
        if quality in ("OCR_REQUIRED","OCR_UNVERIFIED","NATIVE_FONT_MAPPING_UNVERIFIED","NATIVE_RENDER_MODE_UNVERIFIED"):reasons.append(quality)
        if composition in ("scanned","combined") and quality!="NATIVE" and not reasons:reasons.append("VISUAL_TEXT_COVERAGE_UNVERIFIED")
        native_budget=(manifest.get("status")=="HOLD" and manifest.get("reason")=="NATIVE_TEXT_STORAGE_BUDGET"
            and manifest.get("source_sha256")==ident["source_sha256"] and manifest.get("run_id")==ident["extraction_run_id"]
            and manifest.get("page_no")==n and type(manifest.get("characters_observed")) is int and manifest["characters_observed"]>0)
        if native_budget:reasons.append("EXACT_NATIVE_CHARACTER_STORAGE_BUDGET_GAP")
        if manifest.get("status")=="NATIVE_TEXT_HOLD" or manifest.get("unresolved_native_characters",0):
            reasons.append("NATIVE_CHARACTER_COVERAGE_HELD")
        for key in ("ocr_holds","pdf_outlined_dimension_holds","pdf_vector_text_review_holds","pdf_native_font_mapping_holds","pdfium_native_text_holds"):
            if any(isinstance(h,dict) and h.get("page")==n for h in meta.get(key,[])):reasons.append(key)
        tagged=None
        if n in tagged_pages:
            from src.application.services.pdf_tagged_cell_text_review import prepare
            tagged=prepare(db,ident["file_version_id"],n)
            reasons.append("EXACT_AUTHORED_TABLE_CELL_LITERAL_BINDING_GAP" if tagged and tagged.get("eligible") else "AUTHORED_TABLE_CELL_LITERAL_BINDING_HELD")
        # Source classifications are literal-data evidence: no engineering
        # label absence inferred from an unsuccessful search or zero captions.
        if composition=="empty" and not reasons:state="NOT_APPLICABLE_EMPTY_SOURCE"
        elif reasons:state="EXPLICIT_SOURCE_TEXT_GAP"
        elif composition in ("vector","scanned","combined","interactive") and quality:state="NO_EXPLICIT_TEXT_GAP"
        else:state="SOURCE_TEXT_COVERAGE_UNASSESSED"
        source_input=digest({"page":n,"text":text or "","page_metadata_sha256":hashlib.sha256((raw or "").encode()).hexdigest(),
                             "reasons":reasons,"source":ident})
        eligible=[PDF_NATIVE_BUDGET] if native_budget else [PDF_TAGGED_CELL] if tagged and tagged.get("eligible") else [] if n in tagged_pages else [PDF_VISUAL_TEXT] if state=="EXPLICIT_SOURCE_TEXT_GAP" else []
        if mode_hold and not native_budget and n not in tagged_pages:
            # No automatic visual/OCR replay merely to classify authored render
            # commands. Known independent OCR gaps retain their existing route.
            if quality not in ("OCR_REQUIRED","OCR_UNVERIFIED","NATIVE_FONT_MAPPING_UNVERIFIED") and not any(x in reasons for x in ("pdf_outlined_dimension_holds","pdf_vector_text_review_holds","ocr_holds","NATIVE_CHARACTER_COVERAGE_HELD")):eligible=[]
        if tagged:source_input=digest([source_input,tagged])
        if state=="EXPLICIT_SOURCE_TEXT_GAP" and not native_budget and n not in tagged_pages and (quality=="NATIVE_FONT_MAPPING_UNVERIFIED" or "NATIVE_CHARACTER_COVERAGE_HELD" in reasons):
            from src.application.services.pdf_authored_text_review import read_page,embedded_cmap_candidates
            authored=read_page(db,ident["file_version_id"],n)
            candidate=embedded_cmap_candidates(authored)
            if candidate.get("status")=="EMBEDDED_FONT_CANDIDATE_REVIEW_ONLY" and candidate.get("unique_candidate_codes",0)>0:
                eligible.insert(0,PDF_EMBEDDED_FONT)
                source_input=digest([source_input,authored["manifest"]["chunk_set_sha256"],candidate])
        entry={"page":n,"state":state,"reasons":reasons,"composition":composition,
                    "input_sha256":source_input,"eligible_skills":eligible}
        if pm.get("pdf_markup_source_fields"):
            from src.application.services.pdf_shx_source_lookup import inventory
            shx=inventory(pm,n)
            if shx["records"] or shx["held"]:
                entry["primary_shx_inventory"]={"record_count":len(shx["records"]),"held_count":len(shx["held"]),
                    "markup_budget_hold":shx["markup_budget_hold"],"record_sha256":shx["record_sha256"],
                    "scope_status":shx["scope_status"],"visible_text_complete":False}
        out.append(entry)
    return out

def _dgn_assessment(db,ident,meta,page=None):
    if page not in (None,0):raise ValueError("Choose the exact native DGN source, not a physical PDF page.")
    from src.application.services.dgn_dimension_source_review import persisted_inventory
    native=meta.get("native_ezdgn") or {};reasons=[];eligible=[];inventory=[]
    if native.get("dimension_source_count") and native.get("dimension_marker_observation_count"):
        try:
            inventory=persisted_inventory(db,ident,native)
            if any(x["markers"] for x in inventory):
                reasons=["NATIVE_DIMENSION_DISPLAY_NOT_DECODED","EXACT_ESCAPED_LITERAL_MARKERS_AVAILABLE"]
                eligible=[DGN_DIMENSION_MARKERS]
        except (ValueError,TypeError,KeyError,RuntimeError):reasons=["NATIVE_DIMENSION_SOURCE_RECORD_IDENTITY_HOLD"]
    elif native.get("dimension_source_count"):reasons=["NATIVE_DIMENSION_DISPLAY_NOT_DECODED_NO_ELIGIBLE_LITERAL_MARKER"]
    elif meta.get("dgn_status")=="hold":reasons=["NATIVE_DGN_READER_UNAVAILABLE"]
    return [{"page":0,"state":"EXPLICIT_NATIVE_DIMENSION_SOURCE_GAP" if reasons else "NO_EXPLICIT_RECOVERABLE_DIMENSION_SCOPE",
             "reasons":reasons,"composition":"native_dgn","input_sha256":digest(["DGN_NATIVE_ORIGINAL_SUFFIX_REVIEW_V1",ident,native.get("dimension_source_count"),native.get("dimension_marker_observation_count"),inventory,reasons]),"eligible_skills":eligible}]

def _workbook_assessment(db,ident,meta,page=None):
    if page not in (None,0):raise ValueError("Choose exact native workbook, not physical PDF page.")
    current=meta.get("workbook_native_definitions")
    if current:
        # Existing primary scope is already disposed through the common
        # capability contract. Preserve established primary assessment
        # identity; never recover a duplicate or retry a bounded reader hold.
        return [{"page":0,"state":"UNASSESSED_FORMAT_SOURCE_CONTRACT","reasons":["No approved automatic recovery contract for this source format."],"input_sha256":digest(ident),"eligible_skills":[]}]
    # Legacy intake lacked native formula-source descriptors and definitions.
    # This is an unassessed required literal source scope, not proof that
    # a given name/formula exists or that any cached formula is correct.
    n=db.execute("SELECT count(*) FROM register_rows WHERE file_version_id=?",(ident["file_version_id"],)).fetchone()[0]
    expected=meta.get("row_count")
    eligible=[WORKBOOK_NATIVE_DEFINITIONS] if type(expected) is int and expected==n else []
    reason="PRIMARY_WORKBOOK_DEFINITION_SCOPE_NOT_CAPTURED" if eligible else "PRIMARY_WORKBOOK_ROW_CUSTODY_MISMATCH"
    return [{"page":0,"state":"EXPLICIT_NATIVE_WORKBOOK_SOURCE_GAP","reasons":[reason],"composition":"native_workbook",
      "input_sha256":digest([ident,"LEGACY_NATIVE_DEFINITION_SCOPE_V1",n,expected,meta.get("register_rows_sha256")]),"eligible_skills":eligible}]

# Format/content-specific adapters implement the same explicit source contract.
# Unregistered routes retain original extraction and an explicit scoped hold;
# no unsupported recovery call or inference of full source coverage.
def _office_assessment(db,ident,meta,page=None):
    ext=ident["file_ext"]
    entries=_workbook_assessment(db,ident,meta,0) if ext in (".xlsx",".xlsm") else [{"page":0,"state":"UNASSESSED_FORMAT_SOURCE_CONTRACT","reasons":["No approved automatic recovery contract for this source format."],"input_sha256":digest(ident),"eligible_skills":[]}]
    # Scope 1 is a package-level native resource, NOT physical page 1.
    if not isinstance(meta.get("office_picture_source"),dict):
        import zipfile
        from src.engine.extractors.document_preflight import MAX_PACKAGE_BYTES,MAX_MEMBERS
        _,archive,_=_source(db,ident["file_version_id"])
        if Path(archive).stat().st_size>MAX_PACKAGE_BYTES:raise ValueError("Office package exceeds recovery inspection budget")
        with zipfile.ZipFile(archive) as z:
            if len(z.infolist())>MAX_MEMBERS:raise ValueError("Office package member count exceeds recovery inspection budget")
            media=sorted((i.filename,i.file_size) for i in z.infolist() if i.filename.startswith(("xl/media/","ppt/media/","word/media/")) and not i.is_dir())
        if media:
            entries.append({"page":1,"scope_label":"Native Office embedded picture custody (package scope, not page 1)","state":"EXPLICIT_NATIVE_OFFICE_PICTURE_GAP","reasons":["DECLARED_NATIVE_MEDIA_MISSING_PRIMARY_CUSTODY"],"composition":"native_office_package","input_sha256":digest([ident,"OFFICE_PICTURE_SCOPE_V1",media]),"eligible_skills":[OFFICE_PICTURE_CUSTODY]})
    if page is None:return entries
    found=[e for e in entries if e["page"]==page]
    if not found:raise ValueError("No eligible Office recovery scope.")
    return found

ASSESSORS={".pdf":_pdf_assessment,".dgn":_dgn_assessment,".xlsx":_office_assessment,".xlsm":_office_assessment,".docx":_office_assessment,".pptx":_office_assessment}
SKILLS={PDF_TAGGED_CELL:{"description":"Join exact existing authored tagged table cell/MCID hierarchy to protected current original top-level native character IDs and explicit generated whitespace. Preserve nontext, ambiguous, control-code and nested source holds; no semantic interpretation or guessed values.","operation":"pdf_tagged_native_cell_text"},PDF_NATIVE_BUDGET:{"description":"Recover exact authored native characters and coordinates from a protected original page whose primary native manifest explicitly hit storage budget. Preserve original hold, immutable selected-page receipt, remaining unknown scope; no OCR, engineering meaning or certification.","operation":"pdf_native_page_characters"},DGN_DIMENSION_MARKERS:{"description":"Reopen exact native DGN source and qualify literal escaped ASCII marker occurrences in type-33 dimension records; preserve byte offsets and unknown displayed value, no inferred dimension.","operation":"dgn_existing_native_reader"},PDF_EMBEDDED_FONT:{"description":"Recover review-only literal glyph alternatives from the exact embedded font map and original encoded operands; preserve ambiguous/unmapped codes and no visible-text or engineering approval.","operation":"pdf_embedded_font_candidates"},PDF_VISUAL_TEXT:{"description":"Read literal visible source text from exact original PDF page via protected OCR, retaining all candidate lines and coordinates. Not verified text or engineering meaning.","operation":"pdf_sheet_ocr"}}

SKILLS[WORKBOOK_NATIVE_DEFINITIONS]={"description":"Recover exact original workbook names/sheet identities/data validations/physical formula descriptors and saved values from a legacy current source that lacks native definition custody. Preserve shared follower absent expressions, unverified expanded/cache projections, no formula evaluation, no external fetching.","operation":"workbook_native_definition_inventory"}

SKILLS[OFFICE_PICTURE_CUSTODY]={"description":"Recover exact native Office picture occurrence, relationship and archived media identities. No image decoding, text recognition, macro execution, or interpretation.","operation":"office_picture_custody"}

def routing_projection(plan,meta,db=None):
    """Executable eligibility is the current assessor result, never a guessed full pass."""
    from src.engine.extractors.native_reader import retry_needed
    from src.engine.extractors.mpxj_wrapper import retry_mpp
    ident=plan["source"];ext=ident["file_ext"]
    eligible=sorted({k for e in plan["entries"] for k in e["eligible_skills"]})
    retry=retry_needed(ext,meta) if ext in (".dwg",".rvt",".rfa") else retry_mpp(meta) if ext==".mpp" else False
    done=_current_plan_dispositions(plan,_rows(db,ident)) if db is not None else {}
    scopes=[]
    for e in plan["entries"]:
        if not e["eligible_skills"]:continue
        d=done.get(e["page"])
        scopes.append({"scope":e.get("scope_label") or e["page"],"skills":e["eligible_skills"],"disposition":d["status"] if d else "NOT_YET_DISPOSED","receipt_id":d["receipt_id"] if d else None})
    native=[k for k in eligible if k in NATIVE_CONTINUATION_SKILLS]
    review=[k for k in eligible if k not in NATIVE_CONTINUATION_SKILLS]
    return {"current_automatic_literal_skills":native,"eligible_review_only_skills":review,"scope_dispositions":scopes,
            "primary_reader_retry_eligible":bool(retry),
            "unresolved_source_capabilities":[{"capability":c["capability"],"required":c["required_authored_information"],"state":c["state"]} for c in plan["capability_contract"]["capabilities"] if c["state"] in ("EXPLICIT_SOURCE_GAP","SOURCE_SCOPE_HOLD","REQUIRED_SCOPE_UNKNOWN_NOT_ABSENT","OBSERVED_COUNT_MISMATCH_HOLD","SOURCE_MANIFEST_OR_CHUNK_HOLD")],
            "default_unresolved_disposition":"HOLD_NO_UNQUALIFIED_LITERAL_RECOVERY",
            "can_govern_truth":False}

def assess(db,vid,page=None):
    ident,archive,meta=_source(db,vid)
    fn=ASSESSORS.get(ident["file_ext"])
    if fn:entries=fn(db,ident,meta,page)
    elif page is not None:raise ValueError("No approved page recovery contract for this source format.")
    else:entries=[{"page":0,"state":"UNASSESSED_FORMAT_SOURCE_CONTRACT","reasons":["No approved automatic recovery contract for this source format."],"input_sha256":digest(ident),"eligible_skills":[]}]
    plan={"schema":VERSION,"source":ident,"entries":entries,"assessment_sha256":digest([ident,entries]),"can_govern_truth":False}
    # Whole-source capability inventory is separate from page-level repair
    # eligibility, preserving exact historical source recovery entry identity.
    if page is None:
        from src.application.services.source_capability_coverage import inspect_source
        plan["capability_contract"]=inspect_source(db,ident,meta,entries=entries)
        plan["recovery_routing"]=routing_projection(plan,meta,db)
    return plan,archive

def _append(db,plan,kind,state,page,body,input_sha,*,native_budget_limit=None,embedded_review_limit=False):
    ident=plan["source"]
    live,_,_=_source(db,ident["file_version_id"])
    if live!=ident:raise ValueError("Source changed during raw recovery.")
    payload={"schema":VERSION,"source":ident,"assessment_sha256":plan["assessment_sha256"],"status":state,
             "page":page,"body":body,"can_govern_truth":False}
    encoded=canonical(payload);size=len(encoded.encode())
    if size>MAX_RECEIPT_BYTES:raise ValueError("Source recovery receipt exceeds bounded storage.")
    h=hashlib.sha256(encoded.encode()).hexdigest()
    rid="source_recovery_"+digest([kind,input_sha,h])
    with db.transaction():
        if embedded_review_limit:
            prior=db.execute("""SELECT receipt_id FROM source_recovery_receipts WHERE project_id=? AND file_version_id=? AND extraction_run_id=?
                AND kind='DISPOSITION' AND input_sha256=? AND status LIKE 'EMBEDDED_RASTER_OCR_%' ORDER BY rowid LIMIT 1""",
                (ident["project_id"],ident["file_version_id"],ident["extraction_run_id"],input_sha)).fetchone()
            if prior:return prior[0]
            used=db.execute("""SELECT COUNT(*),COALESCE(SUM(length(CAST(payload_json AS BLOB))),0) FROM source_recovery_receipts
                WHERE project_id=? AND file_version_id=? AND extraction_run_id=? AND status LIKE 'EMBEDDED_RASTER_OCR_%'""",
                (ident["project_id"],ident["file_version_id"],ident["extraction_run_id"])).fetchone()
            if used[0]>=32 or used[1]+size>24*1024*1024:raise ValueError("EMBEDDED_RASTER_REVIEW_STORAGE_LIMIT_HOLD")
        if native_budget_limit is not None and not db.execute("SELECT 1 FROM source_recovery_receipts WHERE receipt_id=?",(rid,)).fetchone():
            existing=db.execute("""SELECT COALESCE(SUM(length(CAST(payload_json AS BLOB))),0) FROM source_recovery_receipts
                WHERE project_id=? AND file_version_id=? AND extraction_run_id=? AND (status IN ('EXACT_NATIVE_PAGE_BUDGET_RECOVERED','OFFICE_RAW_PICTURE_PACKET','OFFICE_RAW_PICTURE_MANIFEST')
                OR (status='RAW_RECOVERY_REVIEW_ONLY' AND json_extract(payload_json,'$.body.selected_skill') IN (?,?,?)))""",
                (ident["project_id"],ident["file_version_id"],ident["extraction_run_id"],PDF_NATIVE_BUDGET,PDF_TAGGED_CELL,OFFICE_PICTURE_CUSTODY)).fetchone()[0]
            if existing+size>native_budget_limit:raise ValueError("AUTOMATIC_NATIVE_STORAGE_LIMIT_HOLD")
        db.execute("""INSERT OR IGNORE INTO source_recovery_receipts(receipt_id,project_id,file_version_id,
            extraction_run_id,source_sha256,page_no,kind,input_sha256,status,payload_json,payload_sha256,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",(rid,ident["project_id"],ident["file_version_id"],ident["extraction_run_id"],ident["source_sha256"],
            page,kind,input_sha,state,encoded,h,db._ts()))
        saved=db.execute("SELECT payload_json,payload_sha256 FROM source_recovery_receipts WHERE receipt_id=?",(rid,)).fetchone()
        if not saved or tuple(saved)!=(encoded,h):raise ValueError("Immutable source recovery receipt identity conflict.")
    return rid

def record_intake_assessment(db,vid,model_ready,*,query_scoped=False):
    plan,_=assess(db,vid)
    eligible=any(e["eligible_skills"] for e in plan["entries"])
    state=("QUERY_SCOPED_OTHER_GAPS_HELD" if eligible and query_scoped else "PENDING_APPROVED_RECOVERY" if eligible and model_ready else "MODEL_UNAVAILABLE_HOLD" if eligible
           else "NO_ELIGIBLE_RECOVERY_WITH_EXPLICIT_SCOPE")
    contract=plan["capability_contract"]
    if any(c["state"] in ("OBSERVED_COUNT_MISMATCH_HOLD","SOURCE_MANIFEST_OR_CHUNK_HOLD") for c in contract["capabilities"]):
        state="SOURCE_CUSTODY_MISMATCH_HOLD"
    prior=[r for r in _rows(db,plan["source"]) if r["kind"]=="ASSESSMENT"]
    body={"entries":plan["entries"],"capability_contract":contract}
    # Identical current decision is idempotent. A return to an earlier
    # positive state after a later hold must append a new assessment event,
    # not silently revive an old receipt whose ordering remains stale.
    if prior and prior[-1]["status"]==state and all(prior[-1]["payload"]["body"].get(k)==v for k,v in body.items()):
        rid=prior[-1]["receipt_id"]
    else:
        if prior:body["supersedes_assessment_receipt_id"]=prior[-1]["receipt_id"]
        rid=_append(db,plan,"ASSESSMENT",state,0,body,plan["assessment_sha256"])
    return {"receipt_id":rid,"status":state,"eligible_pages":[e["page"] for e in plan["entries"] if e["eligible_skills"]],
            "fact_stage_allowed":state not in ("PENDING_APPROVED_RECOVERY","SOURCE_CUSTODY_MISMATCH_HOLD")}

def receipt_envelope(row, *, ident=None):
    """Read existing immutable receipt with the same bounds as its writer."""
    encoded=row.get("payload_json")
    if not isinstance(encoded,str):
        raise ValueError("Stored source recovery receipt integrity or size hold.")
    try:
        raw=encoded.encode()
        if len(raw)>MAX_RECEIPT_BYTES or hashlib.sha256(raw).hexdigest()!=row["payload_sha256"]:
            raise ValueError("Stored source recovery receipt digest or size mismatch.")
        p=json.loads(encoded)
        if not isinstance(p,dict) or p.get("schema")!=VERSION or not isinstance(p.get("body"),dict):
            raise ValueError("Stored source recovery schema or body invalid.")
        source=p.get("source")
        if (not isinstance(source,dict) or
            any(source.get(k)!=row.get(k) for k in ("project_id","file_version_id","extraction_run_id","source_sha256"))
            or (ident is not None and source!=ident)
            or p.get("status")!=row["status"] or type(p.get("page")) is not int or p["page"]!=row["page_no"]
            or p.get("can_govern_truth") is not False or row["kind"] not in ("ASSESSMENT","DISPOSITION")
            or not isinstance(p.get("assessment_sha256"),str)
            or row["receipt_id"]!="source_recovery_"+digest([row["kind"],row["input_sha256"],row["payload_sha256"]])):
            raise ValueError("Stored source recovery identity mismatch.")
        if row["kind"]=="ASSESSMENT":
            body=p["body"];entries=body.get("entries");contract=body.get("capability_contract")
            if (not isinstance(entries,list) or any(not isinstance(e,dict) or type(e.get("page")) is not int or
                        not isinstance(e.get("input_sha256"),str) or not isinstance(e.get("eligible_skills"),list) for e in entries)
                or (contract is not None and (not isinstance(contract,dict) or
                        not isinstance(contract.get("capabilities"),list) or
                        not isinstance(contract.get("eligible_approved_skills"),list)))):
                raise ValueError("Stored source recovery assessment structure invalid.")
    except (KeyError,TypeError,UnicodeError,RecursionError) as exc:
        raise ValueError("Stored source recovery receipt shape invalid.") from exc
    return p


def _rows(db,ident):
    # SQL refuses the existing 4 MiB writer cap before transferring any oversized
    # stored value into Python (including UTF-8 values with fewer characters).
    rows=db.execute("""SELECT receipt_id,project_id,file_version_id,extraction_run_id,source_sha256,
        page_no,kind,input_sha256,status,CASE WHEN typeof(payload_json)='text'
          AND length(CAST(payload_json AS BLOB))<=? THEN payload_json END AS payload_json,
        payload_sha256,created_at FROM source_recovery_receipts WHERE project_id=? AND file_version_id=?
        AND extraction_run_id=? AND source_sha256=? ORDER BY rowid""",
        (MAX_RECEIPT_BYTES,ident["project_id"],ident["file_version_id"],ident["extraction_run_id"],ident["source_sha256"]))
    out=[]
    for r in rows:
        row=dict(r);p=receipt_envelope(row,ident=ident);row.pop("payload_json")
        out.append({**row,"payload":p})
    return out

def fact_stage(db,vid):
    """Audit source disposition before a separate native-only fact build."""
    if not db.execute("SELECT 1 FROM source_recovery_receipts WHERE file_version_id=? LIMIT 1",(vid,)).fetchone():
        return {"status":"LEGACY_NO_RECOVERY_ASSESSMENT","receipt_ids":[]}
    ident,_,_=_source(db,vid);rows=_rows(db,ident)
    assessments=[r for r in rows if r["kind"]=="ASSESSMENT"]
    if not assessments:return {"status":"NO_CURRENT_RECOVERY_ASSESSMENT","receipt_ids":[]}
    a=assessments[-1];current,_=assess(db,vid)
    if a["payload"]["assessment_sha256"]!=current["assessment_sha256"]:
        raise ValueError("Current source evidence differs from the recorded recovery assessment.")
    saved_contract=a["payload"]["body"].get("capability_contract")
    if saved_contract and saved_contract!=current["capability_contract"]:
        raise ValueError("Current native source capability inventory differs from recorded assessment.")
    if a["status"]=="SOURCE_CUSTODY_MISMATCH_HOLD":
        raise ValueError("Observed native source receipt count/identity mismatch; fact construction held.")
    inputs={e["page"]:e["input_sha256"] for e in current["entries"]}
    required={e["page"] for e in current["entries"] if e["eligible_skills"]}
    latest={r["page_no"]:r for r in rows if r["kind"]=="DISPOSITION" and inputs.get(r["page_no"])==r["input_sha256"]}
    dispositions=[r for r in latest.values() if r["status"]!=PENDING_NATIVE and not (a["status"]=="PENDING_APPROVED_RECOVERY" and r["status"]=="MODEL_UNAVAILABLE_HOLD")]
    if a["status"]=="PENDING_APPROVED_RECOVERY" and not required<={r["page_no"] for r in dispositions}:
        raise ValueError("Source recovery decision is pending before fact construction.")
    for r in dispositions:_verify_budget_link(db,ident,r,rows)
    from src.application.services.pdf_render_command_review import legacy_fact_receipt
    qualified=[r["receipt_id"] for r in rows if legacy_fact_receipt(db,ident,r)] if ident["file_ext"]==".pdf" else []
    return {"status":"SOURCE_RECOVERY_DISPOSITION_RECORDED","assessment_status":a["status"],"receipt_ids":[a["receipt_id"]]+[r["receipt_id"] for r in dispositions]+qualified,"raw_recovery_governs_facts":False}

def _verify_budget_link(db,ident,row,rows):
    body=row["payload"]["body"]
    if body.get("selected_skill")==OFFICE_PICTURE_CUSTODY and row["status"]=="RAW_RECOVERY_REVIEW_ONLY":
        from src.application.services.office_picture_source_review import old_receipts
        saved=old_receipts(db,ident);result=body["result"]
        if not saved or saved[2]!=result.get("picture_manifest_receipt_id") or digest(saved[1])!=result.get("record_set_sha256") or saved[0]["counts"]!=result.get("counts"):raise ValueError("Linked Office picture source receipt differs")
        return
    if body.get("selected_skill")==WORKBOOK_NATIVE_DEFINITIONS and row["status"]=="RAW_RECOVERY_REVIEW_ONLY":
        from src.application.services.workbook_definition_review import _old_receipts
        current=_old_receipts(db,ident);result=body["result"]
        if not current or current[2]!=result.get("native_definition_receipt_id") or current[0]["record_set_sha256"]!=result.get("record_set_sha256") or current[0]["counts"]!=result.get("counts"):raise ValueError("Linked native workbook source recovery receipt differs.")
        return
    if body.get("selected_skill")==PDF_TAGGED_CELL and row["status"]=="RAW_RECOVERY_REVIEW_ONLY":
        from src.application.services.pdf_tagged_cell_text_review import verify_saved
        verify_saved(db,ident,body["result"])
        return
    if body.get("selected_skill")!=PDF_NATIVE_BUDGET or row["status"]!="RAW_RECOVERY_REVIEW_ONLY":return
    from src.application.services.pdfium_raw_text_review import validate_selected_native_page
    result=body["result"];n=row["page_no"];matches=[r for r in rows if r["receipt_id"]==result["raw_receipt_id"] and r["status"]=="EXACT_NATIVE_PAGE_BUDGET_RECOVERED" and r["page_no"]==n]
    if len(matches)!=1:raise ValueError("Exact linked native recovery receipt missing.")
    raw=matches[0]["payload"]["body"];rec=validate_selected_native_page(raw["capture"],ident["source_sha256"],n)
    prior=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(ident["file_version_id"],n)).fetchone()
    if not prior or json.loads(prior[0]).get("pdfium_raw_text_manifest")!=raw["prior_manifest"] or result["manifest_sha256"]!=rec["manifest"]["chunk_set_sha256"] or result["character_count"]!=len(rec["characters"]):raise ValueError("Exact linked native recovery manifest changed.")
    for line in result["lines"]:
        a,b=line["source_char_start"],line["source_char_end_exclusive"]
        if not 0<=a<b<=len(rec["characters"]) or "".join(c.get("text") or "" for c in rec["characters"][a:b])!=line["literal"]:raise ValueError("Selected native source span differs.")

def _select(llm,entry,ident,request):
    choices=entry["eligible_skills"]
    if not choices or llm is None or not hasattr(llm,"chat_json"):return None
    # Strict token only. Coordinates, literal values, paths and operations
    # remain deterministic and cannot be supplied or changed by the model.
    schema={"type":"object","properties":{"skill":{"type":"string","enum":choices+["CLARIFY"]},"source":{"type":"string","enum":["S1","NONE"]}},"required":["skill","source"],"additionalProperties":False}
    msg={"request":request,"eligible_source":{"name":Path(ident["source_path"]).name,"page":None if entry.get("scope_label") else entry["page"],"scope_label":entry.get("scope_label"),"gaps":entry["reasons"]},
         "skill_choices":{k:SKILLS[k]["description"] for k in choices},"authority":"RAW_SOURCE_REVIEW_ONLY"}
    try:result=llm.chat_json(system="Select an eligible approved raw source recovery skill or CLARIFY/NONE. Do not generate data, coordinates, facts or commands.",user=json.dumps(msg,ensure_ascii=False),schema=schema,enforce_transport_schema=True,task_type="universal",temperature=0,max_tokens=80)
    except Exception:return None
    if not isinstance(result,dict) or set(result)!={"skill","source"} or result.get("skill") not in choices or result.get("source")!="S1":return None
    return result["skill"]

_NOT_SELECTED=object()

def _recover(db,plan,archive,entry,llm,request,*,automatic=False,preselected=_NOT_SELECTED):
    ident=plan["source"];n=entry["page"]
    if not entry["eligible_skills"]:return {"status":entry["state"],"receipt_id":None}
    selected=_select(llm,entry,ident,request) if preselected is _NOT_SELECTED else preselected
    if not selected:
        from src.infra.services.managed_runtime import session
        active=session()
        unavailable=llm is None or (active is not None and not active.can_start_or_live())
        state="MODEL_UNAVAILABLE_HOLD" if unavailable else "MODEL_SELECTION_HELD"
        body={"entry":entry,"selected_skill":None,"result":None}
    else:
        from src.infra.services.document_reader_process import execute_document_review
        from src.engine.extractors.local_ocr import requested_languages
        try:
            from src.infra.services.managed_runtime import deterministic_phase
            with deterministic_phase():
                # Source identity and operation are fixed by approved registry.
                if selected==OFFICE_PICTURE_CUSTODY:
                    from src.application.services.office_picture_source_review import recover_custody
                    receipt,records,rid=recover_custody(db,ident,archive)
                    result={"status":"OFFICE_NATIVE_PICTURE_RECOVERY_REVIEW_ONLY","picture_manifest_receipt_id":rid,"record_set_sha256":digest(records),"counts":receipt["counts"],"source_status":receipt["status"],"can_govern_truth":False}
                    state="RAW_RECOVERY_REVIEW_ONLY"
                elif selected==WORKBOOK_NATIVE_DEFINITIONS:
                    from src.application.services.workbook_definition_review import read_current
                    capture=read_current(db,ident["file_version_id"])
                    result={"status":"NATIVE_WORKBOOK_DEFINITION_RECOVERY_REVIEW_ONLY","native_definition_receipt_id":capture["reinspection_receipt_id"],
                      "record_set_sha256":capture["receipt"]["record_set_sha256"],"counts":capture["receipt"]["counts"],"source_status":capture["receipt"]["status"],"can_govern_truth":False}
                    if not result["native_definition_receipt_id"]:raise ValueError("Expected legacy native definition recovery receipt absent")
                    state="RAW_RECOVERY_REVIEW_ONLY"
                elif selected==DGN_DIMENSION_MARKERS:
                    from src.application.services.dgn_dimension_source_review import recover
                    _,_,meta=_source(db,ident["file_version_id"])
                    result=recover(db,ident,archive,meta.get("native_ezdgn") or {})
                    state="RAW_RECOVERY_REVIEW_ONLY" if result["marker_count"] else "RAW_RECOVERY_HELD"
                elif selected==PDF_TAGGED_CELL:
                    from src.application.services.pdf_tagged_cell_text_review import recover
                    result=recover(db,ident,archive,n)
                    state="RAW_RECOVERY_REVIEW_ONLY"  # literal and explicit per-mark holds; no approval
                elif selected==PDF_NATIVE_BUDGET:
                    from src.application.services.pdfium_raw_text_review import recover_budgeted_native_page
                    raw=recover_budgeted_native_page(db,ident["file_version_id"],n,automatic_budget_limit=MAX_NATIVE_AUTO_BYTES if automatic else None)
                    if not raw.get("source_recovery_receipt_id"):raise ValueError("Exact original budget recovery receipt required.")
                    result={"status":"EXACT_NATIVE_PAGE_BUDGET_RECOVERED_REVIEW_ONLY","raw_receipt_id":raw["source_recovery_receipt_id"],
                            "manifest_sha256":raw["manifest"]["chunk_set_sha256"],"character_count":len(raw["characters"]),
                            "source_sha256":ident["source_sha256"],"page":n,"lines":[],"can_govern_truth":False}
                    # Display only unchanged exact literal native line spans. The
                    # complete positions/character sequence are in raw_receipt.
                    line=[];first=None
                    for c in raw["characters"]:
                        t=c.get("text") or ""
                        if t in ("\r","\n"):
                            if line:result["lines"].append({"literal":"".join(line),"source_char_start":first,"source_char_end_exclusive":c["char_index"],"authority":"SOURCE_REVIEW_ONLY"})
                            line=[];first=None
                        else:
                            if first is None:first=c["char_index"]
                            line.append(t)
                    if line:result["lines"].append({"literal":"".join(line),"source_char_start":first,"source_char_end_exclusive":len(raw["characters"]),"authority":"SOURCE_REVIEW_ONLY"})
                    state="RAW_RECOVERY_REVIEW_ONLY"
                elif selected==PDF_EMBEDDED_FONT:
                    from src.application.services.pdf_authored_text_review import read_page,embedded_cmap_candidates
                    original=read_page(db,ident["file_version_id"],n)
                    stored=embedded_cmap_candidates(original)
                    fresh,_,_=execute_document_review(archive,ident["source_sha256"],{"kind":SKILLS[selected]["operation"],"page":n},timeout=45)
                    if fresh["candidate"]!=stored or fresh["operand_chunk_sha256"]!=original["manifest"]["chunk_set_sha256"]:
                        raise ValueError("Exact authored font and operand candidate receipt differs from original.")
                    # Only complete singleton option spans can be displayed as
                    # candidate strings; ambiguous or unmapped alternatives remain.
                    spans=[{"literal":"".join(q[0] for q in row["glyph_unicode_options"]),"source_occurrence":{"scope":row["scope"],"operation_index":row["operation_index"],"operand_path":row["operand_path"]},"authority":"SOURCE_REVIEW_ONLY"} for row in stored["rows"] if row["glyph_unicode_options"] and all(len(q)==1 for q in row["glyph_unicode_options"])]
                    result={"status":"EMBEDDED_FONT_CANDIDATES_REVIEW_ONLY","lines":spans,"candidate":stored,"operand_chunk_sha256":fresh["operand_chunk_sha256"]}
                    state="RAW_RECOVERY_REVIEW_ONLY" if stored["unique_candidate_codes"] else "RAW_RECOVERY_HELD"
                else:
                    result,_,_=execute_document_review(archive,ident["source_sha256"],
                        {"kind":SKILLS[selected]["operation"],"page":n,"language":requested_languages()},timeout=45)
                    state="RAW_RECOVERY_REVIEW_ONLY" if result.get("status")=="OCR_REVIEW_ONLY" and result.get("lines") else "RAW_RECOVERY_HELD"
                body={"entry":entry,"selected_skill":selected,"result":result}
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
            state="AUTOMATIC_NATIVE_STORAGE_LIMIT_HOLD" if str(exc)=="AUTOMATIC_NATIVE_STORAGE_LIMIT_HOLD" else "RAW_RECOVERY_HELD";body={"entry":entry,"selected_skill":selected,"result":None,"reason":str(exc)[:300]}
    # Recheck exact persisted page/raw input before publishing source evidence.
    current,_=assess(db,ident["file_version_id"],n)
    if current["source"]!=ident or current["entries"]!=[entry]:raise ValueError("Raw source record changed during recovery.")
    prior={r["receipt_id"] for r in _rows(db,ident)}
    try:
        rid=_append(db,plan,"DISPOSITION",state,n,body,entry["input_sha256"],native_budget_limit=MAX_NATIVE_AUTO_BYTES if automatic and selected in NATIVE_CONTINUATION_SKILLS and state=="RAW_RECOVERY_REVIEW_ONLY" else None)
    except ValueError as exc:
        if str(exc)!="AUTOMATIC_NATIVE_STORAGE_LIMIT_HOLD":raise
        state="AUTOMATIC_NATIVE_STORAGE_LIMIT_HOLD";body={"entry":entry,"selected_skill":selected,"result":None,"reason":str(exc)}
        rid=_append(db,plan,"DISPOSITION",state,n,body,entry["input_sha256"])
    return {"status":state,"receipt_id":rid,"new_receipt":rid not in prior,"entry":entry,"result":body.get("result"),"selected_skill":selected,"can_govern_truth":False}

def _current_plan_dispositions(plan,rows):
    inputs={e["page"]:e["input_sha256"] for e in plan["entries"]}
    return {r["page_no"]:r for r in rows if r["kind"]=="DISPOSITION" and inputs.get(r["page_no"])==r["input_sha256"]}

def pending_native_continuation(db,vid):
    """Existing intake/resume checkpoint only; no source opening or model call."""
    a=db.execute("""SELECT status FROM source_recovery_receipts WHERE file_version_id=? AND kind='ASSESSMENT'
        AND extraction_run_id=(SELECT run_id FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1)
        ORDER BY rowid DESC LIMIT 1""",(vid,vid)).fetchone()
    if not a or a[0]!="PENDING_APPROVED_RECOVERY":return False
    ident,_,_=_source(db,vid);rows=_rows(db,ident)
    prior=[r for r in rows if r["kind"]=="ASSESSMENT"]
    if not prior or prior[-1]["status"]!="PENDING_APPROVED_RECOVERY":return False
    entries=prior[-1]["payload"]["body"]["entries"];done=_current_plan_dispositions({"entries":entries},rows)
    return any(bool(NATIVE_CONTINUATION_SKILLS.intersection(e["eligible_skills"])) and (e["page"] not in done or done[e["page"]]["status"] in (PENDING_NATIVE,"MODEL_UNAVAILABLE_HOLD")) for e in entries)

def automatic_recovery(db,vid,llm,*,cancel=None,continue_native=False):
    plan,archive=assess(db,vid)
    existing=_rows(db,plan["source"])
    prior_assessments=[r for r in existing if r["kind"]=="ASSESSMENT"]
    current_done=_current_plan_dispositions(plan,existing)
    unfinished=any(e["eligible_skills"] and (e["page"] not in current_done or current_done[e["page"]]["status"] in (PENDING_NATIVE,"MODEL_UNAVAILABLE_HOLD")) for e in plan["entries"])
    changed=(not prior_assessments or prior_assessments[-1]["payload"]["assessment_sha256"]!=plan["assessment_sha256"] or prior_assessments[-1]["payload"]["body"].get("capability_contract")!=plan["capability_contract"])
    transition=bool(unfinished and prior_assessments and ((llm is not None and prior_assessments[-1]["status"]=="MODEL_UNAVAILABLE_HOLD") or (llm is None and prior_assessments[-1]["status"]=="PENDING_APPROVED_RECOVERY")))
    if changed or transition:record_intake_assessment(db,vid,llm is not None)
    latest=[r for r in _rows(db,plan["source"]) if r["kind"]=="ASSESSMENT"]
    if latest and latest[-1]["status"]=="SOURCE_CUSTODY_MISMATCH_HOLD":raise ValueError("Source custody mismatch; raw recovery and fact construction held.")
    done=_current_plan_dispositions(plan,existing)
    out=[];attempts=0
    native_pages={e["page"] for e in plan["entries"] if bool(NATIVE_CONTINUATION_SKILLS.intersection(e["eligible_skills"]))}
    storage_held=any(r["status"]=="AUTOMATIC_NATIVE_STORAGE_LIMIT_HOLD" for n,r in done.items() if n in native_pages)
    native_attempted=sum(1 for n,r in done.items() if n in native_pages and r["status"] not in (PENDING_NATIVE,"MODEL_UNAVAILABLE_HOLD","AUTOMATIC_NATIVE_SOURCE_PAGE_LIMIT_HOLD","AUTOMATIC_BUDGET_HOLD"))
    def disposition(entry,state,reason):
        prior=done.get(entry["page"])
        if prior and prior["status"]==state:return
        rid=_append(db,plan,"DISPOSITION",state,entry["page"],{"entry":entry,"reason":reason},entry["input_sha256"])
        out.append({"status":state,"receipt_id":rid})
    ordered=sorted(plan["entries"],key=lambda e:not NATIVE_CONTINUATION_SKILLS.intersection(e["eligible_skills"]))
    # Existing bounded batch: finish token-only selections while the model
    # is resident, then release it before native protected readers. Never
    # add eligible pages, infer literal content, or repeat terminal decisions.
    from src.infra.services.managed_runtime import session
    preselected={}
    if session() is not None and llm is not None:
        native_count=native_attempted
        for candidate in ordered:
            n=candidate["page"];native=n in native_pages
            if not candidate["eligible_skills"]:continue
            if n in done and done[n]["status"] not in ("MODEL_UNAVAILABLE_HOLD",PENDING_NATIVE):continue
            if continue_native and native_pages and not native:continue
            if continue_native and native and (storage_held or native_count>=MAX_NATIVE_AUTO_SOURCE_PAGES):continue
            if len(preselected)>=MAX_AUTO_PAGES:break
            if cancel is not None and cancel.is_set():
                from src.infra.adapters.cancellation import CancellationError
                raise CancellationError("Source recovery cancelled before bounded selection.")
            preselected[n]=_select(llm,candidate,plan["source"],"Recover explicit literal source gaps during project intake.")
            if native:native_count+=1
    for entry in ordered:
        if not entry["eligible_skills"]:continue
        n=entry["page"];native=n in native_pages
        if n in done and done[n]["status"] not in ("MODEL_UNAVAILABLE_HOLD",PENDING_NATIVE):continue
        if cancel is not None and cancel.is_set():
            from src.infra.adapters.cancellation import CancellationError
            raise CancellationError("Source recovery cancelled before next page.")
        if continue_native and native_pages and not native:
            disposition(entry,"AUTOMATIC_BUDGET_HOLD","Optional visual-only source scope held; automatic lane reserved for exact native recovery.");continue
        if continue_native and native and llm is None:
            disposition(entry,"MODEL_UNAVAILABLE_HOLD","Configured local model unavailable; exact source remains held.");continue
        if continue_native and native and storage_held:
            disposition(entry,"AUTOMATIC_NATIVE_STORAGE_LIMIT_HOLD","Per-source exact native recovery storage limit reached.");continue
        if continue_native and native and native_attempted>=MAX_NATIVE_AUTO_SOURCE_PAGES:
            disposition(entry,"AUTOMATIC_NATIVE_SOURCE_PAGE_LIMIT_HOLD","Per-source native recovery page attempt limit reached.");continue
        if attempts>=MAX_AUTO_PAGES:
            if continue_native and native:
                disposition(entry,PENDING_NATIVE,"Exact native source remains pending for next bounded existing job.")
            else:
                disposition(entry,"AUTOMATIC_BUDGET_HOLD","Select this page on demand; automatic source budget.")
        else:
            out.append(_recover(db,plan,archive,entry,llm,"Recover explicit literal source gaps during project intake.",automatic=True,preselected=preselected.get(n,_NOT_SELECTED)));attempts+=1
            if out[-1]["status"]=="AUTOMATIC_NATIVE_STORAGE_LIMIT_HOLD":storage_held=True
            if native:native_attempted+=1
    active=session()
    if llm is not None and active is not None and not active.can_start_or_live():
        # Runtime failure is not a model rejection. Complete unavailable
        # dispositions once, retaining any successful raw recovery.
        held=automatic_recovery(db,vid,None,cancel=cancel,continue_native=continue_native)
        return held|{"new_dispositions":[{"status":r["status"],"receipt_id":r["receipt_id"]} for r in out]+held["new_dispositions"]}
    pending=continue_native and pending_native_continuation(db,vid)
    result={"status":"SOURCE_RECOVERY_PENDING_CONTINUATION","raw_recovery_governs_facts":False} if pending else fact_stage(db,vid)
    return result|{"pending_native_continuation":bool(pending),"new_dispositions":[{"status":r["status"],"receipt_id":r["receipt_id"]} for r in out]}

def query_recovery(db,vid,page,llm,request):
    """Same current source checker, on-demand actual archive reinspection."""
    plan,archive=assess(db,vid,page)
    entry=plan["entries"][0]
    full,_=assess(db,vid)
    prior_assessments=[r for r in _rows(db,plan["source"]) if r["kind"]=="ASSESSMENT"]
    if not prior_assessments or prior_assessments[-1]["payload"]["assessment_sha256"]!=full["assessment_sha256"] or prior_assessments[-1]["payload"]["body"].get("capability_contract")!=full["capability_contract"]:
        record_intake_assessment(db,vid,False,query_scoped=True)
    latest=[r for r in _rows(db,plan["source"]) if r["kind"]=="ASSESSMENT"]
    if latest and latest[-1]["status"]=="SOURCE_CUSTODY_MISMATCH_HOLD":raise ValueError("Source custody mismatch; raw recovery held.")
    if OFFICE_PICTURE_CUSTODY in entry["eligible_skills"] or WORKBOOK_NATIVE_DEFINITIONS in entry["eligible_skills"] or PDF_NATIVE_BUDGET in entry["eligible_skills"]:
        rows=_rows(db,plan["source"]);done=_current_plan_dispositions(plan,rows).get(entry["page"])
        if done and done["status"]=="RAW_RECOVERY_REVIEW_ONLY":
            body=done["payload"]["body"];selected=body.get("selected_skill")
            _verify_budget_link(db,plan["source"],done,rows)
            reusable=selected in (OFFICE_PICTURE_CUSTODY,WORKBOOK_NATIVE_DEFINITIONS)
            if selected==PDF_NATIVE_BUDGET:
                from src.engine.extractors.pdfium_text_evidence import mode_evidence
                raw=next(r for r in rows if r["receipt_id"]==body["result"]["raw_receipt_id"])
                reusable=mode_evidence(raw["payload"]["body"]["capture"]["manifest"])["status"]=="RENDER_COMMAND_SCOPE_CAPTURED"
            if reusable:return {"status":done["status"],"receipt_id":done["receipt_id"],"new_receipt":False,"entry":entry,"result":body.get("result"),"selected_skill":selected,"can_govern_truth":False}
    if not entry["eligible_skills"]:
        # No missing-text inference from absent search hits. Exact original
        # hash was rechecked; callers may use existing native source readers.
        return {"status":entry["state"],"receipt_id":None,"entry":entry,"can_govern_truth":False}
    return _recover(db,plan,archive,entry,llm,request)

def read_current_receipt(db,vid,receipt_id):
    ident,_,_=_source(db,vid)
    match=[r for r in _rows(db,ident) if r["receipt_id"]==receipt_id and r["kind"]=="DISPOSITION"]
    if len(match)!=1:raise ValueError("Current source recovery receipt unavailable.")
    row=match[0];plan,_=assess(db,vid,row["page_no"])
    if plan["entries"][0]["input_sha256"]!=row["input_sha256"]:
        raise ValueError("Stored source recovery no longer matches current raw input.")
    _verify_budget_link(db,ident,row,_rows(db,ident))
    return row

def queue_current_fact_builder(db,manager,vid):
    """One current source-bound fact job only after terminal raw disposition."""
    if manager is None:return False
    from src.application.services.project_readiness import expected_fact_builder
    from src.application.jobs.build_facts_job import BuildFactsJob
    import uuid
    ident,_,meta=_source(db,vid);stage=fact_stage(db,vid)
    if stage.get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED":return False
    builder=expected_fact_builder(ident["source_path"],meta)
    if not builder:return False
    run=ident["extraction_run_id"]
    kinds={builder} if builder!="document" else {"document","source_assertion"}
    required=set(stage["receipt_ids"])
    for status,payload,result in db.execute("""SELECT status,payload_json,CASE WHEN length(CAST(result_json AS BLOB))<=8388608 THEN result_json END FROM job_queue WHERE project_id=? AND type_name='BUILD_FACTS' ORDER BY rowid DESC""",(db.project_id,)):
        try:
            p=json.loads(payload or "{}")
            if p.get("snapshot_id")!=vid or p.get("builder_type") not in kinds or p.get("source_run_id") not in (None,run):continue
            if status in ("PENDING","RUNNING","DEFERRED"):return False
            if status!="COMPLETED":continue
            r=json.loads(result or "{}");prior=r.get("source_recovery_stage") or {}
            if prior.get("status")=="SOURCE_RECOVERY_DISPOSITION_RECORDED" and required<=set(prior.get("receipt_ids") or []) and (r.get("fact_stage_binding") or {}).get("extraction_run_id",run)==run:return False
        except (ValueError,TypeError):continue
    manager.submit(BuildFactsJob(job_id="recover_build_"+uuid.uuid4().hex[:8],project_id=db.project_id,builder_type=builder,snapshot_id=vid,source_run_id=run))
    return True

def queue_affected_native_rebuild(controller,vid):
    db=controller.db
    if getattr(controller,"active_project_id",None)!=db.project_id:return False
    try:return queue_current_fact_builder(db,getattr(controller,"job_manager",None),vid)
    except (ValueError,OSError,RuntimeError,TypeError,KeyError):return False

def prepare_legacy_workbook_recovery(db,manager,vid,doc_id):
    """Current original source-only requalification on ordinary project open."""
    ident,_,meta=_source(db,vid)
    if ident["file_ext"] not in (".xlsx",".xlsm",".docx",".pptx"):return {"handled":False}
    legacy_workbook=ident["file_ext"] in (".xlsx",".xlsm") and not meta.get("workbook_native_definitions")
    if not legacy_workbook and meta.get("office_picture_source"):return {"handled":False}
    plan,_=assess(db,vid);entries=[e for e in plan["entries"] if e["eligible_skills"]]
    rows=_rows(db,ident);done=_current_plan_dispositions(plan,rows)
    if not entries:
        if legacy_workbook:record_intake_assessment(db,vid,False)
        return {"handled":legacy_workbook,"pending":False,"queued":False}
    ready=bool(getattr(manager,"can_schedule_source_recovery",getattr(manager,"is_model_ready",lambda:False))())
    running=db.execute("""SELECT 1 FROM job_queue WHERE project_id=? AND type_name='ANALYZE_DOC' AND status='RUNNING'
        AND json_extract(payload_json,'$.file_version_id')=? LIMIT 1""",(db.project_id,vid)).fetchone()
    if running:return {"handled":True,"pending":True,"queued":False}
    terminal=all(e["page"] in done and done[e["page"]]["status"] not in (PENDING_NATIVE,"MODEL_UNAVAILABLE_HOLD") for e in entries)
    if terminal:
        # Whole exact packet may already have been recovered by normal chat.
        # Only stale dependent fact stage gets queued; no source reinspection.
        return {"handled":True,"pending":False,"queued":queue_current_fact_builder(db,manager,vid)}
    if not ready:
        automatic_recovery(db,vid,None,continue_native=True)
        return {"handled":True,"pending":False,"queued":queue_current_fact_builder(db,manager,vid)}
    record_intake_assessment(db,vid,True)
    active=db.execute("""SELECT 1 FROM job_queue WHERE project_id=? AND type_name='ANALYZE_DOC' AND status IN ('PENDING','RUNNING','DEFERRED') AND json_extract(payload_json,'$.file_version_id')=? LIMIT 1""",(db.project_id,vid)).fetchone()
    if active and getattr(manager,"managed_recovery_mode",lambda:False)():
        manager.queue.qualify_pending_source_recovery(db.project_id,vid)
    if not active:
        import uuid
        from src.application.jobs.analyze_doc_job import AnalyzeDocJob
        manager.submit(AnalyzeDocJob("recover_workbook_"+uuid.uuid4().hex[:8],db.project_id,doc_id,file_version_id=vid,source_recovery_only=True))
    return {"handled":True,"pending":True,"queued":not bool(active)}

# Explicit normal-chat reinspection is a different disposition from an
# automatically detected missing field. The approved reader must recapture
# the original and verify its existing records; a search miss is not a gap.
NATIVE_LITERAL_REINSPECTION="NATIVE_LITERAL_REINSPECTION"
SKILLS[NATIVE_LITERAL_REINSPECTION]={"description":"Reopen the exact selected native original, verify its persisted logical source records and return exact literal topic occurrences with native locations. No fact, scope or engineering interpretation.","operation":"logical_source_review"}

def _native_reinspection_input(db,vid,topic):
    from src.application.services.logical_source_review import ROUTES,_receipt_fingerprint
    from src.application.services.source_quantity_observations import _source as logical_source
    ident,archive,_=_source(db,vid)
    row,_=logical_source(db,vid);route=ROUTES.get(ident["file_ext"])
    if not route:raise ValueError("No approved native literal reinspection for this format.")
    if row["run_id"]!=ident["extraction_run_id"]:raise ValueError("Current extraction changed.")
    fp=_receipt_fingerprint(db,row,route)
    if fp is None:raise ValueError("Native source receipt exceeds bounded reinspection; narrow source in File Inspector.")
    entry={"page":0,"state":"EXPLICIT_ENGINEER_NATIVE_REINSPECTION","reasons":["EXACT_ORIGINAL_REINSPECTION_REQUESTED_NOT_A_COVERAGE_GAP"],
           "eligible_skills":[NATIVE_LITERAL_REINSPECTION],"topic":topic,"native_input_sha256":fp[0]}
    entry["input_sha256"]=digest([ident,entry])
    return {"schema":VERSION,"source":ident,"entries":[entry],"assessment_sha256":digest([ident,[entry]]),"can_govern_truth":False},entry

def query_native_reinspection(db,vid,topic,llm,request):
    from src.application.services.logical_source_review import candidates,logical_review_snapshot
    if not isinstance(topic,str) or not 2<=len(topic)<=100:raise ValueError("Choose one short literal source phrase.")
    plan,entry=_native_reinspection_input(db,vid,topic)
    full,_=assess(db,vid);prior=[r for r in _rows(db,full["source"]) if r["kind"]=="ASSESSMENT"]
    if not prior or prior[-1]["payload"]["body"].get("capability_contract")!=full["capability_contract"]:
        stage=record_intake_assessment(db,vid,False,query_scoped=True)
        if stage["status"]=="SOURCE_CUSTODY_MISMATCH_HOLD":raise ValueError("Current source capability receipt mismatch; refresh and verify source first.")
    elif prior[-1]["status"]=="SOURCE_CUSTODY_MISMATCH_HOLD":raise ValueError("Current source capability receipt mismatch; refresh and verify source first.")
    selected=_select(llm,entry,plan["source"],request)
    records=[];reason=None;limited=False
    if not selected:
        from src.infra.services.managed_runtime import session
        active=session()
        unavailable=llm is None or (active is not None and not active.can_start_or_live())
        state="MODEL_UNAVAILABLE_HOLD" if unavailable else "MODEL_SELECTION_HELD"
    else:
        try:
            with logical_review_snapshot():
                _,records,limited=candidates(db,vid,topic)
            state="EXACT_NATIVE_LITERAL_REINSPECTED" if records and not limited else "NATIVE_REINSPECTION_SCOPE_HELD" if limited else "NO_LITERAL_MATCH_NOT_ABSENCE"
        except (ValueError,OSError,RuntimeError,TypeError,KeyError,ImportError) as exc:
            state="NATIVE_REINSPECTION_HELD";reason=str(exc)[:300]
    current,current_entry=_native_reinspection_input(db,vid,topic)
    if plan!=current or entry!=current_entry:raise ValueError("Native source records changed during reinspection.")
    body={"entry":entry,"selected_skill":selected,"records":records,"scope_limited":limited,"reason":reason,
          "no_extraction_coverage_certification":True}
    rid=_append(db,plan,"DISPOSITION",state,0,body,entry["input_sha256"])
    return {"receipt_id":rid,"status":state,"selected_skill":selected,"can_govern_truth":False}

def read_native_reinspection(db,vid,receipt_id):
    ident,_,_=_source(db,vid)
    matches=[r for r in _rows(db,ident) if r["receipt_id"]==receipt_id and r["kind"]=="DISPOSITION" and r["payload"]["body"].get("entry",{}).get("state")=="EXPLICIT_ENGINEER_NATIVE_REINSPECTION"]
    if len(matches)!=1:raise ValueError("Current native source reinspection receipt unavailable.")
    rr=matches[0];entry=rr["payload"]["body"]["entry"]
    plan,now=_native_reinspection_input(db,vid,entry["topic"])
    if now!=entry or rr["input_sha256"]!=now["input_sha256"] or rr["payload"]["assessment_sha256"]!=plan["assessment_sha256"]:
        raise ValueError("Stored native reinspection no longer matches original and raw record identity.")
    return rr


def read_current_coverage(db,vid):
    """Version-bound stored assessment for engineer review; not independent accuracy."""
    ident,_,meta=_source(db,vid)
    prior=[r for r in _rows(db,ident) if r["kind"]=="ASSESSMENT"]
    if not prior:return {"status":"SOURCE_CAPABILITY_ASSESSMENT_NOT_RECORDED","can_govern_truth":False}
    contract=prior[-1]["payload"]["body"].get("capability_contract")
    if not contract:return {"status":"OLDER_ASSESSMENT_CAPABILITY_CONTRACT_NOT_RECORDED","can_govern_truth":False}
    if contract["source"]!=ident or contract["contract_sha256"]!=digest({k:v for k,v in contract.items() if k!="contract_sha256"}):
        raise ValueError("Stored capability contract identity differs.")
    live,_=assess(db,vid)
    return {"status":prior[-1]["status"],"receipt_id":prior[-1]["receipt_id"],"capability_contract":contract,"current_capability_contract":live["capability_contract"],"recovery_routing":live["recovery_routing"],"can_govern_truth":False}

# Explicit optional review of image-source OCR, separate from base extraction
# and from automatic recovery/fact disposition. Frozen product remains held.
INDEPENDENT_RASTER_REVIEW="INDEPENDENT_RASTER_OCR_REVIEW"
SKILLS[INDEPENDENT_RASTER_REVIEW]={"description":"Review exact source frame with existing pinned independent OCR; all observations remain unverified source candidates, no completeness or engineering authority.","operation":"raster_independent_ocr"}

def _independent_raster_input(db,vid,page):
    from src.workers.document_review_operations import RASTER_EXTENSIONS,MAX_RASTER_PIXELS
    ident,archive,_=_source(db,vid)
    if ident["file_ext"] not in RASTER_EXTENSIONS or type(page) is not int or not 1<=page<=4096:raise ValueError("Select one exact current raster source frame.")
    row=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page)).fetchone()
    if not row:raise ValueError("Selected raster source frame unavailable.")
    m=json.loads(row[0]);raw=m.get("raster_source_receipt") or {};canvas=m.get("ocr_canvas_receipt")
    size=raw.get("authored_size_px")
    if (m.get("source_type")!="image" or raw.get("frame")!=page or raw.get("status")!="DECODED_SOURCE_COORDINATE_RECEIPT" or
        not isinstance(size,list) or len(size)!=2 or any(type(n) is not int or n<=0 for n in size) or size[0]*size[1]>MAX_RASTER_PIXELS):
        raise ValueError("Exact persisted bounded raster source coordinate receipt unavailable.")
    entry={"page":page,"state":"EXPLICIT_ENGINEER_INDEPENDENT_OCR_REVIEW","reasons":["SOURCE_REVIEW_REQUESTED_NOT_AUTHORITY"],
           "eligible_skills":[INDEPENDENT_RASTER_REVIEW],"primary_metadata_sha256":hashlib.sha256(row[0].encode()).hexdigest(),"raster_source_receipt":raw,"ocr_canvas_receipt":canvas}
    entry["input_sha256"]=digest([ident,entry])
    return {"schema":VERSION,"source":ident,"entries":[entry],"assessment_sha256":digest([ident,[entry]]),"can_govern_truth":False},entry,archive

def query_independent_raster_review(db,vid,page):
    import sys
    if getattr(sys,"frozen",False):raise ValueError("Independent OCR installed runtime/redistribution not qualified; retain primary review.")
    from src.infra.services.document_reader_process import execute_document_review
    plan,entry,archive=_independent_raster_input(db,vid,page);ident=plan["source"]
    prior=[r for r in _rows(db,ident) if r["kind"]=="DISPOSITION" and r["input_sha256"]==entry["input_sha256"] and r["status"] in ("INDEPENDENT_OCR_CANDIDATES_REVIEW_ONLY","INDEPENDENT_OCR_ABSTAINED_REVIEW_ONLY")]
    if prior:return prior[-1]
    result=None
    try:
        result,_,_=execute_document_review(archive,ident["source_sha256"],{"kind":"raster_independent_ocr","page":page},suffix=ident["file_ext"],timeout=60)
        if result["raster_source_receipt"]!=entry["raster_source_receipt"] or result["ocr_canvas_receipt"]!=entry["ocr_canvas_receipt"]:raise ValueError("Original source frame/canvas differs from primary receipt.")
        raw=entry["raster_source_receipt"];canvas=entry["ocr_canvas_receipt"]
        expected=canvas.get("rgb_pixel_sha256") if canvas else raw.get("decoded_pixel_sha256") if raw.get("decoded_mode")=="RGB" else None
        if expected is not None and result["review_rgb_sha256"]!=expected:raise ValueError("Independent OCR exact source pixels differ.")
        state="INDEPENDENT_OCR_CANDIDATES_REVIEW_ONLY" if result["candidate"]["status"]=="UNVERIFIED" else "INDEPENDENT_OCR_ABSTAINED_REVIEW_ONLY"
        body={"entry":entry,"result":result,"selected_skill":INDEPENDENT_RASTER_REVIEW,"no_extraction_coverage_certification":True}
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ImportError) as exc:
        state="INDEPENDENT_OCR_REVIEW_HELD"
        body={"entry":entry,"result":None,"selected_skill":INDEPENDENT_RASTER_REVIEW,"reason":str(exc)[:300],"no_extraction_coverage_certification":True}
    current,now,_=_independent_raster_input(db,vid,page)
    if current!=plan or now!=entry:raise ValueError("Source record changed during independent review.")
    rid=_append(db,plan,"DISPOSITION",state,page,body,entry["input_sha256"])
    return read_independent_raster_review(db,vid,rid)

def read_independent_raster_review(db,vid,rid):
    ident,_,_=_source(db,vid)
    matches=[r for r in _rows(db,ident) if r["receipt_id"]==rid and r["kind"]=="DISPOSITION" and r["payload"]["body"].get("selected_skill")==INDEPENDENT_RASTER_REVIEW]
    if len(matches)!=1:raise ValueError("Current independent OCR review unavailable.")
    rr=matches[0];plan,entry,_=_independent_raster_input(db,vid,rr["page_no"])
    if rr["input_sha256"]!=entry["input_sha256"] or rr["payload"]["assessment_sha256"]!=plan["assessment_sha256"] or rr["payload"]["body"]["entry"]!=entry:raise ValueError("Original primary raster source evidence changed.")
    return rr
