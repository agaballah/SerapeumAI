"""U05 current MPP source review. Separate native bytes, derivative and calculation."""
from __future__ import annotations
import copy,hashlib,json
from collections import Counter
from src.infra.persistence.original_archive import resolve_archive,sha256_file
from src.application.services.file_inspector_presentation import verified_inspector_archive
from src.engine.extractors.mpp_native_values import FIELDS_V2,LEGACY_FIELDS,decode_source_observation,total_slack_source_disposition
from src.engine.extractors.mpp_native_relations import validate_relations
from src.engine.extractors.mpp_native_resource_calendar import validate_resource_calendar
from src.engine.extractors.mpp_native_assignments import validate_assignments
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository

FACT_TYPE="project.observation.mpp_native_schedule"
METHOD="mpp_native_schedule_review.v1"
MAX_ROWS=5000

def _hash(v):return hashlib.sha256(json.dumps(v,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def _lane(db,row,run,kind,source_kind,expected):
    observed=[(r[0],json.loads(r[1])) for r in db.execute(
        "SELECT source_uid,raw_json FROM mspdi_records WHERE file_version_id=? AND run_id=? AND record_kind=? AND source_kind=? ORDER BY ordinal",
        (row["file_version_id"],run,kind,source_kind))]
    if observed!=[(str(r["uid"]),r) for r in expected] or len(observed)>MAX_ROWS:
        raise ValueError("Stored "+kind+" differs from the archived native reader receipt.")
    return [r for _,r in observed]

def _task_rows(receipt):
    """Reconstruct exact captured native records from the archived pre-writer receipt."""
    fixed=receipt["native_fixed"];rows=copy.deepcopy(fixed["tasks"])
    fields=FIELDS_V2 if fixed.get("field_contract")==2 else LEGACY_FIELDS
    if fixed["status"]!="MPP_NATIVE_FIXED_SOURCE_REVIEW_ONLY" or fixed.get("field_contract") not in (1,2):
        raise ValueError("Native task receipt schema held.")
    captured={x["uid"] for x in rows};held=set(fixed["held_uids"]);cache={x["uid"] for x in receipt["tasks"]}
    if len(rows)!=len(captured) or captured&held or (captured|held)!=cache:
        raise ValueError("Native task identity accounting differs.")
    for row in rows:
        if set(row["fields"])!=set(fields):raise ValueError("Native task map differs.")
        for name,ob in {**row["fields"],"native_uid":row["native_uid"],"native_id":row["native_id"]}.items():
            if ob is None:
                if name in ("native_uid","native_id"):raise ValueError("Missing task native identity.")
                continue
            field_id,width,category={"native_uid":(86,4,3),"native_id":(23,4,3)}.get(name,fields.get(name))
            m=ob["field_map"];b=bytes.fromhex(ob["bytes_hex"]);mb=bytes.fromhex(m["map_record_hex"])
            if (ob["stream"]!=fixed["project_storage"]+"/TBkndTask/FixedData" or ob["size_bytes"]!=width
                    or len(b)!=width or len(mb)!=28 or m["field_id"]!=188743680+field_id
                    or m["block"]!=0 or m["category"]!=category or m["size_bytes"]!=width
                    or int.from_bytes(mb[12:16],"little")!=m["field_id"] or int.from_bytes(mb[20:22],"little")!=category
                    or int.from_bytes(mb[22:24],"little")!=width or int.from_bytes(mb[4:6],"little")!=m["data_offset"]
                    or ob["value"]!=int.from_bytes(b,"little",signed=width==4)
                    or ob["offset"]!=row["fixed_data_start"]+m["data_offset"]
                    or not row["fixed_data_start"]<=ob["offset"]<=row["fixed_data_end"]-width):
                raise ValueError("Native task field bytes or map location differ.")
            if name in fields and fixed.get("field_contract")==2:
                ob["decoded_source_observation"]=decode_source_observation(name,ob)
        if str(row["native_uid"]["value"])!=row["uid"] or row["native_id"]["value"]!=row["id"]:
            raise ValueError("Native task UID/ID differs from bytes.")
    return fixed,rows

def snapshot(db,row,derivative):
    """Use already retained native observations; no reader rerun or model inference."""
    verified_inspector_archive(db,row)
    run=db.execute("SELECT run_id,status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(row["file_version_id"],)).fetchone()
    if not run or run["status"] not in ("SUCCESS","PARTIAL"):raise ValueError("Current programme read unavailable.")
    info=json.loads(run["diagnostics_json"] or "{}");sha=info.get("mpp_cached_observations_sha256");rel=info.get("mpp_cached_observations_archive_relpath")
    if not sha or not rel or info.get("mpp_native_fixed_status")!="REVIEW_ONLY":
        raise ValueError("Native source task receipt is unavailable. Converted programme may be inspected separately.")
    cache=resolve_archive(db.root_dir,sha,rel)
    if not cache.is_file() or cache.stat().st_size>64*1024*1024 or sha256_file(cache)!=sha:raise ValueError("Native reader receipt archive changed or unavailable.")
    receipt=json.loads(cache.read_text(encoding="utf-8"))
    if receipt.get("schema")!=1 or receipt.get("source_sha256")!=row["sha256"] or receipt.get("status")!="MPXJ_CACHED_READER_OBSERVATIONS_NOT_NATIVE_CERTIFIED":
        raise ValueError("Receipt does not match original MPP.")
    fixed,fr=_task_rows(receipt)
    prefix={"status":fixed["status"],"cache_sha256":sha,
            **{k:fixed[k] for k in ("props_sha256","fixed_meta_sha256","fixed_data_sha256","field_map_sha256","field_map_props_offset","total_slack_map_status")}}
    tasks=_lane(db,row,run["run_id"],"mpp_native_fixed_field","MPP_NATIVE_FIXED",[{**prefix,**t} for t in fr])
    total_slack=total_slack_source_disposition(fixed["total_slack_map_status"],fr,fixed["held_uids"])
    if total_slack!=info["mpp_native_fixed_summary"]["total_slack_source_disposition"]:
        raise ValueError("Total slack source map disposition differs.")
    # Keep unqualified layouts as explicit holds, never convert raw spare/deleted slots to active rows.
    dependency_status=info.get("mpp_native_relations_status")
    resources=[];calendars=[];assignments=[];relations=[]
    if dependency_status=="REVIEW_ONLY":
        rels=copy.deepcopy(receipt["native_relations"]);expected=validate_relations(rels)
        relations=_lane(db,row,run["run_id"],"mpp_native_relation","MPP_NATIVE_RELATION",
                        [{"status":rels["status"],"cache_sha256":sha,**x} for x in expected])
    if info.get("mpp_native_resource_calendar_status")=="REVIEW_ONLY":
        rc=copy.deepcopy(receipt["native_resource_calendar"]);rs,cs=validate_resource_calendar(rc)
        resources=_lane(db,row,run["run_id"],"mpp_native_resource_field","MPP_NATIVE_RESOURCE",[{"status":rc["status"],"cache_sha256":sha,**x} for x in rs])
        calendars=_lane(db,row,run["run_id"],"mpp_native_calendar_link","MPP_NATIVE_CALENDAR",[{"status":rc["status"],"cache_sha256":sha,**x} for x in cs])
    if info.get("mpp_native_assignments_status")=="REVIEW_ONLY":
        ass=copy.deepcopy(receipt["native_assignments"]);ars=validate_assignments(ass)
        assignments=_lane(db,row,run["run_id"],"mpp_native_assignment_field","MPP_NATIVE_ASSIGNMENT",[{"status":ass["status"],"cache_sha256":sha,**x} for x in ars])
    native_ids={t["uid"] for t in tasks};calendar_ids={c["uid"] for c in calendars}
    active=[t for t in relations if t["deleted_flag_raw"]==0]
    counts={"task_records":len(tasks),"active_dependency_records":len(active) if dependency_status=="REVIEW_ONLY" else None,
            "dependency_records_including_inactive":len(relations) if dependency_status=="REVIEW_ONLY" else None,
            "calendar_link_records":len(calendars) if info.get("mpp_native_resource_calendar_status")=="REVIEW_ONLY" else None,
            "resource_records":len(resources) if info.get("mpp_native_resource_calendar_status")=="REVIEW_ONLY" else None,
            "assignment_records":len(assignments) if info.get("mpp_native_assignments_status")=="REVIEW_ONLY" else None}
    d_tasks,d_rel,d_cal=derivative[1:4]
    d_counts={"task_records":len(d_tasks),"dependency_records":len(d_rel),"calendar_records":len(d_cal),
              "total_slack_values":sum(t["total_slack_tenths_minute"] is not None for t in d_tasks.values())}
    # Compare endpoints/types, not lag values: native and converted lag unit codes
    # use different encodings; their equivalence has not been established.
    counter=Counter((str(r["predecessor_uid"]),str(r["successor_uid"]),r["relation_type_code"]) for r in active)
    dc=Counter((str(r["predecessor_uid"]),str(r["successor_uid"]),r["type_code"]) for r in d_rel)
    # Native relationship and XML relation enum codes are not assumed identical.
    endpoints=Counter((a,b) for a,b,_ in counter.elements());d_endpoints=Counter((a,b) for a,b,_ in dc.elements())
    issues=[]
    def issue(kind,loc,value):
        issues.append({"kind":kind,"location":loc,"before":None,"after":value,"classification":"REVIEW_REQUIRED"})
    issue("TOTAL_SLACK_SOURCE_DISPOSITION","MPP task fixed field map",total_slack)
    if d_counts["total_slack_values"]:issue("CONVERTED_FLOAT_NOT_NATIVE","MPP derivative Task/TotalSlack",{"count":d_counts["total_slack_values"],"authority":"CONVERTED_REVIEW_ONLY"})
    if counts["calendar_link_records"] is not None and set(d_cal)!=calendar_ids:issue("CALENDAR_IDENTITY_DIFFERENCE","Native calendar link records vs derivative Calendar",{"native_only":sorted(calendar_ids-set(d_cal)),"derivative_only":sorted(set(d_cal)-calendar_ids)})
    if fixed["held_uids"]:issue("NATIVE_TASK_IDENTITY_HELD","Task source map",{"held_uids":fixed["held_uids"]})
    if counts["calendar_link_records"] is None:issue("NATIVE_CALENDAR_LINK_LAYOUT_HELD","Native calendar link source",info.get("mpp_native_resource_calendar_status"))
    if counts["assignment_records"] is None:issue("NATIVE_ASSIGNMENT_LAYOUT_HELD","Native assignment source",info.get("mpp_native_assignments_status"))
    if set(d_tasks)!=native_ids:issue("TASK_IDENTITY_DIFFERENCE","Native task UID vs derivative Task",{"native_only":sorted(native_ids-set(d_tasks)),"derivative_only":sorted(set(d_tasks)-native_ids)})
    if dependency_status=="REVIEW_ONLY" and endpoints!=d_endpoints:issue("DEPENDENCY_ENDPOINT_DIFFERENCE","Native vs converted relation endpoints",{"native_unmatched":sum((endpoints-d_endpoints).values()),"converted_unmatched":sum((d_endpoints-endpoints).values())})
    if dependency_status!="REVIEW_ONLY":issue("NATIVE_DEPENDENCY_LAYOUT_HELD","MPP dependency streams",dependency_status)
    task_register=[]
    for t in tasks:
        def value(name):
            obs=t["fields"].get(name)
            if obs is None:return None
            dec=obs.get("decoded_source_observation") or {}
            return dec.get("value_iso",dec.get("tenths_minute",dec.get("value")))
        uid=t["uid"];start=value("scheduled_start");finish=value("scheduled_finish");cal=value("calendar_uid")
        if not start or not finish or start>finish:issue("NATIVE_DATE_UNRESOLVED","Task UID "+uid,{"start":start,"finish":finish})
        if counts["calendar_link_records"] is not None and (cal is None or str(cal) not in calendar_ids):
            issue("NATIVE_CALENDAR_LINK_UNRESOLVED","Task UID "+uid,{"calendar_uid_raw":cal,"no_default_inferred":True})
        task_register.append({"uid":uid,"native_id":t["id"],"converted_name_review_only":d_tasks.get(uid,{}).get("name"),
            "scheduled_start":start,"scheduled_finish":finish,"scheduled_duration_tenths_minute":value("scheduled_duration"),
            "duration_format_code":value("duration_units_code"),"remaining_duration_tenths_minute":value("remaining_duration"),
            "percent_complete_raw":value("percent_complete"),"calendar_uid_raw":cal,"total_slack_tenths_minute":value("total_slack"),
            "fixed_data_offset":t["fixed_data_start"],"record_sha256":_hash(t)})
    missing_duration=sum(x["duration_format_code"] is None for x in task_register)
    if missing_duration:issue("NATIVE_DURATION_FORMAT_NOT_CAPTURED","MPP task duration units map",{"count":missing_duration,"no_format_inferred":True})
    relation_register=[]
    for t in active:
        if str(t["predecessor_uid"]) not in native_ids or str(t["successor_uid"]) not in native_ids or t["predecessor_uid"]==t["successor_uid"] or t["relation_type_code"] not in (0,1,2,3):
            issue("NATIVE_DEPENDENCY_ENDPOINT_OR_TYPE_HELD","Native relation UID "+t["uid"],{k:t[k] for k in ("predecessor_uid","successor_uid","relation_type_code","data_offset")})
        relation_register.append({k:t[k] for k in ("uid","predecessor_uid","successor_uid","relation_type_code","lag_raw","lag_unit_code","meta_offset","data_offset")}|{"record_sha256":_hash(t)})
    calendar_register=[{k:c[k] for k in ("uid","base_uid","resource_uid","offset","fixed_meta_offset")}|{"record_sha256":_hash(c)} for c in calendars]
    if len(issues)>500:raise ValueError("Native programme issue register exceeds bounded review.")
    return {"summary":f"{counts['task_records']} native task records (including summary records), {counts['active_dependency_records']} active native dependency records, {counts['calendar_link_records']} native calendar link records. {len(issues)} source limitations/issues; no calculated critical path or delay.",
            "comparison_scope":"CURRENT_MPP_NATIVE_AND_CONVERTED_SEPARATE","native_record_counts":counts,
            "converted_record_counts":d_counts,"critical_path_computed":False,"can_govern_truth":False,
            "native_source_receipt":{"original_sha256":row["sha256"],"cache_sha256":sha,"file_version_id":row["file_version_id"],"run_id":run["run_id"],
                "task_stream":fixed["project_storage"]+"/TBkndTask/FixedData","fixed_data_sha256":fixed["fixed_data_sha256"],
                "native_dependency_status":dependency_status,"native_resource_calendar_status":info.get("mpp_native_resource_calendar_status"),
                "native_assignment_status":info.get("mpp_native_assignments_status")},
            "total_slack_source_disposition":total_slack,"native_duration_format_missing_count":missing_duration,
            "native_calendar_ids":sorted(calendar_ids),"derivative_only_calendar_ids":sorted(set(d_cal)-calendar_ids) if counts["calendar_link_records"] is not None else [],
            "dependency_endpoint_comparison":{"matched":sum((endpoints&d_endpoints).values()),"native_unmatched":sum((endpoints-d_endpoints).values()),"converted_unmatched":sum((d_endpoints-endpoints).values()),"no_type_or_lag_equivalence_claim":True} if dependency_status=="REVIEW_ONLY" else {"status":"NATIVE_LAYOUT_HELD","no_type_or_lag_equivalence_claim":True},
            "coverage_holds":info.get("coverage_holds",[]),"issues":issues,
            "native_task_register":task_register,"native_dependency_register":relation_register,"native_calendar_register":calendar_register}

def _facts(db,project_id,row,result):
    receipt=result["native_source_receipt"];facts=[]
    observations={**result["native_record_counts"],"total_slack_source":result["total_slack_source_disposition"]["status"],
                  "native_duration_format_missing_count":result["native_duration_format_missing_count"],
                  "derivative_only_calendar_ids":result["derivative_only_calendar_ids"]}
    for key,value in observations.items():
        if value is None:continue
        loc={"source_file":row["source_path"],"source_type":".mpp","location_label":"MPP native reader receipt / "+key,
             "snippet":json.dumps(value,ensure_ascii=False),"native_programme_receipt":receipt,"observation":key}
        fid="fact_mpp_"+_hash([project_id,row["file_version_id"],key,value,receipt])
        facts.append(Fact(fid,project_id,FACT_TYPE,"programme_source_record",key,{"file_version_id":row["file_version_id"]},
            {"authority":"NATIVE_SOURCE_REVIEW_ONLY"},ValueType.JSON,{"observation":key,"recorded":value},None,
            FactStatus.CANDIDATE,1.0,METHOD,[FactInput(row["file_version_id"],loc,"deterministic")],db._ts(),db._ts()))
    return facts

def save_facts(db,project_id,row,result):
    FactRepository(db).save_facts(_facts(db,project_id,row,result))

def verify_facts(db,project_id,row,result):
    for f in _facts(db,project_id,row,result):
        stored=db.execute("SELECT * FROM facts WHERE fact_id=? AND project_id=?",(f.fact_id,project_id)).fetchone()
        locs=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(f.fact_id,)).fetchall()
        if (not stored or stored["status"]!="CANDIDATE" or stored["fact_type"]!=FACT_TYPE or stored["method_id"]!=METHOD or json.loads(stored["value_json"])!=f.value
            or len(locs)!=1 or locs[0][0]!=row["file_version_id"] or json.loads(locs[0][1])!=f.inputs[0].location or locs[0][2]!="deterministic"):
            raise ValueError("Native programme candidate fact or lineage changed. Regenerate.")

def review_fact(db,fact,result):
    try:
        from src.application.services.file_inspector_presentation import resolve_inspector_version
        from src.application.services.engineering_schedule_workflow import _read
        from src.application.services.project_intake import authorized_source
        from pathlib import Path
        vid=json.loads(fact["as_of_json"])["file_version_id"];row=resolve_inspector_version(db,file_version_id=vid)
        if not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(db.project_id,row["source_path"],row["sha256"])).fetchone():
            raise ValueError("Programme revision changed.")
        if Path(db.root_dir).name==".serapeum" and sha256_file(authorized_source(Path(db.root_dir).parent,row["source_path"]))!=row["sha256"]:
            raise ValueError("Programme source changed.")
        source=snapshot(db,row,_read(db,row));verify_facts(db,db.project_id,row,source)
        if fact["fact_id"] not in {f.fact_id for f in _facts(db,db.project_id,row,source)}:raise ValueError("Candidate fact changed.")
        result.update(status="REVIEW_ONLY",reason="NATIVE_PROGRAMME_RECORDED_OBSERVATION_NOT_CPM",unique_matching_hashes=1,matches=[],coverage_holds=[])
    except (ValueError,KeyError,OSError,TypeError,RuntimeError):result["reason"]="PROGRAMME_SOURCE_OR_CANDIDATE_CHANGED"
    return result
