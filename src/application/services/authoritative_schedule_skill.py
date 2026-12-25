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
