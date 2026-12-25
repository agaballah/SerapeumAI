"""Source-bound bid observations in the existing fact and conflict register.

Current issue assertions compare quantity AND stated unit as one value.
Previous issue observations remain separately accessible, never a current
conflict. No certification by choosing a contradictory proposal row.
"""
import hashlib,json,re
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository
from src.domain.intelligence.conflict_detector import detect_and_store_conflicts,_observation_signature

CURRENT="project.assertion.bid_current"
PRIOR="project.assertion.bid_prior"
METHOD="native_bid_source_assertion.v1"

def _hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def _facts(db,project_id,query,result):
    activity=next(iter(result["activity_id_variants"]["ORIGINAL_PROPOSAL"])).replace("-","")
    # Canonical selection derived from the exact recognized proposal pair.
    # Do not create a second fact because a user named the same files in chat.
    chain=result.get("issue_chain")
    paths=sorted({r["source_path"] for r in chain} if chain else {r[key]["source"]["source_path"] for r in result["items"] for key in ("prior","revised")})
    if len(paths)!=(len(chain) if chain else 2) or any('"' in p or "\n" in p or "\r" in p for p in paths):
        raise ValueError("Exact bid source path cannot be represented.")
    selection=" ".join('"'+p+'"' for p in paths)
    pair_ids={r["file_version_id"] for r in chain} if chain else {r[key]["source"]["file_version_id"] for r in result["items"] for key in ("prior","revised")}
    inventory=[v for v in result["project_source_inventory"] if v[0] in pair_ids]
    facts=[]
    for row in result["items"]:
        item=row["item"];subject=f"Bid {activity} item {item}"
        base_query=f"Review addendum impact for item {item} {selection}".strip()
        roles=[("ORIGINAL_PROPOSAL",PRIOR,row["prior"],[row["prior"]["source"]]),
               ("REVISED_PROPOSAL",CURRENT,row["revised"],[row["revised"]["source"]]),
               ("ADDENDUM_INSTRUCTION",CURRENT,row["instruction"],row["instruction"]["source_occurrences"])]
        if chain:
            roles=[]
            for step in row["revision_history"]:
                issue=step["issue"];kind=CURRENT if issue==chain[-1]["issue"] else PRIOR
                for label,obs in (("PROPOSAL",step["proposal"]),("CONTRACT_INFORMATION",step["contract_information"])):
                    if obs is not None:roles.append((f"ISSUE_{issue}_{label}",kind,obs,[obs["source"]]))
        else:
            roles.extend(("DRAWING_SCHEDULE",CURRENT,x,[x["source"]]) for x in row["drawing_schedule_observations"])
        for role,kind,obs,sources in roles:
            # One fact input per exact file version, preserving every repeat.
            by_version={}
            for s in sources:
                region=s["native_quote_region"]
                occurrence={"source_file":s["source_path"],"source_type":".pdf","page_or_slide":s["page_no"],
                    "location_label":s["location"],"snippet":s["quote"],"source_sha256":s["source_sha256"],
                    "native_quote_region":region,"source_role":role}
                by_version.setdefault(s["file_version_id"],[]).append(occurrence)
            inputs=[FactInput(vid,{**occ[0],"occurrences":occ},"deterministic") for vid,occ in sorted(by_version.items())]
            val={"quantity":obs["quantity"],"unit":obs["unit"]}
            scope={"role":role,"description":obs["description"],"item_code":obs.get("code"),
                   "price_literal":obs.get("price_literal"),"amount_literal":obs.get("amount_literal"),
                   "comparison":"BID_SOURCE_OBSERVATION_ONLY","issuer_predecessor_wording":row["issuer_predecessor_wording"] if role=="ORIGINAL_PROPOSAL" else []}
            # Unique occurrence-set identity for drawing rows, while repeated
            # identical instruction records are stored in a single fact.
            as_of={"file_version_id":sources[0]["file_version_id"],"query":base_query,"source_inventory":inventory,"project_source_inventory":result["project_source_inventory"]}
            fid="fact_bid_"+_hash([project_id,subject,kind,role,val,scope,as_of,[i.location for i in inputs]])
            facts.append(Fact(fid,project_id,kind,"bid_item",subject,as_of,scope,ValueType.JSON,val,None,
                              FactStatus.CANDIDATE,1.0,METHOD,inputs,db._ts(),db._ts()))
    return facts

def _member(f):
    return {"fact_id":f.fact_id,"project_id":f.project_id,"fact_type":f.fact_type,"subject_kind":f.subject_kind,
            "subject_id":f.subject_id,"unit":f.unit,"value":f.value,"status":f.status.value,
            "method_id":f.method_id,"inputs":[{"file_version_id":i.file_version_id,"location":i.location} for i in f.inputs]}

def persist_bid_assertions(db,project_id,query,result):
    facts=_facts(db,project_id,query,result)
    FactRepository(db).save_facts(facts)
    members=[_member(f) for f in facts if f.fact_type==CURRENT]
    conflicts=detect_and_store_conflicts(db,project_id,members)
    expected={f"Bid {next(iter(result['activity_id_variants']['ORIGINAL_PROPOSAL'])).replace('-','')} item {r['item']}"
              for r in result["items"] if r["current_unit_quantity_conflict"]}
    if expected!={x["subject_id"] for x in conflicts}:
        raise ValueError("Current bid source disagreements were not retained in Project Facts.")

def _read_expected(db,project_id,fact):
    from src.application.services.bid_addendum_review import snapshot_bid_review
    as_of=json.loads(fact["as_of_json"])
    _,result=snapshot_bid_review(db,project_id,as_of["query"])
    if sorted(result["source_inventory"])!=sorted(as_of["source_inventory"]) or result["project_source_inventory"]!=as_of["project_source_inventory"]:return []
    return _facts(db,project_id,as_of["query"],result)

def _matches(db,expected):
    raw=db.execute("SELECT * FROM facts WHERE fact_id=? AND project_id=?",(expected.fact_id,expected.project_id)).fetchone()
    if not raw:return False
    for key,value in (("fact_type",expected.fact_type),("subject_id",expected.subject_id),
                      ("subject_kind",expected.subject_kind),("method_id",expected.method_id),
                      ("unit",expected.unit),("status","CANDIDATE")):
        if raw[key]!=value:return False
    for key,value in (("value_json",expected.value),("scope_json",expected.scope),("as_of_json",expected.as_of)):
        if json.loads(raw[key])!=value:return False
    stored=[(i[0],json.loads(i[1]),i[2]) for i in db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=? ORDER BY file_version_id",(expected.fact_id,))]
    return stored==[(i.file_version_id,i.location,i.input_kind) for i in expected.inputs]

def verified_bid_members(db,project_id,fact):
    try:
        expected=_read_expected(db,project_id,fact)
        # All observations must be present and unchanged, not only the chosen one.
        if not expected or not any(f.fact_id==fact["fact_id"] for f in expected) or not all(_matches(db,f) for f in expected):
            return []
        return [_member(f) for f in expected]
    except (KeyError,ValueError,TypeError,OSError,RuntimeError,ImportError):
        return []

def current_bid_members(db,project_id,fact):
    return [m for m in verified_bid_members(db,project_id,fact) if m["fact_type"]==CURRENT]


def current_bid_conflict(db,row):
    try:
        values=json.loads(row["values_json"])
        fact=db.execute("SELECT * FROM facts WHERE fact_id=? AND project_id=?",(values[0]["fact_id"],row["project_id"])).fetchone()
        return bool(fact and _observation_signature(values)==_observation_signature(current_bid_members(db,row["project_id"],dict(fact))))
    except (IndexError,KeyError,ValueError,TypeError):
        return False

def review_bid_fact(db,fact,result):
    verified=verified_bid_members(db,fact["project_id"],fact)
    members=[m for m in verified if m["fact_type"]==CURRENT]
    if not members:
        result["reason"]="BID_ASSERTION_CURRENTNESS_OR_LINEAGE_HOLD"
        return result
    matches=[]
    # A selected historical fact must expose its own exact original, not
    # silently substitute the current candidate. Current conflicts are
    # computed only from current members, never from the historical value.
    selected_prior=[m for m in verified if m["fact_type"]==PRIOR and m["fact_id"]==fact["fact_id"]]
    for m in [*selected_prior,*members]:
        for inp in m["inputs"]:
            for o in inp["location"]["occurrences"]:
                matches.append({"relation":"HISTORICAL_BID_SOURCE_OBSERVATION" if m["fact_type"]==PRIOR else "CURRENT_BID_SOURCE_OBSERVATION","value":m["value"],
                    "literal":o["snippet"],"source_path":o["source_file"],"location_label":o["location_label"],
                    "page_no":o["page_or_slide"],"file_version_id":inp["file_version_id"],"sha256":o["source_sha256"],
                    "native_quote_region":o["native_quote_region"],"source_role":o["source_role"]})
    result.update(status="REVIEW_ONLY",reason="BID_OBSERVATIONS_NOT_GOVERNING_QUANTITIES",matches=matches,
                  unique_matching_hashes=len({m["sha256"] for m in matches}),
                  current_conflict=len({_hash(m["value"]) for m in members})>1,coverage_holds=[])
    return result

def bid_conflict_register(db,project_id):
    """Source-linked unresolved bid conflicts for the existing chat register."""
    lines=[];citations=[]
    for row in db.get_project_conflicts(project_id):
        if row["fact_type"]!=CURRENT or row["resolution"]=="RESOLVED":continue
        if not row.get("current_evidence"):
            lines.append(row["subject_id"]+": historical or unverified source disagreement; refresh bid evidence before relying on it.")
            continue
        lines.append(row["subject_id"]+": conflicting current pay quantities/units. Clarify with issuer before pricing.")
        for m in row["values_parsed"]:
            for inp in m["inputs"]:
                for o in inp["location"]["occurrences"]:
                    value=m["value"]
                    lines.append(f"- {o['source_role']}: {value['quantity']} {value['unit']} | {o['source_file']} | {o['location_label']}")
                    citations.append({"file_version_id":inp["file_version_id"],"fact_id":m["fact_id"],
                        "source_path":o["source_file"],"location":o["location_label"],"source_sha256":o["source_sha256"],
                        "native_quote_region":o["native_quote_region"],"authority":"support_only"})
    return lines,citations
