"""Exact IFC/COBie space-register review, not as-built or O&M certification."""
import json,re
from collections import Counter,defaultdict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from src.application.services.engineering_boq_workflow import _source,_workbook_review,_identity
from src.application.services.workbook_cell_evidence import bind_selected_cells
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
from src.infra.persistence.original_archive import sha256_file

COMMAND=re.compile(r'^Review COBie spaces in "([^"\r\n]+\.xlsx)" against IFC "([^"\r\n]+\.ifc)"\.?$',re.I)
DOOR_COMMAND=re.compile(r'^Review COBie doors in "([^"\r\n]+\.xlsx)" against IFC "([^"\r\n]+\.ifc)"\.?$',re.I)
DOOR_METHOD="cobie_door_exact_identity_review_v1"
DOOR_FACT="project.observation.cobie_door_reconciliation"
FACT_TYPE="project.observation.cobie_space_reconciliation"
METHOD="cobie_space_exact_identity_review_v1"
GUID=re.compile(r"[0-3][0-9A-Za-z_$]{21}")

def intent(query):
    from src.application.services.quantity_register_review import intent as quantity_intent
    from src.application.services.cobie_component_review import intent as component_intent
    return bool(COMMAND.fullmatch(query.strip()) or DOOR_COMMAND.fullmatch(query.strip()) or quantity_intent(query) or component_intent(query))

def _sheet(db,project,source,row,archive,sheet,fields):
    """Read physical row inventory, then use established exact-cell binding
    for every required field on every authored row; never infer absent rows."""
    from openpyxl.utils import get_column_letter
    native=_workbook_review(archive,"workbook_rows",sheet)
    headers=native["headers"];norm=[str(x or "").strip().casefold() for x in headers]
    if any(norm.count(k.casefold())!=1 for k in fields):raise ValueError("Missing or ambiguous COBie worksheet header: "+sheet)
    cols={key:get_column_letter(norm.index(key.casefold())+1) for key in fields}
    observed=[r[0] for r in native["rows"]]
    if not observed or len(observed)>1500:raise ValueError("COBie worksheet scope missing or exceeds 1500 authored data rows.")
    dbrows=[r[0] for r in db.execute("SELECT row_index FROM register_rows WHERE file_version_id=? AND sheet_name=? ORDER BY row_index",(row["file_version_id"],sheet))]
    if dbrows!=[1,*observed]:raise ValueError("Persisted COBie worksheet row inventory differs from original: "+sheet)
    addresses=[col+str(n) for n in [1,*observed] for col in cols.values()]
    cells={};part=None
    for start in range(0,len(addresses),450):
        receipt=bind_selected_cells(db,project,source,sheet,addresses[start:start+450])
        if part is not None and receipt["part"]!=part:raise ValueError("Workbook source worksheet part changed.")
        part=receipt["part"];cells.update(receipt["cells"])
    for k,col in cols.items():
        if cells[col+"1"]["value"].strip().casefold()!=k.casefold():raise ValueError("COBie exact header mismatch.")
    results=[]
    for n in observed:
        values={};positions={}
        for k,col in cols.items():
            c=cells[col+str(n)]
            if c["formula"] is not None or type(c["value"]) is not str:
                raise ValueError("COBie identity field is not a literal text value: "+sheet+"!"+col+str(n))
            values[k]=c["value"]
            positions[k]={"cell":col+str(n),"register_row_id":c["register_row_id"]}
        results.append({"row":n,"values":values,"cells":positions})
    return results,{"sheet":sheet,"part":part,"verified_cells":len(cells),"data_rows":len(results),"header_cells":{k:v+"1" for k,v in cols.items()}}

@lru_cache(maxsize=2)
def _source_space_receipt(archive,digest):
    """Same installed IFC reader, bounded retained class receipt only.
    Cache is per immutable archived SHA; each call rechecks actual bytes
    and the current database projection (not the cached project DB)."""
    from src.engine.extractors.ifc_extractor import IFCExtractor
    source=IFCExtractor().extract(str(archive))
    if not source.success or sha256_file(archive)!=digest:raise ValueError("Exact IFC source could not be re-read by the existing reader.")
    expected={}
    for record in source.records:
        d=record["data"]
        if record["type"]=="ifc_element_metadata" and "NativeSpaceEvidence" in d:
            key=d["ElementId"]
            if not GUID.fullmatch(key) or key in expected:raise ValueError("Duplicate or invalid space GUID in selected native model.")
            expected[key]=d["NativeSpaceEvidence"]
    if not expected or len(expected)>1500:raise ValueError("Native space evidence missing or exceeds bounded scope.")
    return expected

def _spaces(db,project,source):
    row,archive=_source(db,project,source,"ifc",allow_partial_ifc_space_review=True)
    if sha256_file(archive)!=row["sha256"]:raise ValueError("IFC archive changed.")
    expected=_source_space_receipt(str(archive),row["sha256"])
    if sha256_file(archive)!=row["sha256"]:raise ValueError("IFC archive changed during verification.")
    persisted=db.execute("SELECT element_id,name,raw_properties_json FROM ifc_elements WHERE file_version_id=? AND entity_type='IfcSpace'",(row["file_version_id"],)).fetchall()
    if {r[0] for r in persisted}!=set(expected):raise ValueError("IFC space source and persisted identities differ.")
    for r in persisted:
        records=[x["native_space_evidence"] for x in json.loads(r[2]).values() if "native_space_evidence" in x]
        if records!=[expected[r[0]]] or r[1]!=expected[r[0]]["name"]:
            raise ValueError("Persisted native space identity evidence differs; refresh exact model extraction.")
    return row,expected

def reconcile(space_rows,floor_rows,native):
    floors=defaultdict(list)
    for f in floor_rows:floors[f["values"]["Name"]].append(f)
    ids=Counter(r["values"]["ExtIdentifier"] for r in space_rows if GUID.fullmatch(r["values"]["ExtIdentifier"]))
    out=[];checks=Counter();states=Counter()
    for r in space_rows:
        v=r["values"];guid=v["ExtIdentifier"];fs=floors[v["FloorName"]]
        obj=native.get(guid)
        state=("HOLD_NO_MODEL_GUID" if not GUID.fullmatch(guid) else "HOLD_DUPLICATE_REGISTER_GUID" if ids[guid]!=1 else
               "HOLD_NOT_FOUND_IN_SELECTED_MODEL_SPACE_SCOPE" if not obj else "HOLD_CLASS_DIFFERS" if v["ExtObject"].casefold()!=obj["class"].casefold() else "EXACT_GUID_CANDIDATE")
        compared={}
        if state=="EXACT_GUID_CANDIDATE":
            parents=obj["parents"]
            compared["name"]="AGREES" if v["Name"]==obj["name"] else "DIFFERS"
            compared["description"]="AGREES" if v["Description"]==obj["long_name"] else "DIFFERS"
            compared["floor"]="HOLD"
            if len(fs)==1 and len(parents)==1 and parents[0]["parent_class"]=="IfcBuildingStorey" and fs[0]["values"]["ExtObject"].casefold()=="ifcbuildingstorey" and GUID.fullmatch(fs[0]["values"]["ExtIdentifier"]):
                compared["floor"]="AGREES" if fs[0]["values"]["ExtIdentifier"]==parents[0]["parent_guid"] else "DIFFERS"
        states[state]+=1;checks.update((k,value) for k,value in compared.items())
        out.append({**r,"state":state,"native":obj if state=="EXACT_GUID_CANDIDATE" else None,"floor_rows":fs,"field_checks":compared})
    counts={"states":dict(states),"field_checks":{k:{x:checks[k,x] for x in ("AGREES","DIFFERS","HOLD")} for k in ("name","description","floor")}}
    return out,counts

def _literal_sheet(db,project,source,row,archive,sheet,fields,declared_class=None):
    """Verify every physical row and selector against the original; only the
    requested class contributes candidate rows. No unverified class filtering."""
    from openpyxl.utils import get_column_letter
    native=_workbook_review(archive,"workbook_rows",sheet,fields)
    headers=native["headers"];norm=[str(x or "").strip().casefold() for x in headers]
    if any(norm.count(k.casefold())!=1 for k in fields):raise ValueError("Missing or ambiguous exact COBie headers.")
    cols={key:norm.index(key.casefold()) for key in fields}
    persisted=db.execute("SELECT row_index,row_id,raw_data_json FROM register_rows WHERE file_version_id=? AND sheet_name=? ORDER BY row_index",(row["file_version_id"],sheet)).fetchall()
    if [p[0] for p in persisted]!=[1,*[r[0] for r in native["rows"]]]:raise ValueError("COBie row inventory differs from original.")
    register={p[0]:(p[1],json.loads(p[2])) for p in persisted}
    for k,c in cols.items():
        if register[1][1].get(f"col_{c+1}")!=headers[c]:raise ValueError("Persisted header differs from original.")
    results=[];cell_count=len(cols)
    for n,values in native["rows"]:
        rid,raw=register[n]
        # Validate class for EVERY authored row, including those not reviewed.
        if declared_class is not None:
            c=cols["ExtObject"]
            if raw.get(f"col_{c+1}")!=values[c]:raise ValueError("Persisted component class differs from original.")
            cell_count+=1
            if values[c]!=declared_class:continue
        v={};positions={}
        for k,c in cols.items():
            if raw.get(f"col_{c+1}")!=values[c]:raise ValueError("Persisted literal field differs from original.")
            if values[c] is not None and type(values[c]) is not str:raise ValueError("Selected identity field is not literal text or blank.")
            v[k]=values[c] if values[c] is not None else "";positions[k]={"cell":get_column_letter(c+1)+str(n),"register_row_id":rid}
            cell_count+=int(declared_class is None or k!="ExtObject")
        results.append({"row":n,"values":v,"cells":positions})
    if not results or len(results)>1500:raise ValueError("Selected COBie identity population missing or exceeds review limit.")
    return results,{"sheet":sheet,"part":native["part"],"verified_cells":cell_count,"data_rows":len(results),
        "source_data_rows":len(native["rows"]),"selected_class":declared_class,"header_cells":{k:get_column_letter(c+1)+"1" for k,c in cols.items()}}

@lru_cache(maxsize=2)
def _source_door_receipt(archive,digest):
    from src.engine.extractors.ifc_extractor import IFCExtractor
    source=IFCExtractor().extract(str(archive))
    if not source.success or sha256_file(archive)!=digest:raise ValueError("Exact IFC source could not be re-read.")
    expected={}
    for record in source.records:
        d=record["data"]
        if record["type"]=="ifc_element_metadata" and "NativeDoorEvidence" in d:
            key=d["ElementId"]
            if not GUID.fullmatch(key) or key in expected:raise ValueError("Duplicate or invalid door GUID.")
            expected[key]=d["NativeDoorEvidence"]
    if not expected or len(expected)>1500:raise ValueError("Native door evidence missing or exceeds bounded review.")
    return expected

def _doors(db,project,source):
    row,archive=_source(db,project,source,"ifc",allow_partial_ifc_space_review=True)
    expected=_source_door_receipt(str(archive),row["sha256"])
    if sha256_file(archive)!=row["sha256"]:raise ValueError("IFC archive changed during review.")
    persisted=db.execute("SELECT element_id,name,raw_properties_json FROM ifc_elements WHERE file_version_id=? AND entity_type='IfcDoor'",(row["file_version_id"],)).fetchall()
    if {r[0] for r in persisted}!=set(expected):raise ValueError("IFC door original and persisted identities differ.")
    for r in persisted:
        records=[x["native_door_evidence"] for x in json.loads(r[2]).values() if "native_door_evidence" in x]
        if records!=[expected[r[0]]] or r[1]!=expected[r[0]]["name"]:raise ValueError("Persisted native door relation evidence differs.")
    return row,expected

def reconcile_doors(component_rows,type_rows,space_rows,native):
    types=defaultdict(list);spaces=defaultdict(list)
    for r in type_rows:types[r["values"]["Name"]].append(r)
    for r in space_rows:spaces[r["values"]["Name"]].append(r)
    ids=Counter(r["values"]["ExtIdentifier"] for r in component_rows if GUID.fullmatch(r["values"]["ExtIdentifier"]))
    result=[];checks=Counter();states=Counter()
    for r in component_rows:
        v=r["values"];g=v["ExtIdentifier"];n=native.get(g)
        state=("HOLD_NO_MODEL_GUID" if not GUID.fullmatch(g) else "HOLD_DUPLICATE_REGISTER_GUID" if ids[g]!=1 else
               "HOLD_NOT_FOUND_IN_SELECTED_MODEL_DOOR_SCOPE" if not n else "EXACT_GUID_CANDIDATE")
        tr=types[v["TypeName"]];tokens=[x.strip() for x in v["Space"].split(",")];sr=[spaces[x] for x in tokens]
        compared={}
        if state=="EXACT_GUID_CANDIDATE":
            compared["name"]="AGREES" if v["Name"]==n["name"] else "DIFFERS"
            compared["type"]="HOLD"
            if len(tr)==len(n["type"])==1:
                t=tr[0]["values"];target=n["type"][0]
                if GUID.fullmatch(t["ExtIdentifier"]) and t["ExtObject"].casefold()==target["target_class"].casefold():
                    compared["type"]="AGREES" if t["ExtIdentifier"]==target["target_guid"] else "DIFFERS"
            compared["space"]="HOLD"
            # Only explicit IfcRelSpaceBoundary; never treat a storey as room.
            if all(len(s)==1 and s[0]["values"]["ExtObject"].casefold()=="ifcspace" and GUID.fullmatch(s[0]["values"]["ExtIdentifier"]) for s in sr) and n["boundary"] and all(x["target_class"]=="IfcSpace" for x in n["boundary"]):
                compared["space"]="AGREES" if {s[0]["values"]["ExtIdentifier"] for s in sr}=={x["target_guid"] for x in n["boundary"]} else "DIFFERS"
        states[state]+=1;checks.update((k,value) for k,value in compared.items())
        result.append({**r,"state":state,"native":n if state=="EXACT_GUID_CANDIDATE" else None,"type_rows":tr,"space_rows":sr,"field_checks":compared})
    return result,{"states":dict(states),"field_checks":{k:{x:checks[k,x] for x in ("AGREES","DIFFERS","HOLD")} for k in ("name","type","space")}}

def door_snapshot(db,project,query):
    workbook,model=DOOR_COMMAND.fullmatch(query.strip()).groups()
    wr,wa=_source(db,project,workbook,"xlsx",allow_partial_workbook_review=True)
    components,cc=_literal_sheet(db,project,workbook,wr,wa,"Component",("Name","TypeName","Space","Description","ExtObject","ExtIdentifier"),"IfcDoor")
    types,tc=_literal_sheet(db,project,workbook,wr,wa,"Type",("Name","ExtObject","ExtIdentifier"))
    spaces,sc=_literal_sheet(db,project,workbook,wr,wa,"Space",("Name","ExtObject","ExtIdentifier"))
    ir,native=_doors(db,project,model);rows,counts=reconcile_doors(components,types,spaces,native)
    exact=counts["states"].get("EXACT_GUID_CANDIDATE",0);c=counts["field_checks"]
    summary=f'{len(rows)} declared COBie door rows; {exact} exact model GUID candidates, {len(rows)-exact} identity holds. Type GUID differences {c["type"]["DIFFERS"]}, type holds {c["type"]["HOLD"]}; explicit room-boundary differences {c["space"]["DIFFERS"]}, room holds {c["space"]["HOLD"]}. Different naming fields are literal observations, not proof of a defect. Engineer review only.'
    result={"comparison_scope":DOOR_METHOD,"summary":summary,"row_register":rows,"counts":counts,"native_door_count":len(native),
            "worksheet_receipts":[cc,tc,sc],"issues":[{"row":r["row"],"state":r["state"],"field_checks":r["field_checks"]} for r in rows if r["state"]!="EXACT_GUID_CANDIDATE" or any(v!="AGREES" for v in r["field_checks"].values())],
            "can_govern_truth":False,"approval_allowed":False}
    inputs=[_identity(wr,"COBie Component/Type/Space","Component declared IfcDoor; Type and Space worksheets","Exact declared class inventory and literal identity fields checked against originals."),
        _identity(ir,"IFC door identity","IfcDoor / direct authored type, container and space boundaries","Exact GUID and direct native STEP relations; no inferred room.")]
    return result,inputs


def snapshot(db,project,query):
    if DOOR_COMMAND.fullmatch(query.strip()):return door_snapshot(db,project,query)
    m=COMMAND.fullmatch(query.strip())
    if not m:raise ValueError("Select exact COBie workbook and IFC model.")
    workbook,model=m.groups()
    wr,wa=_source(db,project,workbook,"xlsx",allow_partial_workbook_review=True)
    space,sc=_sheet(db,project,workbook,wr,wa,"Space",("Name","FloorName","Description","ExtObject","ExtIdentifier"))
    floor,fc=_sheet(db,project,workbook,wr,wa,"Floor",("Name","ExtObject","ExtIdentifier"))
    ir,native=_spaces(db,project,model)
    rows,counts=reconcile(space,floor,native)
    issues=[{"row":r["row"],"state":r["state"],"field_checks":r["field_checks"]} for r in rows if r["state"]!="EXACT_GUID_CANDIDATE" or any(v!="AGREES" for v in r["field_checks"].values())]
    summary=f'{len(rows)} COBie space rows checked in selected IFC model; {counts["states"].get("EXACT_GUID_CANDIDATE",0)} exact GUID candidates, {len(rows)-counts["states"].get("EXACT_GUID_CANDIDATE",0)} identity held. {counts["field_checks"]["name"]["DIFFERS"]} name and {counts["field_checks"]["description"]["DIFFERS"]} designation differences. No operational or as-built acceptance.'
    result={"comparison_scope":METHOD,"summary":summary,"row_register":rows,"counts":counts,"native_space_count":len(native),
            "worksheet_receipts":[sc,fc],"issues":issues,"can_govern_truth":False,"approval_allowed":False}
    inputs=[_identity(wr,"COBie Space/Floor","Space and Floor worksheets","Every selected identity field independently checked against original cells."),
            _identity(ir,"IFC space identity","IfcSpace / direct IfcRelAggregates","Exact GUID, literal name/LongName and authored IFC parent relation.")]
    return result,inputs

def facts(db,project,query,result,inputs):
    from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
    is_door=result["comparison_scope"]==DOOR_METHOD
    method=DOOR_METHOD if is_door else METHOD
    fact_type=DOOR_FACT if is_door else FACT_TYPE
    for r in result["row_register"]:
        val={"row":r["row"],"values":r["values"],"state":r["state"],"field_checks":r["field_checks"],"native_step":r["native"]["step_id"] if r["native"] else None}
        loc={"query":query,"sheet":"Component" if is_door else "Space","row":r["row"],"cells":r["cells"],**({"type_rows":r["type_rows"],"space_rows":r["space_rows"]} if is_door else {"floor_rows":r["floor_rows"]})}
        model={"query":query,"location_label":"Exact IFC STEP door and authored relationships" if is_door else "Exact IFC STEP space and aggregate parent","native":r["native"]}
        fid=("fact_cobie_door_" if is_door else "fact_cobie_space_")+sha256(json.dumps([project,[i["source_sha256"] for i in inputs],val,loc,model],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        yield Fact(fid,project,fact_type,"COBie_door_row" if is_door else "COBie_space_row",str(r["row"]),{"file_version_id":inputs[0]["file_version_id"]},
                   {"authority":"SOURCE_RECONCILIATION_REVIEW_ONLY"},ValueType.JSON,val,None,FactStatus.CANDIDATE,1.0,method,
                   [FactInput(inputs[0]["file_version_id"],loc,"deterministic"),FactInput(inputs[1]["file_version_id"],model,"deterministic")],db._ts(),db._ts())

def verify_facts(db,project,query,result,inputs):
    for f in facts(db,project,query,result,inputs):
        row=db.execute("SELECT status,fact_type,method_id,value_json FROM facts WHERE project_id=? AND fact_id=?",(project,f.fact_id)).fetchone()
        loc=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(f.fact_id,)).fetchall()
        if (not row or tuple(row[:3])!=("CANDIDATE",f.fact_type,f.method_id) or json.loads(row[3])!=f.value or
           {(v[0],json.dumps(json.loads(v[1]),sort_keys=True),v[2]) for v in loc}!={(i.file_version_id,json.dumps(i.location,sort_keys=True),i.input_kind) for i in f.inputs}):
            raise ValueError("COBie candidate fact or exact lineage differs.")

def validate_saved(db,project,query,work):
    result,inputs=snapshot(db,project,query)
    if result!=work["result"] or inputs!=work["inputs"]:raise ValueError("COBie/IFC source or comparison changed.")
    verify_facts(db,project,query,result,inputs)

def review_fact(db,fact,result):
    try:
        queries={json.loads(r[0])["query"] for r in db.execute("SELECT location_json FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],))}
        if len(queries)!=1:raise ValueError("Missing exact review query.")
        query=queries.pop();r,inputs=snapshot(db,db.project_id,query);verify_facts(db,db.project_id,query,r,inputs)
        f=next(f for f in facts(db,db.project_id,query,r,inputs) if f.fact_id==fact["fact_id"])
        row=next(x for x in r["row_register"] if str(x["row"])==f.subject_id)
        is_door=r["comparison_scope"]==DOOR_METHOD
        result.update(status="REVIEW_ONLY",reason="COBIE_DOOR_SOURCE_COMPARISON" if is_door else "COBIE_SPACE_SOURCE_COMPARISON",unique_matching_hashes=2 if row["native"] else 1,matches=[
            {"relation":"COBIE_COMPONENT_ROW" if is_door else "COBIE_SPACE_ROW","source_path":inputs[0]["source_path"],"file_version_id":inputs[0]["file_version_id"],"page_no":None,"location_label":("Component row " if is_door else "Space row ")+f.subject_id,"literal":json.dumps(row["values"],ensure_ascii=False)},
            {"relation":"IFC_DOOR_OBSERVATION" if is_door else "IFC_SPACE_OBSERVATION","source_path":inputs[1]["source_path"],"file_version_id":inputs[1]["file_version_id"],"page_no":None,"location_label":"Exact IFC STEP and direct authored relationships" if is_door else "Exact IFC STEP and direct parent","literal":json.dumps({"native":row["native"],"comparison":row["field_checks"],"state":row["state"]},ensure_ascii=False)}])
    except (ValueError,KeyError,OSError,TypeError,StopIteration,RuntimeError):result["reason"]="COBIE_SOURCE_OR_CANDIDATE_CHANGED"
    return result

def run(db,global_db,project,query):
    from src.application.services.quantity_register_review import intent as quantity_intent,run as quantity_run
    if quantity_intent(query):return quantity_run(db,global_db,project,query)
    from src.application.services.cobie_component_review import intent as component_intent,run as component_run
    if component_intent(query):return component_run(db,global_db,project,query)
    is_door=bool(DOOR_COMMAND.fullmatch(query.strip()));method=DOOR_METHOD if is_door else METHOD
    ctx=get_engineering_context(db,project);task=EngineeringRequest(db,project,query,global_db=global_db,journey="SCOPE",intent=method,deliverable="COBie door handover reconciliation" if is_door else "COBie space handover reconciliation",allowed_tools=(),max_calls=0)
    result=None;inputs=[]
    def finish(state,reason):
        w={"run_id":task.run_id,"project_id":project,"phase":(ctx or {}).get("stage"),"engineering_context":ctx,"formula_id":method,
            "state":state,"reason":reason,"inputs":inputs,"references":[],"tool_results":[],"result":result,"can_govern_truth":False}
        task.finish(state,w,classification="REVIEW_ONLY" if result else "UNRESOLVED",holds=[reason] if not result else ["Selected model source agreement only; no confirmed operational or as-built asset acceptance."])
        response={"answer":reason+("\n"+result["summary"] if result else ""),"mode":"answered" if result else "refused","supporting_only":True,"engineering_work_run":w,"citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"]} for i in inputs]}
        if result:
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project,task.run_id,project_output="Working")
            except (ValueError,OSError,KeyError,TypeError) as exc:response["answer"]+="\nDraft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Set current project engineering context.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"SCOPE","algorithm":"Exact COBie external GUID and direct IFC door type/space-boundary source review; no inferred room." if is_door else "Exact COBie external GUID and authored IFC space/parent source review; no inferred identity or quantities."})
    try:
        result,inputs=snapshot(db,project,query)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY")
        task.advance("EXECUTING")
        if snapshot(db,project,query)!=(result,inputs):raise ValueError("Source comparison changed during review.")
        from src.domain.facts.repository import FactRepository
        FactRepository(db).save_facts(list(facts(db,project,query,result,inputs)))
        task.advance("CHECKED",checks=[{"check":"Exact workbook cells / native IFC source and registered identity","status":"PASS"}])
    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:
        result=None
        return finish("HOLD",str(exc))
    return finish("PROPOSED","Review candidate door identities, types and room boundaries against exact original evidence." if is_door else "Review candidate space identities and differences against exact original evidence.")
