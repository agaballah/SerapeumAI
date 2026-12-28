"""Native MSPDI source-qualified schedule candidates in the existing ScheduleBuilder.

No conversion from MPP, inferred activity equivalence, computed float, effective
calendar, critical path, delay or governing methodology. Raw XML remains separate.
"""
from collections import Counter
import hashlib,json,re,tempfile,shutil
from pathlib import Path
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.engine.extractors.pdfium_vector_evidence import canonical

METHOD="schedule_builder.native_mspdi_source.v1"
FACT_TYPES={"project":"project.observation.mspdi_project","task":"project.observation.mspdi_task","relation":"project.observation.mspdi_relation","calendar":"project.observation.mspdi_calendar"}
MAX_RECORDS=10000
MAX_BYTES=64*1024*1024

def digest(x):return hashlib.sha256(canonical(x).encode("utf-8")).hexdigest()
def reader_rows(records):
    return [{"ordinal":r["data"]["ordinal"],"record_kind":r["data"]["record_kind"],"source_uid":r["data"]["source_uid"],
             "source_kind":r["data"]["source_kind"],"raw":r["data"]["raw"]} for r in records if r["type"]=="mspdi_record"]
def read_rows(db,vid,run):
    count,bytes_=db.execute("""SELECT COUNT(*),COALESCE(SUM(length(CAST(raw_json AS BLOB))),0) FROM mspdi_records
       WHERE file_version_id=? AND run_id=?""",(vid,run)).fetchone()
    if count>MAX_RECORDS or bytes_>MAX_BYTES:raise ValueError("MSPDI_SOURCE_FACT_RECORD_BUDGET_HOLD")
    rows=[{"ordinal":r[0],"record_kind":r[1],"source_uid":r[2],"source_kind":r[3],"raw":json.loads(r[4])}
          for r in db.execute("SELECT ordinal,record_kind,source_uid,source_kind,raw_json FROM mspdi_records WHERE file_version_id=? AND run_id=? ORDER BY ordinal",(vid,run))]
    if not rows or any(r["ordinal"]!=i or r["source_kind"]!="MSPDI_SOURCE" or not isinstance(r["raw"],dict) for i,r in enumerate(rows)):raise ValueError("MSPDI_NATIVE_RECORD_IDENTITY_HOLD")
    return rows
def candidate_projection(rows):
    counts=Counter(r["record_kind"] for r in rows);tasks=set();calendars=set();entries=[];task_index=0;cal_index=0;relation_index=0;current_uid=None
    if counts["project"]!=1 or not counts["task"]:raise ValueError("MSPDI_PROJECT_OR_TASK_IDENTITY_HOLD")
    for r in rows:
        k=r["record_kind"];u=r["source_uid"];v=r["raw"];o=r["ordinal"]
        if k=="project":
            loc="/m:Project";raw_fields=v["fields"]
            if not (raw_fields.get("GUID") or raw_fields.get("Name") or raw_fields.get("Title")):raise ValueError("MSPDI_PROJECT_IDENTITY_UNSPECIFIED_HOLD")
        elif k=="task":
            task_index+=1;relation_index=0;current_uid=u
            if not u or u in tasks or v["raw_fields"].get("UID")!=u:raise ValueError("MSPDI_DUPLICATE_OR_MISSING_TASK_UID_HOLD")
            tasks.add(u);loc=f"/m:Project/m:Tasks/m:Task[{task_index}]";raw_fields=v["raw_fields"]
        elif k=="relation":
            relation_index+=1
            if u!=current_uid or v["successor_uid"]!=u:raise ValueError("MSPDI_RELATION_SOURCE_PARENT_HOLD")
            loc=f"/m:Project/m:Tasks/m:Task[{task_index}]/m:PredecessorLink[{relation_index}]";raw_fields=v["raw_fields"]
        elif k=="calendar":
            cal_index+=1;raw_fields=v["fields"]
            if not u or u in calendars or raw_fields.get("UID")!=u:raise ValueError("MSPDI_DUPLICATE_OR_MISSING_CALENDAR_UID_HOLD")
            calendars.add(u);loc=f"/m:Project/m:Calendars/m:Calendar[{cal_index}]"
        elif k in ("raw_xml_root","raw_xml_section"):continue
        else:raise ValueError("MSPDI_UNKNOWN_NATIVE_RECORD_KIND_HOLD")
        if not isinstance(raw_fields,dict) or any(not isinstance(x,str) or not isinstance(y,str) for x,y in raw_fields.items()):raise ValueError("MSPDI_LITERAL_FIELDS_HOLD")
        data={"source_kind":"MSPDI_SOURCE","record_kind":k,"source_uid":u,"source_ordinal":o,"xml_locator":loc,
              "authored_fields":raw_fields,"typed_record_sha256":digest(r),"authority":"AUTHORED_SOURCE_OBSERVATION_ONLY"}
        if k=="calendar":
            data.update(authored_weekdays=v["weekdays"],authored_calendar_subtree_sha256=hashlib.sha256(v["raw_xml"].encode()).hexdigest(),
                        effective_calendar="NOT_ESTABLISHED",source_subtree="RETAINED_IN_NATIVE_SOURCE_RECORD")
        if k=="task":
            data.update(float_status="AUTHORED_SOURCE_ONLY" if "TotalSlack" in raw_fields and raw_fields["TotalSlack"]!="" else "NOT_RECORDED",
                        critical_indicator_status="AUTHORED_FLAG_ONLY" if raw_fields.get("Critical") not in (None,"") else "AUTHORED_EMPTY_FIELD" if "Critical" in raw_fields else "NOT_RECORDED",effective_calendar="NOT_ESTABLISHED")
        if k=="relation":data.update(successor_uid=u,predecessor_uid=raw_fields.get("PredecessorUID"),lag_basis="RAW_AUTHORED_FORMAT_ONLY")
        entries.append((r,data))
    for r,data in entries:
        if data["record_kind"]=="relation":
            raw_fields=data["authored_fields"];pred=data.get("predecessor_uid")
            data["endpoint_state"]="SOURCE_UID_OCCURRENCE_PRESENT_REVIEW_ONLY" if pred in tasks and raw_fields.get("CrossProject") in (None,"","0") else "UNRESOLVED_OR_EXTERNAL_REFERENCE_HOLD"
    return entries,counts
def facts_for(db,project_id,row,run,rows):
    vid=row["file_version_id"];entries,counts=candidate_projection(rows);facts=[];now=db._ts();scope=digest([row["source_path"],"MSPDI_SOURCE"])
    for r,data in entries:
        k=r["record_kind"];u=r["source_uid"];o=r["ordinal"]
        subject=scope+":"+k+":"+str(u)+(f":{o}" if k=="relation" else "")
        loc={"source_type":"mspdi","source_file":row["source_path"],"source_sha256":row["sha256"],"extraction_run_id":run,
             "record_kind":k,"native_uid":u,"source_ordinal":o,"xml_locator":data["xml_locator"],"typed_record_sha256":data["typed_record_sha256"],
             "row_id":str(o),"sheet_or_section":data["xml_locator"]}
        fid="fact_mspdi_source_"+digest([project_id,vid,run,o,data["typed_record_sha256"]])
        facts.append(Fact(fid,project_id,FACT_TYPES[k],"mspdi_source_record",subject,{"file_version_id":vid},{"source_kind":"MSPDI_SOURCE","authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},
                          ValueType.JSON,data,None,FactStatus.CANDIDATE,None,METHOD,[FactInput(vid,loc,"deterministic")],now,now))
    report={"status":"EXACT_MSPDI_NATIVE_SOURCE_CANDIDATES_REVIEW_ONLY","source_sha256":row["sha256"],"file_version_id":vid,"extraction_run_id":run,
            "typed_source_sha256":digest(rows),"candidate_fact_count":len(facts),"counts":{k:counts[k] for k in FACT_TYPES},"raw_only_counts":{k:n for k,n in counts.items() if k not in FACT_TYPES},
            "candidate_ids":[f.fact_id for f in facts],"can_govern_truth":False,"critical_path_computed":False}
    return facts,report
def build(db,pid,vid):
    from src.application.services.source_recovery import _source,fact_stage
    ident,archive,meta=_source(db,vid);run=ident["extraction_run_id"]
    if ident["project_id"]!=pid or ident["file_ext"]!=".xml" or meta.get("schedule_format")!="MSPDI" or meta.get("source_kind")!="MSPDI_SOURCE" or meta.get("schedule_status")!="REVIEW_ONLY" or meta.get("original_sha256")!=ident["source_sha256"]:
        raise ValueError("MSPDI_NATIVE_XML_ONLY_HOLD")
    stage=fact_stage(db,vid)
    if stage.get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED":raise ValueError("MSPDI_SOURCE_DISPOSITION_REQUIRED")
    rows=read_rows(db,vid,run);h=digest(rows);expected=meta.get("native_mspdi_records_sha256")
    diagnostics=meta.get("schedule_diagnostics") or {}
    actual_counts=Counter(r["record_kind"] for r in rows)
    head=next((r["raw"].get("fields",{}) for r in rows if r["record_kind"]=="project"),{})
    if not (head.get("GUID") or head.get("Name") or head.get("Title")):
        return [],{"status":"MSPDI_PROJECT_IDENTITY_UNSPECIFIED_HOLD","source_sha256":ident["source_sha256"],"file_version_id":vid,
                    "extraction_run_id":run,"typed_source_sha256":h,"candidate_fact_count":0,"source_stage":stage,
                    "can_govern_truth":False,"critical_path_computed":False}
    if diagnostics.get("missing_or_duplicate_task_uids")!=0 or any(diagnostics.get(k+"_count")!=actual_counts[k] for k in ("task","relation","calendar")):
        return [],{"status":"MSPDI_TYPED_IDENTITY_OR_COUNT_HOLD","source_sha256":ident["source_sha256"],"file_version_id":vid,
                    "extraction_run_id":run,"typed_source_sha256":h,"candidate_fact_count":0,"source_stage":stage,
                    "source_diagnostics":diagnostics,"can_govern_truth":False,"critical_path_computed":False}
    if expected is not None and expected!=h:raise ValueError("MSPDI_NATIVE_SOURCE_FINGERPRINT_HOLD")
    binding="PROTECTED_INTAKE_FINGERPRINT"
    if expected is None:
        # Exact prior source typed records revalidated once through same
        # protected worker. No new original extraction run / no raw writes.
        from src.infra.services.document_reader_process import execute_reader
        with tempfile.TemporaryDirectory(prefix="mspdi-source-fact-review-") as tmp:
            q=Path(tmp)/"original.xml";shutil.copyfile(archive,q)
            r=execute_reader("xml",q,{"doc_id":"mspdi-fact-readback","file_version_id":vid,"source_sha256":ident["source_sha256"],"run_id":run},include_appenders=False)
        if not r.success or r.metadata.get("source_kind")!="MSPDI_SOURCE" or reader_rows(r.records)!=rows:
            raise ValueError("MSPDI_LEGACY_PROTECTED_ORIGINAL_READBACK_MISMATCH_HOLD")
        binding="EXACT_PROTECTED_LEGACY_READBACK"
    row={"file_version_id":vid,"source_path":ident["source_path"],"sha256":ident["source_sha256"]}
    facts,report=facts_for(db,pid,row,run,rows);report.update(source_stage=stage,source_binding=binding)
    return facts,report
def verify_current_register(db,row,run,decoded):
    """Re-use exact decoded-vs-persisted source already verified by programme review."""
    vid=row["file_version_id"]
    # The existing revision review is allowed to inspect exact archived
    # historical native rows. Its old facts must not be read as current.
    if not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",
                      (db.project_id,row["source_path"],row["sha256"])).fetchone():
        return {"status":"HISTORICAL_NATIVE_MSPDI_SOURCE_FACTS_READ_ONLY","can_govern_truth":False}
    rec=db.execute("""SELECT result_json FROM job_queue WHERE project_id=? AND type_name='BUILD_FACTS' AND status='COMPLETED'
         AND json_extract(payload_json,'$.snapshot_id')=? AND json_extract(payload_json,'$.builder_type')='schedule'
         AND length(CAST(result_json AS BLOB))<=8388608 ORDER BY rowid DESC LIMIT 1""",(db.project_id,vid)).fetchone()
    if not rec:return {"status":"NATIVE_MSPDI_FACT_STAGE_NOT_YET_RECORDED","can_govern_truth":False}
    saved=json.loads(rec[0]);report=saved.get("native_mspdi_source_review")
    if not saved.get("native_mspdi_fact_stage_v1") or not isinstance(report,dict) or report.get("extraction_run_id")!=run:
        return {"status":"NATIVE_MSPDI_FACT_STAGE_NOT_YET_RECORDED","can_govern_truth":False}
    if report.get("status")!="EXACT_MSPDI_NATIVE_SOURCE_CANDIDATES_REVIEW_ONLY":
        return {"status":"NATIVE_MSPDI_FACT_REGISTER_HELD","can_govern_truth":False}
    rows=read_rows(db,vid,run)
    if [(r["record_kind"],r["source_uid"],r["raw"]) for r in rows]!=decoded:raise ValueError("MSPDI_TYPED_SOURCE_CHANGED_HOLD")
    expected,fresh=facts_for(db,db.project_id,row,run,rows)
    from src.application.services.source_recovery import fact_stage
    if report.get("source_binding") not in ("PROTECTED_INTAKE_FINGERPRINT","EXACT_PROTECTED_LEGACY_READBACK") or report.get("source_stage")!=fact_stage(db,vid):
        raise ValueError("MSPDI_SOURCE_FACT_DISPOSITION_CHANGED_HOLD")
    if {k:report.get(k) for k in fresh}!=fresh:raise ValueError("MSPDI_FACT_REGISTER_RECEIPT_CHANGED_HOLD")
    actual={r["fact_id"]:dict(r) for r in db.execute("""SELECT DISTINCT f.* FROM facts f JOIN fact_inputs i ON i.fact_id=f.fact_id WHERE f.project_id=? AND f.method_id=? AND f.status='CANDIDATE' AND i.file_version_id=?""",(db.project_id,METHOD,vid))}
    if set(actual)!={f.fact_id for f in expected}:raise ValueError("MSPDI_FACT_DENOMINATOR_CHANGED_HOLD")
    for f in expected:
        r=actual[f.fact_id];loc=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(f.fact_id,)).fetchall()
        if r["status"]!="CANDIDATE" or canonical(json.loads(r["value_json"]))!=canonical(f.value) or len(loc)!=1 or loc[0][0]!=vid or loc[0][2]!="deterministic" or canonical(json.loads(loc[0][1]))!=canonical(f.inputs[0].location):raise ValueError("MSPDI_SOURCE_FACT_LINEAGE_CHANGED_HOLD")
    return report
