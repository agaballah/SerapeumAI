"""Generic review of engineer-selected native worksheet quantity versus IFC
occurrence quantity. Source comparison only: not measurement/payment approval."""
import json,re
from collections import Counter
from decimal import Decimal,localcontext
from hashlib import sha256
from src.application.services.engineering_boq_workflow import _source,_workbook_review,_identity
from src.application.services.workbook_cell_evidence import bind_selected_cells
from src.application.services.ifc_quantity_review import _verified_native_class
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest

METHOD="IFC_WORKBOOK_QUANTITY_REGISTER_REVIEW_V1"
FACT="project.observation.ifc_workbook_quantity_reconciliation"
COMMAND=re.compile(r'^Review quantity register in "([^"\r\n]+\.xlsx)" sheet "([^"\r\n]+)" ID column "([^"\r\n]+)" quantity column "([^"\r\n]+)" unit in "([^"\r\n]+)" cell ([A-Z]{1,3}[1-9][0-9]{0,5}) against (Ifc[A-Za-z0-9]+) in "([^"\r\n]+\.ifc)" set "([^"\r\n]+)" quantity "([^"\r\n]+)" tolerance ([0-9]+(?:\.[0-9]+)?) SI; selected source comparison only\.?$',re.I)
GUID=re.compile(r"[0-3][0-9A-Za-z_$]{21}")
# Only literal units with known exact conversion. More aliases require qualified rules.
UNITS={"m":("m","1"),"metres":("m","1"),"meters":("m","1"),"mm":("m",".001"),"millimeters":("m",".001"),
       "m2":("m²","1"),"m²":("m²","1"),"squaremeters":("m²","1"),"squaremetres":("m²","1"),
       "ft2":("m²",".09290304"),"mm2":("m²",".000001"),"m3":("m³","1"),"m³":("m³","1"),
       "cubicmeters":("m³","1"),"cubicmetres":("m³","1"),"ft3":("m³",".028316846592"),
       "count":("count","1"),"each":("count","1"),"ea":("count","1")}

def intent(query):return bool(COMMAND.fullmatch(query.strip()))

def classify(rows,native,set_name,quantity_name,unit,factor,tolerance):
    ids=Counter(r["guid"] for r in rows if isinstance(r["guid"],str) and GUID.fullmatch(r["guid"]))
    results=[]
    for row in rows:
        g=row["guid"];n=native.get(g) if isinstance(g,str) else None
        state=None;q=None;delta=None;book=None
        if not isinstance(g,str) or not GUID.fullmatch(g):state="HOLD_INVALID_ID"
        elif ids[g]!=1:state="HOLD_DUPLICATE_ID"
        elif n is None:state="HOLD_MODEL_ID_MISSING"
        elif type(row["quantity"]) not in (int,float):state="HOLD_NON_NUMERIC_SOURCE"
        else:
            with localcontext() as ctx:
                ctx.prec=60
                book=Decimal(str(row["quantity"]))*factor
                if not book.is_finite() or book<0 or (unit=="count" and book!=book.to_integral_value()):
                    state="HOLD_INVALID_QUANTITY";book=None
                else:
                    qs=n["occurrence_quantities"];matches=[x for x in qs if x.get("set_name")==set_name and x.get("quantity_name")==quantity_name]
                    if any(x["status"]=="UNSUPPORTED_QUANTITY_RELATIONSHIP" for x in qs) or len(matches)!=1:state="HOLD_MISSING_OR_AMBIGUOUS_QUANTITY"
                    elif matches[0]["status"]!="AUTHORED_VALUE_UNIT_VERIFIED" or matches[0]["normalized_unit"]!=unit:state="HOLD_UNIT_OR_VALUE"
                    else:
                        q=matches[0];delta=Decimal(q["normalized_value"])-book
                        state="WITHIN_SELECTED_TOLERANCE" if abs(delta)<=tolerance else "DIFFERS"
        results.append({**row,"state":state,"native":q,"model_step":n["product_step"] if n else None,
                        "workbook_si":str(book) if book is not None else None,"difference_si":str(delta) if delta is not None else None})
    return results

def snapshot(db,project,query):
    m=COMMAND.fullmatch(query.strip())
    if not m:raise ValueError("Select exact worksheet quantity, ID, original unit cell, model class and direct quantity set.")
    workbook,sheet,idcol,qcol,unitsheet,unitcell,kind,model,set_name,quantity_name,tol=m.groups()
    if idcol.casefold()==qcol.casefold():raise ValueError("ID and quantity must be separate source columns.")
    wr,wa=_source(db,project,workbook,"xlsx",allow_partial_workbook_review=True)
    native=_workbook_review(wa,"workbook_rows",sheet,[idcol,qcol])
    heads=native["headers"];norm=[str(v or "").strip().casefold() for v in heads]
    if any(norm.count(c.casefold())!=1 for c in (idcol,qcol)):raise ValueError("Missing or ambiguous source header.")
    i,j=(norm.index(c.casefold()) for c in (idcol,qcol))
    from openpyxl.utils import get_column_letter
    persisted=db.execute("SELECT row_index,row_id,raw_data_json FROM register_rows WHERE file_version_id=? AND sheet_name=? ORDER BY row_index",(wr["file_version_id"],sheet)).fetchall()
    if [r[0] for r in persisted]!=[1,*[r[0] for r in native["rows"]]] or not 1<=len(native["rows"])<=1500:raise ValueError("Exact worksheet row inventory differs or exceeds bound.")
    reg={r[0]:(r[1],json.loads(r[2])) for r in persisted}
    if any(reg[1][1].get(f"col_{c+1}")!=heads[c] for c in (i,j)):raise ValueError("Persisted header differs.")
    rows=[]
    for n,v in native["rows"]:
        rid,raw=reg[n]
        if any(raw.get(f"col_{c+1}")!=v[c] for c in (i,j)):raise ValueError("Persisted selected quantity or ID differs.")
        rows.append({"row":n,"guid":v[i],"quantity":v[j],"id_cell":get_column_letter(i+1)+str(n),"quantity_cell":get_column_letter(j+1)+str(n),"register_row_id":rid})
    ur=bind_selected_cells(db,project,workbook,unitsheet,[unitcell]);u=ur["cells"][unitcell]
    if u["formula"] is not None or not isinstance(u["value"],str) or u["value"].strip().casefold() not in UNITS:raise ValueError("Unverified or unsupported literal unit.")
    unit,factor=UNITS[u["value"].strip().casefold()]
    ir,model_values=_verified_native_class(db,project,model,kind,"NativeQuantityEvidence","native_quantity_evidence",allow_partial=True)
    tolerance=Decimal(tol)
    rs=classify(rows,model_values,set_name,quantity_name,unit,Decimal(factor),tolerance)
    counts=dict(Counter(r["state"] for r in rs))
    selected={r["guid"] for r in rs if isinstance(r["guid"],str) and GUID.fullmatch(r["guid"])}
    unlisted=sorted(set(model_values)-selected)
    with localcontext() as ctx:
        ctx.prec=60
        matched=[r for r in rs if r["difference_si"] is not None]
        a=sum((Decimal(r["workbook_si"]) for r in matched),Decimal(0));b=sum((Decimal(r["native"]["normalized_value"]) for r in matched),Decimal(0))
        totals={"matched_rows":len(matched),"workbook_subtotal":str(a),"model_subtotal":str(b),"difference":str(b-a),"complete_scope":len(matched)==len(rows) and not unlisted}
    result={"comparison_scope":METHOD,"summary":f'{len(rs)} source rows; {counts.get("WITHIN_SELECTED_TOLERANCE",0)} within selected tolerance, {counts.get("DIFFERS",0)} differ, {len(rs)-len(matched)} held; {len(unlisted)} IFC occurrences not listed. Matched subtotal only, no measurement or contractual quantity approval.',
            "row_register":rs,"counts":counts,"unlisted_model_ids":unlisted,"totals":totals,"unit":unit,"literal_unit":u["value"],"unit_location":f"{unitsheet}!{unitcell}","tolerance_si":tol,
            "selection":{"sheet":sheet,"id_column":idcol,"quantity_column":qcol,"model_class":kind,"set":set_name,"quantity":quantity_name},
            "can_govern_truth":False,"approval_allowed":False}
    inputs=[_identity(wr,"selected quantity register",sheet,f"All exact rows in {idcol} and {qcol}; unit {unitsheet}!{unitcell}: {u['value']}"),
            _identity(ir,"selected IFC quantity",f"{kind} / {set_name} / {quantity_name}","Exact direct occurrence quantity and verified native units; not geometry measured.")]
    return result,inputs

def facts(db,project,query,result,inputs):
    from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
    for r in result["row_register"]:
        val={k:r[k] for k in ("row","guid","quantity","state","workbook_si","difference_si","model_step")}
        loc={"query":query,"sheet":result["selection"]["sheet"],"id_cell":r["id_cell"],"quantity_cell":r["quantity_cell"],"unit_location":result["unit_location"],"register_row_id":r["register_row_id"]}
        ml={"query":query,"product_step":r["model_step"],"native_quantity":r["native"]}
        fid="fact_ifc_qty_register_"+sha256(json.dumps([project,[i["source_sha256"] for i in inputs],val,loc,ml],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        yield Fact(fid,project,FACT,"quantity_register_row",str(r["row"]),{"file_version_id":inputs[0]["file_version_id"]},{"authority":"SOURCE_RECONCILIATION_REVIEW_ONLY"},ValueType.JSON,val,None,FactStatus.CANDIDATE,1.0,METHOD,
                   [FactInput(inputs[0]["file_version_id"],loc,"deterministic"),FactInput(inputs[1]["file_version_id"],ml,"deterministic")],db._ts(),db._ts())

def verify_facts(db,project,query,result,inputs):
    for f in facts(db,project,query,result,inputs):
        r=db.execute("SELECT status,fact_type,method_id,value_json FROM facts WHERE project_id=? AND fact_id=?",(project,f.fact_id)).fetchone()
        loc=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(f.fact_id,)).fetchall()
        if not r or tuple(r[:3])!=("CANDIDATE",FACT,METHOD) or json.loads(r[3])!=f.value or {(x[0],json.dumps(json.loads(x[1]),sort_keys=True),x[2]) for x in loc}!={(i.file_version_id,json.dumps(i.location,sort_keys=True),i.input_kind) for i in f.inputs}:raise ValueError("Quantity candidate or lineage differs.")

def validate_saved(db,project,query,work):
    r,i=snapshot(db,project,query)
    if r!=work["result"] or i!=work["inputs"]:raise ValueError("Quantity register comparison changed.")
    verify_facts(db,project,query,r,i)

def review_fact(db,fact,result):
    try:
        qs={json.loads(r[0])["query"] for r in db.execute("SELECT location_json FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],))}
        if len(qs)!=1:raise ValueError("Missing exact query.")
        q=qs.pop();r,i=snapshot(db,db.project_id,q);verify_facts(db,db.project_id,q,r,i)
        f=next(f for f in facts(db,db.project_id,q,r,i) if f.fact_id==fact["fact_id"])
        x=next(x for x in r["row_register"] if str(x["row"])==f.subject_id)
        result.update(status="REVIEW_ONLY",reason="QUANTITY_REGISTER_SOURCE_COMPARISON",unique_matching_hashes=2 if x["native"] else 1,matches=[
            {"relation":"WORKBOOK_QUANTITY","source_path":i[0]["source_path"],"file_version_id":i[0]["file_version_id"],"page_no":None,"location_label":r["selection"]["sheet"]+"!"+x["quantity_cell"],"literal":json.dumps({"guid":x["guid"],"value":x["quantity"],"unit":r["literal_unit"]})},
            {"relation":"IFC_QUANTITY","source_path":i[1]["source_path"],"file_version_id":i[1]["file_version_id"],"page_no":None,"location_label":"Exact selected occurrence STEP","literal":json.dumps({"state":x["state"],"native":x["native"],"difference_si":x["difference_si"]})}])
    except (ValueError,KeyError,OSError,TypeError,StopIteration,RuntimeError):result["reason"]="QUANTITY_REGISTER_SOURCE_OR_CANDIDATE_CHANGED"
    return result

def run(db,global_db,project,query):
    ctx=get_engineering_context(db,project);task=EngineeringRequest(db,project,query,global_db=global_db,journey="U04",intent=METHOD,deliverable="Quantity register reconciliation, review only",allowed_tools=("calculator.local",),max_calls=3)
    result=None;inputs=[];tool_results=[]
    def finish(state,reason):
        w={"run_id":task.run_id,"project_id":project,"phase":(ctx or {}).get("stage"),"engineering_context":ctx,"formula_id":METHOD,"state":state,"reason":reason,"inputs":inputs,"references":[],"tool_results":tool_results,"result":result,"can_govern_truth":False}
        task.finish(state,w,classification="REVIEW_ONLY" if result else "UNRESOLVED",holds=[reason] if not result else ["Engineer-selected authored value comparison only; no geometry or contractual measurement equivalence."])
        response={"answer":reason+("\n"+result["summary"] if result else ""),"mode":"answered" if result else "refused","supporting_only":True,"engineering_work_run":w,
                  "citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"]} for i in inputs]}
        if result:
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project,task.run_id,project_output="Working")
            except (ValueError,OSError,KeyError,TypeError) as exc:response["answer"]+="\nDraft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Set current project engineering context.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U04","algorithm":"Exact occurrence ID; direct authored quantity; explicit original workbook unit and selected numerical tolerance. No payment or measurement equivalence inferred."})
    try:
        result,inputs=snapshot(db,project,query)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY")
        task.advance("EXECUTING")
        # Decimal arithmetic independently recomputes source-matched row differences.
        # One existing audited calculator checks the matched subtotal difference.
        t=result["totals"];matched=[r for r in result["row_register"] if r["native"] is not None]
        if len(matched):
            response=task.execute("calculator.local",{"operation":"subtract","inputs":[t["model_subtotal"],t["workbook_subtotal"]]});tool_results.append(response)
            v=response["tool_response"]["result"]
            if abs(Decimal(v["computed_result"])-Decimal(t["difference"]))>Decimal("0.000000001") or v["can_govern_truth"] is not False:raise ValueError("Independent calculator difference failed.")
        if snapshot(db,project,query)!=(result,inputs):raise ValueError("Source comparison changed during review.")
        from src.domain.facts.repository import FactRepository
        FactRepository(db).save_facts(list(facts(db,project,query,result,inputs)))
        task.advance("CHECKED",checks=[{"check":"Exact register and IFC source evidence, typed units and difference","status":"PASS"}])
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,ArithmeticError) as exc:
        from src.application.services.engineering_request import EngineeringWorkCancelled
        if isinstance(exc,EngineeringWorkCancelled):raise
        result=None;return finish("HOLD",str(exc))
    return finish("PROPOSED","Review matched source quantities and missing evidence.")
