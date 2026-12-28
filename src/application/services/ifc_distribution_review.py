"""Current authored IFC distribution source review, not engineering certification."""
import hashlib,json,re,sys
from collections import defaultdict,Counter
from src.application.services.source_recovery import _source,_append,_rows,digest
from src.engine.extractors.ifc_distribution_source import validate,FIELD_COUNTS,CLASSES
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository
METHOD="IFC_DISTRIBUTION_AUTHORED_REGISTER_V1"
FACT_TYPE="project.observation.ifc_distribution_system_source"
HOLDS=["No formal IFC system assignment may be inferred from authored property labels.","Port links are authored source relations, not verified operational topology or direction of installed flow.","Geometry, performance, design sizing, materials, as-built and compliance not established."]

def _input(db,vid):
    ident,archive,meta=_source(db,vid)
    if ident["file_ext"]!=".ifc":raise ValueError("Select exact current IFC original.")
    sql="SELECT element_id,entity_type,name FROM ifc_elements WHERE file_version_id=? ORDER BY element_id"
    rows=[tuple(r) for r in db.execute(sql,(vid,)) if r[1] in CLASSES]
    if not rows:raise ValueError("Current IFC source has no persisted distribution occurrence projection.")
    entry={"state":"EXPLICIT_DISTRIBUTION_REGISTER_SOURCE_REVIEW","page":0,"primary_distribution_identity_sha256":digest(rows),
           "primary_count":len(rows),"primary_graph_state":meta.get("ifc_authored_source_graph")}
    entry["input_sha256"]=digest([ident,entry])
    plan={"source":ident,"assessment_sha256":digest([ident,[entry]])}
    return plan,entry,archive,rows

def source_register(db,vid):
    plan,entry,archive,primary=_input(db,vid);ident=plan["source"]
    prior=[r for r in _rows(db,ident) if r["kind"]=="DISPOSITION" and r["input_sha256"]==entry["input_sha256"] and r["status"]=="IFC_DISTRIBUTION_SOURCE_REGISTER_COMPLETE"]
    if prior:return read_register(db,vid,prior[-1]["receipt_id"])
    if getattr(sys,"frozen",False):raise ValueError("Installed dedicated IFC distribution source review runtime not qualified.")
    from src.infra.services.document_reader_process import execute_document_review
    payload,_,_=execute_document_review(archive,ident["source_sha256"],{"kind":"ifc_distribution_inventory"},suffix=".ifc",timeout=90)
    validate(payload)
    # Independently compare occurrence identity to existing primary projection.
    actual={(r[3][0],r[1],r[3][1] or "") for r in payload["categories"]["elements"]}
    expected={(r[0],r[1].upper(),r[2] or "") for r in primary}
    if actual!=expected or len(actual)!=len(primary):raise ValueError("Protected distribution occurrences differ from exact primary projection.")
    current,now,_,rows=_input(db,vid)
    if current!=plan or now!=entry or rows!=primary:raise ValueError("Source changed during distribution review.")
    # Individual raw category packets remain separate, and final complete
    # manifest is published only after every exact packet exists.
    packet_ids={}
    for k,v in payload["categories"].items():
        body={"entry":entry,"category":k,"rows":v,"row_sha256":digest(v),"count":len(v),"authority":"LITERAL_SOURCE_ONLY"}
        packet_ids[k]=_append(db,plan,"DISPOSITION","IFC_DISTRIBUTION_RAW_PACKET",0,body,digest([entry["input_sha256"],k]))
    body={"entry":entry,"packet_ids":packet_ids,"counts":payload["counts"],"payload_sha256":digest(payload),"schema":payload["schema"],"ifc_schema":payload["ifc_schema"],"reader_version":payload["reader_version"],"source_sha256":payload["source_sha256"],"authority":"LITERAL_SOURCE_ONLY"}
    rid=_append(db,plan,"DISPOSITION","IFC_DISTRIBUTION_SOURCE_REGISTER_COMPLETE",0,body,entry["input_sha256"])
    return read_register(db,vid,rid)

def read_register(db,vid,rid):
    plan,entry,_,_=_input(db,vid);ident=plan["source"]
    byid={r["receipt_id"]:r for r in _rows(db,ident)}
    rr=byid.get(rid)
    if not rr or rr["status"]!="IFC_DISTRIBUTION_SOURCE_REGISTER_COMPLETE" or rr["input_sha256"]!=entry["input_sha256"]:raise ValueError("Current complete source register unavailable.")
    b=rr["payload"]["body"]
    if b["entry"]!=entry or set(b["packet_ids"])!=set(FIELD_COUNTS):raise ValueError("Source register identity changed.")
    cats={}
    for k,i in b["packet_ids"].items():
        p=byid.get(i)
        if not p or p["status"]!="IFC_DISTRIBUTION_RAW_PACKET" or p["input_sha256"]!=digest([entry["input_sha256"],k]):raise ValueError("Incomplete current raw source packet set.")
        q=p["payload"]["body"]
        if q["category"]!=k or q["entry"]!=entry or q["row_sha256"]!=digest(q["rows"]) or q["count"]!=len(q["rows"]):raise ValueError("Current raw source packet changed.")
        cats[k]=q["rows"]
    actual={k:b[k] for k in ("schema","ifc_schema","reader_version","source_sha256","counts")}|{"categories":cats,"can_govern_truth":False}
    validate(actual)
    if digest(actual)!=b["payload_sha256"]:raise ValueError("Complete source register checksum differs.")
    return actual,rid,b["packet_ids"],ident

def snapshot(db,vid,rid=None):
    raw,rid,packets,ident=read_register(db,vid,rid) if rid else source_register(db,vid)
    cats=raw["categories"];elements={r[0]:r for r in cats["elements"]}
    props={r[0]:r for r in cats["system_values"]};psets={r[0]:r for r in cats["system_psets"]}
    types=defaultdict(list);containers=defaultdict(list);systems=defaultdict(list);ownership=defaultdict(list)
    for k,link in (("types",types),("containment",containers)):
        for r in cats[k]:
            for e in r[3][1]:
                if e in elements:link[e].append([r[0],r[3][2]])
    for r in cats["system_links"]:
        p=psets[r[3][2]]
        for e in r[3][1]:
            if e in elements:
                for prop in p[3][2]:systems[e].append({"relation_step":r[0],"pset_step":p[0],"property_step":prop,"name":props[prop][3][0],"literal":props[prop][3][2],"unit_step":props[prop][3][3]})
    for r in cats["ownership"]:ownership[r[3][2]].append([r[0],r[3][1]])
    rows=[]
    for n,r in elements.items():
        guid,name,description,object_type,tag=r[3]
        rows.append({"step":n,"guid":guid,"class":r[1],"name":name,"description":description,"object_type":object_type,"tag":tag,
                     "type_links":types[n],"container_links":containers[n],"system_properties":systems[n],"owned_port_links":ownership[n],
                     "formal_system_membership":"HELD_NOT_ESTABLISHED","source_statement_sha256":r[2]})
    counts={"components_by_class":dict(Counter(x["class"] for x in rows)),"components_without_direct_system_labels":sum(not x["system_properties"] for x in rows),"source_categories":raw["counts"]}
    result={"comparison_scope":METHOD,"source_register_receipt":rid,"source_packet_ids":packets,"row_register":rows,"source_categories":cats,"counts":counts,
            "summary":f'{len(rows)} authored distribution occurrences, {raw["counts"]["ports"]} ports, {raw["counts"]["connectivity"]} authored port connections. Source labels only; formal membership and operational topology held.',"approval_allowed":False}
    inputs=[{"file_version_id":vid,"source_path":ident["source_path"],"source_sha256":ident["source_sha256"],"location":"Original IFC STEP occurrences and direct relations, exact packet receipt "+rid,"authority":"SOURCE_REVIEW_ONLY"}]
    return result,inputs

def candidate_facts(db,pid,result,inputs):
    source=inputs[0];vid=source["file_version_id"];rid=result["source_register_receipt"]
    for r in result["row_register"]:
        location={"source_file":source["source_path"],"source_type":"ifc","element_id":r["guid"],"location_label":"IFC STEP #"+str(r["step"]),"source_register_receipt":rid,"step":r["step"],"system_properties":r["system_properties"]}
        fact_id="fact_distribution_source_"+digest([pid,vid,r["step"],rid])
        yield Fact(fact_id,pid,FACT_TYPE,"ifc_component_guid",r["guid"],{"file_version_id":vid},{"authority":"LITERAL_SOURCE_CANDIDATE"},ValueType.JSON,r["system_properties"],None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(vid,location,"deterministic")],db._ts(),db._ts())

def validate_saved(db,pid,q,work):
    old=work["result"];vid=work["inputs"][0]["file_version_id"]
    new,inputs=snapshot(db,vid,old["source_register_receipt"])
    if new!=old or inputs!=work["inputs"]:raise ValueError("Current distribution source evidence changed.")
    expected={f.fact_id:f for f in candidate_facts(db,pid,new,inputs)}
    actual={r[0]:r for r in db.execute("SELECT f.fact_id,f.status,f.value_json,f.subject_id,f.method_id,i.location_json,i.input_kind FROM facts f JOIN fact_inputs i ON i.fact_id=f.fact_id WHERE f.project_id=? AND f.fact_type=? AND i.file_version_id=?",(pid,FACT_TYPE,vid))}
    if not set(expected)<=set(actual):raise ValueError("Current source candidate register withdrawn or incomplete.")
    for n,f in expected.items():
        row=actual[n]
        if (row[1]!="CANDIDATE" or json.loads(row[2])!=f.value or row[3]!=f.subject_id or row[4]!=METHOD or json.loads(row[5])!=f.inputs[0].location or row[6]!="deterministic"):raise ValueError("Current source candidate identity, value or review status differs.")

def run(db,g,pid,q,vid):
    ctx=get_engineering_context(db,pid)
    task=EngineeringRequest(db,pid,q,global_db=g,journey="SCOPE",intent=METHOD,deliverable="Authored distribution equipment and relationship register",allowed_tools=(),max_calls=0)
    result=None;inputs=[]
    def finish(state,reason):
        work={"run_id":task.run_id,"project_id":pid,"phase":(ctx or {}).get("stage"),"engineering_context":ctx,"formula_id":METHOD,"state":state,"reason":reason,"inputs":inputs,"references":[],"tool_results":[],"result":result,"can_govern_truth":False}
        task.finish(state,work,classification="REVIEW_ONLY" if result else "UNRESOLVED",holds=HOLDS if result else [reason])
        response={"answer":reason+("\n"+result["summary"] if result else ""),"mode":"answered" if result else "refused","supporting_only":True,"engineering_work_run":work,"citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"]} for i in inputs]}
        if result:
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,g,pid,task.run_id,project_output="Working")
            except (ValueError,OSError,TypeError,KeyError) as exc:response["answer"]+="\nDraft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Set current project engineering context.")
    task.advance("CONTEXT_RESOLVED",context=ctx);task.advance("METHOD_SELECTED",method={"procedure":"SCOPE","algorithm":"Exact whole selected IFC2X3 distribution component and authored direct relationship register, no inferred topology."})
    try:
        result,inputs=snapshot(db,vid)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY")
        task.advance("EXECUTING")
        fs=list(candidate_facts(db,pid,result,inputs));FactRepository(db).save_facts(fs)
        validate_saved(db,pid,q,{"result":result,"inputs":inputs})
        task.advance("CHECKED",checks=[{"check":"Exact source packet identities and separate candidate occurrence observations","status":"PASS","count":len(fs)}])
    except (ValueError,OSError,TypeError,KeyError,RuntimeError) as exc:
        result=None;return finish("HOLD",str(exc))
    return finish("PROPOSED","Draft source register prepared; engineer review required.")

def review_fact(db,fact,result):
    try:
        row=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if fact["status"]!="CANDIDATE" or len(row)!=1 or row[0][2]!="deterministic":raise ValueError("Current review-only candidate required.")
        vid,raw,_=row[0];loc=json.loads(raw);rid=loc["source_register_receipt"]
        snapshot_result,inputs=snapshot(db,vid,rid)
        expected=next(f for f in candidate_facts(db,db.project_id,snapshot_result,inputs) if f.fact_id==fact["fact_id"])
        if loc!=expected.inputs[0].location or json.loads(fact["value_json"])!=expected.value or fact["subject_id"]!=expected.subject_id:raise ValueError("Source observation changed.")
        result.update(status="REVIEW_ONLY",reason="EXACT_AUTHORED_DISTRIBUTION_SYSTEM_PROPERTY_SOURCE",unique_matching_hashes=1,matches=[{"relation":"AUTHORED_SYSTEM_PROPERTY_SOURCE_ONLY","source_path":inputs[0]["source_path"],"file_version_id":vid,"page_no":None,"location_label":loc["location_label"],"literal":canonical_json(expected.value)}])
    except (ValueError,OSError,TypeError,KeyError,RuntimeError,StopIteration):result["reason"]="DISTRIBUTION_SOURCE_OR_CANDIDATE_CHANGED"
    return result

def canonical_json(value):return json.dumps(value,ensure_ascii=False,sort_keys=True)
