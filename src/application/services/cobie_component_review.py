"""Exact selected component GUID/type source comparison, not asset acceptance.

Reuse native IFC direct type source receipts and existing exact COBie worksheet
binding, then separately record one candidate assertion per source plus explicit
unresolved conflict for same entity/attribute. No model-supplied numbers, no
name matching, no inferred room, no choice of governing type.
"""
import hashlib,json,re,sys
from collections import Counter,defaultdict
from src.application.services.cobie_space_review import _literal_sheet,GUID
from src.application.services.engineering_boq_workflow import _source,_identity
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.source_recovery import _source as source_ident,_append,_rows,digest
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType,Link,LinkStatus
from src.domain.facts.repository import FactRepository
from src.infra.persistence.original_archive import sha256_file,current_mounted_source_matches
METHOD="COBIE_COMPONENT_DIRECT_TYPE_REVIEW_V1"
FACT_TYPE="project.observation.cobie_component_type_reference"
COMMAND=re.compile(r'^Review COBie components of class (Ifc[A-Z][A-Za-z0-9]{1,79}) in "([^"\r\n]+\.xlsx)" against IFC "([^"\r\n]+\.ifc)"\.?$',re.I)
def intent(q):return bool(COMMAND.fullmatch(q.strip()))

def native_inventory(db,vid,cls):
    ident,archive,meta=source_ident(db,vid)
    if ident["file_ext"]!=".ifc":raise ValueError("Select exact native IFC source.")
    rawmeta=meta.get("ifc_component_type_identity_evidence") or {}
    if rawmeta.get("status")!="LITERAL_DIRECT_TYPE_IDENTITIES_RETAINED":raise ValueError("Native component direct-type source evidence held; refresh extraction under current source reader.")
    records=db.execute("SELECT element_id,entity_type,name,raw_properties_json FROM ifc_elements WHERE file_version_id=? AND entity_type=? ORDER BY element_id",(vid,cls)).fetchall()
    expected={}
    for r in records:
        obs=[x["native_component_type_evidence"] for x in json.loads(r["raw_properties_json"]).values() if "native_component_type_evidence" in x]
        if len(obs)!=1 or obs[0]["guid"]!=r["element_id"] or obs[0]["class"]!=r["entity_type"] or (obs[0]["name"] and obs[0]["name"]!=r["name"]):raise ValueError("Stored component type identity differs from native row.")
        expected[r["element_id"]]=obs[0]
    if not expected or len(expected)>1500:raise ValueError("Selected class missing or exceeds bounded whole-class review (1500).")
    if getattr(sys,"frozen",False):
        # Frozen reader already runs in the existing app-owned isolated
        # CPython IFC worker. Never import an unvetted native DLL in GUI.
        from src.engine.extractors.ifc_extractor import IFCExtractor
        res=IFCExtractor().extract(str(archive))
        if not res.success:raise ValueError("Protected IFC source reinspection unavailable.")
        fresh={r["data"]["ElementId"]:r["data"]["NativeComponentTypeEvidence"] for r in res.records if r["type"]=="ifc_element_metadata" and r["data"].get("EntityType")==cls and "NativeComponentTypeEvidence" in r["data"]}
    else:
        from src.infra.services.document_reader_process import execute_document_review
        payload,_,_=execute_document_review(archive,ident["source_sha256"],{"kind":"ifc_component_types","entity_class":cls},suffix=".ifc",timeout=90)
        fresh=payload["rows"]
    if fresh!=expected or sha256_file(archive)!=ident["source_sha256"]:raise ValueError("Independent protected native component source differs from persisted exact records.")
    current,_,_=source_ident(db,vid)
    if current!=ident:raise ValueError("Current IFC extraction changed.")
    entry={"state":"EXPLICIT_NATIVE_COMPONENT_TYPE_REINSPECTION","entity_class":cls,"native_identity_count":len(expected),"page":0,"input_sha256":digest([ident,cls,expected])}
    plan={"source":ident,"assessment_sha256":digest([ident,[entry]])}
    rid=_append(db,plan,"DISPOSITION","EXACT_NATIVE_COMPONENT_TYPE_REINSPECTED",0,{"entry":entry,"rows":expected,"selected_skill":"EXACT_NATIVE_COMPONENT_TYPE_REINSPECTION"},entry["input_sha256"])
    return expected,rid

def snapshot(db,pid,q):
    m=COMMAND.fullmatch(q.strip())
    if not m:raise ValueError("Choose exact component class, workbook and IFC.")
    cls,workbook,model=m.groups()
    wr,wa=_source(db,pid,workbook,"xlsx",allow_partial_workbook_review=True)
    ir,_=_source(db,pid,model,"ifc",allow_partial_ifc_space_review=True)
    components,cc=_literal_sheet(db,pid,workbook,wr,wa,"Component",("Name","TypeName","ExtObject","ExtIdentifier"),cls)
    types,tc=_literal_sheet(db,pid,workbook,wr,wa,"Type",("Name","ExtObject","ExtIdentifier"))
    native,rid=native_inventory(db,ir["file_version_id"],cls)
    ids=Counter(r["values"]["ExtIdentifier"] for r in components if GUID.fullmatch(r["values"]["ExtIdentifier"]))
    types_by_name=defaultdict(list)
    for t in types:types_by_name[t["values"]["Name"]].append(t)
    rows=[];counts=Counter();states=Counter()
    for c in components:
        v=c["values"];g=v["ExtIdentifier"];n=native.get(g);ts=types_by_name[v["TypeName"]]
        state="HOLD_NO_MODEL_GUID" if not GUID.fullmatch(g) else "HOLD_DUPLICATE_REGISTER_GUID" if ids[g]!=1 else "HOLD_NOT_FOUND_IN_SELECTED_MODEL_CLASS" if n is None else "EXACT_GUID_CANDIDATE"
        check="HOLD"
        if state=="EXACT_GUID_CANDIDATE" and len(ts)==len(n["type"])==1:
            t=ts[0]["values"];link=n["type"][0]
            if GUID.fullmatch(t["ExtIdentifier"]) and t["ExtObject"].casefold()==link["target_class"].casefold():check="AGREES" if t["ExtIdentifier"]==link["target_guid"] else "DIFFERS"
        counts[check]+=1;states[state]+=1
        rows.append({**c,"state":state,"native":n if state=="EXACT_GUID_CANDIDATE" else None,"type_rows":ts,"field_checks":{"type":check}})
    result={"comparison_scope":METHOD,"entity_class":cls,"row_register":rows,"counts":{"states":dict(states),"field_checks":{"type":{k:counts[k] for k in ("AGREES","DIFFERS","HOLD")}}},"native_component_count":len(native),"native_reinspection_receipt_id":rid,"worksheet_receipts":[cc,tc],"unlisted_model_ids":sorted(set(native)-set(ids)),"issues":[{"row":r["row"],"state":r["state"],"field_checks":r["field_checks"]} for r in rows if r["field_checks"]["type"]!="AGREES"],"can_govern_truth":False,"approval_allowed":False}
    result["summary"]=f'{len(rows)} declared {cls} component rows; {states["EXACT_GUID_CANDIDATE"]} exact GUID candidates. {counts["AGREES"]} direct type GUID agreements, {counts["DIFFERS"]} explicit differing type GUID references, {counts["HOLD"]} held. Neither source is selected as governing; no inferred room or operating acceptance.'
    inputs=[_identity(wr,"COBie Component/Type","Complete selected class rows and exact Type worksheet references","Declared source GUID and type reference; literal source only."),_identity(ir,"IFC direct type references",cls+" / IfcRelDefinesByType","Exact selected native GUID and direct STEP relationship; protected raw receipt "+rid)]
    return result,inputs

def facts(db,pid,q,result,inputs):
    for r in result["row_register"]:
        if r["field_checks"]["type"] not in ("AGREES","DIFFERS"):continue
        v=r["values"];g=v["ExtIdentifier"];t=r["type_rows"][0];n=r["native"];a=n["type"][0]
        # Two separately sourced assertions share only explicitly exact
        # same occurrence GUID + direct type attribute; no name matching.
        for i,(val,loc) in enumerate(((t["values"]["ExtIdentifier"],{"query":q,"source_lane":"COBIE_TYPE_REFERENCE","sheet":"Component","row":r["row"],"component_cells":r["cells"],"type_row":t,"component_guid":g,"pair_source_sha256":[x["source_sha256"] for x in inputs]}),(a["target_guid"],{"query":q,"source_lane":"IFC_TYPE_REFERENCE","component_guid":g,"native":n,"raw_reinspection_receipt_id":result["native_reinspection_receipt_id"],"pair_source_sha256":[x["source_sha256"] for x in inputs]}))):
            loc.update(source_file=inputs[i]["source_path"],location_label=("Component row "+str(r["row"])+" / Type row "+str(t["row"])) if i==0 else "IFC STEP #"+str(n["step_id"])+" / type relation #"+str(a["relationship_step"]))
            fid="fact_component_type_"+digest([pid,g,val,inputs[i]["file_version_id"],loc])
            yield Fact(fid,pid,FACT_TYPE,"ifc_component_guid",g,{"file_version_id":inputs[i]["file_version_id"]},{"authority":"AUTHORED_RELATION_CONFLICT_REVIEW_ONLY"},ValueType.TEXT,val,None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(inputs[i]["file_version_id"],loc,"deterministic")],db._ts(),db._ts())

def signature(f):
    return {"fact_id":f.fact_id,"project_id":f.project_id,"subject_id":f.subject_id,"fact_type":f.fact_type,"subject_kind":f.subject_kind,"unit":f.unit,"value":f.value,"status":"CANDIDATE","confidence":1.0,"method_id":METHOD,"inputs":[{"file_version_id":i.file_version_id,"location":i.location,"input_kind":i.input_kind} for i in f.inputs]}

def verify_one(db,pid,f):
        cur=db.execute("SELECT status,fact_type,method_id,value_json FROM facts WHERE project_id=? AND fact_id=?",(pid,f.fact_id)).fetchone()
        loc=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(f.fact_id,)).fetchall()
        if not cur or tuple(cur)!=("CANDIDATE",FACT_TYPE,METHOD,f.value) or {(x[0],canonical(json.loads(x[1])),x[2]) for x in loc}!={(v.file_version_id,canonical(v.location),v.input_kind) for v in f.inputs}:raise ValueError("Component type candidate assertion or exact source changed/withdrawn.")
def verify_facts(db,pid,q,result,inputs):
    for f in facts(db,pid,q,result,inputs):verify_one(db,pid,f)

def current_conflict(db,row,cache):
    try:
        values=json.loads(row["values_json"])
        if len(values)!=2 or values[0]["value"]==values[1]["value"]:return False
        versions=set()
        for v in values:
            f=db.execute("SELECT status,value_json,fact_type,subject_id FROM facts WHERE fact_id=? AND project_id=?",(v["fact_id"],row["project_id"])).fetchone()
            if not f or tuple(f)!=("CANDIDATE",v["value"],FACT_TYPE,row["subject_id"]):return False
            if len(v["inputs"])!=1:return False
            i=v["inputs"][0];vid=i["file_version_id"];versions.add(vid)
            inp=db.execute("SELECT location_json,input_kind FROM fact_inputs WHERE fact_id=? AND file_version_id=?",(v["fact_id"],vid)).fetchone()
            if not inp or inp[1]!=i["input_kind"] or json.loads(inp[0])!=i["location"]:return False
            if vid not in cache:
                try:cache[vid]=source_ident(db,vid)[0]
                except (ValueError,OSError,TypeError,KeyError):cache[vid]=False
            if not cache[vid]:return False
            loc=i["location"]
            if loc.get("source_lane")=="IFC_TYPE_REFERENCE":
                rid=loc["raw_reinspection_receipt_id"];key=("receipt",rid)
                if key not in cache:
                    rr=[r for r in _rows(db,cache[vid]) if r["receipt_id"]==rid and r["status"]=="EXACT_NATIVE_COMPONENT_TYPE_REINSPECTED"]
                    cache[key]=rr[0]["payload"]["body"]["rows"] if len(rr)==1 else None
                n=(cache[key] or {}).get(row["subject_id"])
                if n!=loc.get("native") or not n or len(n["type"])!=1 or n["type"][0]["target_guid"]!=v["value"]:return False
                # The source-only receipt and persisted component projection
                # must agree even if an unchanged original file still exists.
                p=db.execute("SELECT raw_properties_json FROM ifc_elements WHERE file_version_id=? AND element_id=?",(vid,row["subject_id"])).fetchone()
                if not p or [x["native_component_type_evidence"] for x in json.loads(p[0]).values() if "native_component_type_evidence" in x]!=[n]:return False
            elif loc.get("source_lane")=="COBIE_TYPE_REFERENCE":
                def cell(c):
                    from openpyxl.utils import column_index_from_string
                    x=db.execute("SELECT raw_data_json FROM register_rows WHERE file_version_id=? AND row_id=?",(vid,c["register_row_id"])).fetchone()
                    if not x:raise ValueError("Original registered type cell missing")
                    col=re.match(r"[A-Z]+",c["cell"]).group();return json.loads(x[0]).get("col_"+str(column_index_from_string(col)))
                c=loc["component_cells"];t=loc["type_row"]
                if cell(c["ExtIdentifier"])!=row["subject_id"] or cell(c["TypeName"])!=t["values"]["Name"] or any(cell(t["cells"][k])!=value for k,value in t["values"].items()) or t["values"]["ExtIdentifier"]!=v["value"]:return False
            else:return False
        return len(versions)==2
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OSError):return False

def _conflict_rows(db,pid,fs):
    from src.domain.intelligence.conflict_detector import detect_and_store_conflicts
    conflicts=detect_and_store_conflicts(db,pid,[signature(f) for f in fs])
    return conflicts

def validate_saved(db,pid,q,work):
    result,inputs=snapshot(db,pid,q)
    if result!=work["result"] or inputs!=work["inputs"]:raise ValueError("Component type source evidence changed.")
    verify_facts(db,pid,q,result,inputs)

def review_fact(db,fact,result):
    try:
        locs=db.execute("SELECT location_json FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if len(locs)!=1 or fact["status"]!="CANDIDATE":raise ValueError("Current source observation required")
        q=json.loads(locs[0][0])["query"];r,inputs=snapshot(db,db.project_id,q)
        f=next(x for x in facts(db,db.project_id,q,r,inputs) if x.fact_id==fact["fact_id"]);verify_one(db,db.project_id,f);i=f.inputs[0]
        src=next(v for v in inputs if v["file_version_id"]==i.file_version_id)
        result.update(status="REVIEW_ONLY",reason="EXACT_AUTHORED_COMPONENT_TYPE_REFERENCE",unique_matching_hashes=1,matches=[{"relation":i.location["source_lane"],"source_path":src["source_path"],"file_version_id":i.file_version_id,"page_no":None,"location_label":src["location"],"literal":f.value}])
    except (ValueError,OSError,TypeError,KeyError,RuntimeError,StopIteration):result["reason"]="COMPONENT_TYPE_SOURCE_OR_CANDIDATE_CHANGED"
    return result

def run(db,g,pid,q):
    ctx=get_engineering_context(db,pid);task=EngineeringRequest(db,pid,q,global_db=g,journey="SCOPE",intent=METHOD,deliverable="COBie / IFC direct component type reference comparison",allowed_tools=(),max_calls=0)
    result=None;inputs=[]
    def finish(state,reason):
        work={"run_id":task.run_id,"project_id":pid,"phase":(ctx or {}).get("stage"),"engineering_context":ctx,"formula_id":METHOD,"state":state,"reason":reason,"inputs":inputs,"references":[],"tool_results":[],"result":result,"can_govern_truth":False}
        task.finish(state,work,classification="REVIEW_ONLY" if result else "UNRESOLVED",holds=[reason] if not result else ["Different direct authored type references; no governing source, room, as-built or engineering acceptance."])
        response={"answer":reason+("\n"+result["summary"] if result else ""),"mode":"answered" if result else "refused","supporting_only":True,"engineering_work_run":work,"citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"]} for i in inputs]}
        if result:
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,g,pid,task.run_id,project_output="Working")
            except (ValueError,OSError,TypeError,KeyError) as exc:response["answer"]+="\nDraft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Set current project engineering context.")
    task.advance("CONTEXT_RESOLVED",context=ctx);task.advance("METHOD_SELECTED",method={"procedure":"SCOPE","algorithm":"Exact occurrence GUID, direct authored type association vs COBie referenced Type GUID. No inferred subject, room or authority."})
    try:
        result,inputs=snapshot(db,pid,q);task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY")
        task.advance("EXECUTING")
        fs=list(facts(db,pid,q,result,inputs));FactRepository(db).save_facts(fs);verify_facts(db,pid,q,result,inputs)
        conflicts=_conflict_rows(db,pid,fs)
        if len(conflicts)!=result["counts"]["field_checks"]["type"]["DIFFERS"]:raise ValueError("Exact source conflict register incomplete or previously withdrawn.")
        task.advance("CHECKED",checks=[{"check":"Original source type-reference identities and unresolved differing references","status":"PASS","count":len(conflicts)}])
    except (ValueError,OSError,TypeError,KeyError,RuntimeError) as exc:
        result=None;return finish("HOLD",str(exc))
    return finish("PROPOSED","Exact source comparison recorded; review both references before any asset decision.")
