"""Narrow executable best-practice screening from an explicitly selected source.

Recognition is by exact source edition/digest and original physical page,
not a model matching similar wording. Does not claim whole guide compliance.
"""
from src.application.services.procedure_catalog import status

GAO_SOURCE="ab3257eb8fe500d286a001c12d74dd074cdbf105003efb072f3370410235bfce"
RULE="GAO_16_89G_BP2_SUMMARY_LOGIC_V1"

def screen_summary_links(tasks,relations,source_kind):
    if source_kind!="MSPDI_SOURCE":
        return {"state":"HOLD","reason":"This skill requires source-authored summary flags; converted or unmapped task kinds are not native proof."}
    invalid=[u for u,t in tasks.items() if t.get("summary") not in ("0","1","true","false")]
    if invalid:return {"state":"HOLD","reason":"Some source-authored summary flags are missing or invalid.","unqualified_uids":invalid}
    summaries={u for u,t in tasks.items() if t["summary"] in ("1","true")}
    issues=[];held=[]
    for idx,rel in enumerate(relations,1):
        p,s=rel.get("predecessor_uid"),rel.get("successor_uid")
        if p not in tasks or s not in tasks or rel.get("cross_project") not in (None,"0","false"):
            held.append({"relation_occurrence":idx,"predecessor_uid":p,"successor_uid":s,"reason":"Endpoint or cross-project scope held"});continue
        if p in summaries or s in summaries:
            issues.append({"relation_occurrence":idx,"predecessor_uid":p,"successor_uid":s,
                           "summary_predecessor":p in summaries,"summary_successor":s in summaries,
                           "location":f"MSPDI Task UID {s} / PredecessorLink occurrence {idx} (programme order)"})
    return {"state":"PARTIAL_SCREENING" if held else "SCREENED_REVIEW_ONLY","source_kind":source_kind,
            "task_count":len(tasks),"summary_task_count":len(summaries),"relationship_count":len(relations),
            "summary_link_count":len(issues),"summary_links":issues,"held_relationships":held,"can_certify":False}

def execute_selected_skill(db,global_db,project_id,source):
    if global_db is None:return None
    method=status(db,global_db,project_id,"U05",include_policies=False)
    binding=method.get("binding") or {}
    ref=binding.get("source") or {}
    if ref.get("source_sha256")!=GAO_SOURCE or ref.get("code")!="GAO-16-89G":return None
    if _is_logic_page(ref):
        if method["state"]!="BOUND_REVIEW_ONLY":return {"skill_id":LOGIC_RULE,"state":"HOLD","reason":"Selected GAO reference is no longer current.","can_certify":False}
        if not all(x in ref["excerpt"] for x in ("predecessor","successor","dangling logic","Summary activities")):
            raise ValueError("Selected GAO checklist lacks expected source rules.")
        return {"skill_id":LOGIC_RULE,"issuer":"U.S. Government Accountability Office","edition":"December 2015",
            "source_reference":{k:ref[k] for k in ("standard_id","code","edition","source_sha256","file_version_id","locator","clause_sha256","publisher")},
            "method":"Screen native task/dependency existence, endpoint-driving link types, summary and start-to-finish links, recorded lag/lead; never infer justified exceptions.",
            "method_policy_state":status(db,global_db,project_id,"U05")["state"],"observations":screen_logic(source),
            "whole_guide_compliance":"NOT_ESTABLISHED","can_certify":False}
    # Explicitly selected specific physical page and verified native page receipt.
    if method["state"]!="BOUND_REVIEW_ONLY" or ref.get("edition")!="December 2015" or ref.get("quality")!="NATIVE_SELECTED_REFERENCE_PAGE" or not str(ref.get("locator","")).startswith("PDF page 48, native chars 1-"):
        return {"skill_id":RULE,"state":"HOLD","reason":"Exact selected GAO best-practice page not current or verified; reselect original physical page.","can_certify":False}
    if "Summary Logic" not in ref["excerpt"]:raise ValueError("Selected GAO page lacks expected methodology heading.")
    observations=screen_summary_links(source[1],source[2],source[4])
    return {"skill_id":RULE,"issuer":"U.S. Government Accountability Office","edition":"December 2015","source_reference":{
        k:ref[k] for k in ("standard_id","code","edition","source_sha256","file_version_id","locator","clause_sha256","publisher")},
        "method":"Screen explicit summary tasks for authored predecessor/successor links; hold missing endpoints. No schedule edits.",
        "method_policy_state":status(db,global_db,project_id,"U05")["state"],"observations":observations,
        "whole_guide_compliance":"NOT_ESTABLISHED","can_certify":False}

# GAO-16-89G Best Practice 2 checklist, physical PDF page 61 (printed 47).
# Relationship and task-type decoding: Microsoft Project XML Type Element
# https://learn.microsoft.com/en-us/office-project/xml-data-interchange/type-element-multiple-parents
# Oracle P6 Professional Prime Sync data mapping, pp.2,6:
# https://docs.oracle.com/cd/E75426_01/English/Mapping_and_Schema/p6_pro_prime_import_export_data_map_prime_sync/p6_pro_prime_import_export_data_map_prime_sync.pdf
LOGIC_RULE="GAO_16_89G_BP2_LOGIC_REVIEW_V1"
LOGIC_FACT="project.observation.schedule_logic_screen"
_TYPES={0:"FF",1:"FS",2:"SF",3:"SS"}
_XER_TYPES={"PR_FS":"FS","PR_SS":"SS","PR_FF":"FF","PR_SF":"SF"}
_TRUE={"1","true"};_FALSE={"0","false"}

def _is_logic_page(ref):
    return (ref.get("source_sha256")==GAO_SOURCE and ref.get("code")=="GAO-16-89G"
            and ref.get("edition")=="December 2015" and ref.get("quality")=="NATIVE_SELECTED_REFERENCE_PAGE"
            and str(ref.get("locator","")).startswith("PDF page 61, native chars 1-"))

def selected_logic_method(db,global_db,project_id):
    if global_db is None:return False
    m=status(db,global_db,project_id,"U05",include_policies=False)
    return m["state"]=="BOUND_REVIEW_ONLY" and _is_logic_page((m.get("binding") or {}).get("source") or {})

def screen_logic(source):
    """Structural, not time-based, checks over every authored task and edge.

    Missing means no *qualified recorded* connection in this file, not a
    contractual defect. Do not infer start/finish exceptions, external links,
    inactive state, critical path, or schedule documentation justification.
    """
    from collections import Counter,defaultdict
    from decimal import Decimal,InvalidOperation
    kind=source[4];tasks=source[1];rels=source[2]
    if kind not in ("MSPDI_SOURCE","XER"):return {"state":"HOLD","reason":"Native MSPDI XML or exact native XER required; converted relationships are not source proof."}
    if kind=="XER" and (len(source)<8 or not source[7].get("raw_rows_verified")):
        return {"state":"HOLD","reason":"Exact complete XER task/project and dependency source row receipt required."}
    mapping=source[7] if kind=="XER" else {}
    classes={};labels={};task_locs={};active_status={}
    for uid,t in tasks.items():
        if kind=="XER":
            typ=t.get("task_type")
            cat={"TT_Task":"DETAIL","TT_Rsrc":"DETAIL","TT_Mile":"MILESTONE","TT_FinMile":"MILESTONE","TT_WBS":"SUMMARY","TT_LOE":"LOE_HELD"}.get(typ,"UNKNOWN_HELD")
            name=t.get("task_name");code=t.get("task_code");active_status[uid]=t.get("status_code") or "NOT_RECORDED"
            task_locs[uid]=f"XER TASK source line {mapping['task_lines'][uid]}"
        else:
            raw=t.get("raw_fields") or {}
            summary=t.get("summary");milestone=raw.get("Milestone");active=raw.get("Active");external=raw.get("ExternalTask")
            active_status[uid]="INACTIVE" if active in _FALSE else "ACTIVE_RECORDED" if active in _TRUE else "NOT_RECORDED"
            if summary in _TRUE:cat="SUMMARY"
            elif summary not in _FALSE:cat="UNKNOWN_HELD"
            elif active in _FALSE:cat="INACTIVE_HELD"
            elif external in _TRUE:cat="EXTERNAL_HELD"
            elif active not in (None,"",*_TRUE,*_FALSE) or external not in (None,"",*_TRUE,*_FALSE):cat="UNKNOWN_HELD"
            elif milestone in _TRUE:cat="MILESTONE"
            elif milestone in _FALSE:cat="DETAIL"
            else:cat="MILESTONE_STATUS_UNKNOWN"
            name=t.get("name");code=t.get("id");task_locs[uid]=f"MSPDI Task UID {uid}"
        classes[uid]=cat;labels[uid]={"name":name,"code":code}
    qualified={"DETAIL","MILESTONE","MILESTONE_STATUS_UNKNOWN"}
    incoming=defaultdict(list);outgoing=defaultdict(list);held_in=defaultdict(list);held_out=defaultdict(list);edges=[]
    local_ord=Counter()
    for idx,r in enumerate(rels,1):
        if kind=="XER":
            p,s=r.get("pred_task_id"),r.get("task_id");typ=_XER_TYPES.get(r.get("pred_type"))
            cross=r.get("proj_id")!=source[0] or r.get("pred_proj_id")!=source[0]
            raw_lag=r.get("lag_hr_cnt");lag_unit="XER_RAW_HOURS";raw_type=r.get("pred_type")
            loc=f"XER TASKPRED source line {mapping['relation_lines'][idx-1]}"
        else:
            p,s=r.get("predecessor_uid"),r.get("successor_uid");typ=_TYPES.get(r.get("type_code"))
            cross=r.get("cross_project") not in (None,"","0","false")
            raw_lag=r.get("lag_raw");lag_unit=f"MSPDI LinkLag raw (LagFormat {r.get('lag_format_code')})";raw_type=r.get("type_code")
            local_ord[s]+=1;loc=f"MSPDI Task UID {s} / PredecessorLink {local_ord[s]}"
        flags=[]
        if p==s or p not in tasks or s not in tasks or cross or typ is None:
            disposition="HOLD_ENDPOINT_SCOPE_OR_TYPE"
        elif classes[p]=="SUMMARY" or classes[s]=="SUMMARY":
            disposition="SUMMARY_LINK_REVIEW";flags.append("SUMMARY_LINK_REVIEW")
        elif classes[p] not in qualified or classes[s] not in qualified:
            disposition="HOLD_TASK_CLASS"
        else:
            disposition="RECORDED_DETAIL_LINK"
            incoming[s].append((idx,typ));outgoing[p].append((idx,typ))
        if disposition!="RECORDED_DETAIL_LINK":
            if s in tasks:held_in[s].append(idx)
            if p in tasks:held_out[p].append(idx)
        if typ=="SF":flags.append("START_TO_FINISH_REVIEW")
        try:lag=Decimal(str(raw_lag));assert lag.is_finite()
        except (InvalidOperation,TypeError,AssertionError):flags.append("LAG_VALUE_UNKNOWN")
        else:
            if lag!=0:flags.append("LEAD_REQUIRES_JUSTIFICATION" if lag<0 else "LAG_REQUIRES_JUSTIFICATION")
        edges.append({"occurrence":idx,"source_location":loc,"predecessor_uid":p,"successor_uid":s,
                      "relationship_type":typ,"source_type_code":raw_type,"lag_raw":raw_lag,"lag_unit":lag_unit,
                      "state":disposition,"flags":flags})
    def side(links,held,driver,category):
        # A qualified recorded edge suffices for existence, but a held edge
        # cannot prove missing logic. Never infer permissible milestone exceptions.
        if links:
            existence="RECORDED"
            driving="RECORDED" if any(t in driver for _,t in links) else ("HOLD_UNQUALIFIED_LINK" if held else "DANGLING_REVIEW")
        elif held:existence=driving="HOLD_UNQUALIFIED_LINK"
        else:
            existence="POTENTIAL_MILESTONE_EXCEPTION_REVIEW" if category in ("MILESTONE","MILESTONE_STATUS_UNKNOWN") else "MISSING_REQUIRES_JUSTIFICATION"
            driving="NOT_EVALUATED_MISSING_LINK"
        return existence,driving
    task_rows=[]
    for uid in sorted(tasks):
        cat=classes[uid];i=incoming[uid];o=outgoing[uid];hi=held_in[uid];ho=held_out[uid]
        if cat in qualified:
            pred,start=side(i,hi,{"FS","SS"},cat);succ,finish=side(o,ho,{"FS","FF"},cat)
        else:pred=succ=start=finish="NOT_SCREENED_TASK_CLASS"
        task_rows.append({"uid":uid,**labels[uid],"location":task_locs[uid],"class":cat,"recorded_status":active_status[uid],
                         "predecessor":pred,"successor":succ,"start_logic":start,"finish_logic":finish,
                         "incoming_occurrences":[n for n,_ in i],"outgoing_occurrences":[n for n,_ in o],
                         "held_incoming_occurrences":hi,"held_outgoing_occurrences":ho})
    counters={k:dict(Counter(t[k] for t in task_rows)) for k in ("class","predecessor","successor","start_logic","finish_logic")}
    counters["link_state"]=dict(Counter(e["state"] for e in edges));counters["link_flags"]=dict(Counter(f for e in edges for f in e["flags"]))
    return {"state":"SCREENED_REVIEW_ONLY","source_kind":kind,"task_count":len(tasks),"relationship_count":len(rels),
            "task_register":task_rows,"link_register":edges,"counts":counters,
            "limits":["No start/finish milestone or external deliverable exception inferred; engineer must justify.",
                      "Recorded relationship topology only; not calculated driving dates, float or critical path.",
                      "Constraints, path convergence necessity, lag purpose, schedule completeness and whole-guide compliance not assessed.",
                      "Missing active/external/milestone status stays visible; duration or calendar not inferred."],"can_certify":False}

def logic_summary(observations,field_issue_count,calendar_count):
    task_review=sum(any(t[k]!="RECORDED" for k in ("predecessor","successor","start_logic","finish_logic"))
                    for t in observations["task_register"] if t["class"] in ("DETAIL","MILESTONE","MILESTONE_STATUS_UNKNOWN"))
    links_review=sum(e["state"]!="RECORDED_DETAIL_LINK" or bool(e["flags"]) for e in observations["link_register"])
    return (f"{task_review} activity records and {links_review} dependency records require selected GAO logic review; "
            f"{field_issue_count} separate recorded-field issues. No critical path computed. "
            f"{observations['task_count']} recorded activities, {observations['relationship_count']} relationships, "
            f"{calendar_count} calendars. No baseline variance or delay determined.")

def logic_limits(source,observations):
    return [*observations["limits"],"Exact byte-reversible XER raw rows checked; original codepage and other authored source holds remain."] if source[4]=="XER" else observations["limits"]

def logic_facts(db,project_id,query,source_identity,observations):
    """Source-topology observations, independently re-verifiable without a model."""
    import json
    from hashlib import sha256
    from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
    for key,label,id_key in (("task_register","task","uid"),("link_register","link","occurrence")):
        for row in observations[key]:
            ident=str(row[id_key]);val={"record_kind":label,"observation":row,"source_kind":observations["source_kind"]}
            locator={"query":query,"record_kind":label,"record_id":ident,
                     "location_label":row.get("location",row.get("source_location"))}
            raw=json.dumps([project_id,source_identity["source_sha256"],val,locator],ensure_ascii=False,sort_keys=True)
            yield Fact("fact_schedule_logic_"+sha256(raw.encode()).hexdigest(),project_id,LOGIC_FACT,
                "schedule_logic_"+label,ident,{"file_version_id":source_identity["file_version_id"]},
                {"authority":"SOURCE_TOPOLOGY_REVIEW_ONLY"},ValueType.JSON,val,None,FactStatus.CANDIDATE,1.0,LOGIC_RULE,
                [FactInput(source_identity["file_version_id"],locator,"deterministic")],db._ts(),db._ts())

def verify_logic_facts(db,project_id,query,source_identity,observations):
    import json
    for f in logic_facts(db,project_id,query,source_identity,observations):
        row=db.execute("SELECT status,fact_type,method_id,value_json FROM facts WHERE project_id=? AND fact_id=?",(project_id,f.fact_id)).fetchone()
        loc=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(f.fact_id,)).fetchall()
        if (not row or tuple(row[:3])!=("CANDIDATE",LOGIC_FACT,LOGIC_RULE) or json.loads(row[3])!=f.value or
           {(v[0],json.dumps(json.loads(v[1]),sort_keys=True),v[2]) for v in loc}!={(i.file_version_id,json.dumps(i.location,sort_keys=True),i.input_kind) for i in f.inputs}):
            raise ValueError("Programme logic candidate or exact source lineage changed.")

def review_logic_fact(db,fact,result):
    import json
    from src.application.services.engineering_schedule_workflow import _current_schedule,_read
    from src.application.services.engineering_document_workflow import _identity
    from src.infra.persistence.original_archive import current_mounted_source_matches
    try:
        locations=db.execute("SELECT location_json FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if len(locations)!=1:raise ValueError("Exact logic source location missing.")
        q=json.loads(locations[0][0])["query"];row=_current_schedule(db,db.project_id,q)
        if not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"]):raise ValueError("Live programme source changed.")
        source=_read(db,row,exact_xer_logic=True);observations=screen_logic(source)
        if observations["state"]!="SCREENED_REVIEW_ONLY":raise ValueError("Native logic screening held.")
        identity=_identity(row,"current programme");identity["quote"]="Exact native programme source, see issue register"
        verify_logic_facts(db,db.project_id,q,identity,observations)
        f=next(f for f in logic_facts(db,db.project_id,q,identity,observations) if f.fact_id==fact["fact_id"])
        e=f.value["observation"]
        result.update(status="REVIEW_ONLY",reason="EXACT_SOURCE_TOPOLOGY_OBSERVATION_NO_METHOD_APPROVAL",unique_matching_hashes=1,matches=[
            {"relation":"NATIVE_PROGRAMME_LOGIC","source_path":identity["source_path"],"file_version_id":identity["file_version_id"],
             "page_no":None,"location_label":e.get("location",e.get("source_location")),"literal":json.dumps(e,ensure_ascii=False)}])
    except (ValueError,KeyError,OSError,TypeError,StopIteration,RuntimeError):result["reason"]="SCHEDULE_LOGIC_SOURCE_OR_CANDIDATE_CHANGED"
    return result
