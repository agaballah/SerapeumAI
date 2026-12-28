"""Review selected authored average-end-area worksheet quantities.

Bounded source-specific professional method; not a generic earthwork design,
payment quantity, optimization or workbook recalculation. Uses existing
source register, method bindings, local calculator and durable request audit.
"""
import re
from decimal import Decimal, ROUND_HALF_UP
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest,EngineeringWorkCancelled
from src.application.services.procedure_catalog import status,resolve_reference_roles
from src.application.services.workbook_cell_evidence import bind_selected_cells

COMMAND=re.compile(r'^Review earthwork average end area quantities in "([^"\r\n]+\.xlsx)" sheet "([^"\r\n]+)" rows ([0-9]{1,4})-([0-9]{1,4})\.?$',re.I)
RULE="AVERAGE_END_AREA_US_CY_REVIEW_V1"
INDOT="b368087be2bf5628edcb0926110fa59ac1fec1b96be0574b5ceeb822d0413fc7"
WISDOT="842889199498c3de61de0c3ecfeb3e6c13a129a053ae21808a8da884437eb32f"

def intent(query):return bool(COMMAND.fullmatch(query.strip()))

def select_methods(db,global_db,project_id,governing_reference):
    binding=status(db,global_db,project_id,"U03",include_policies=False)
    if binding["state"]!="BOUND_REVIEW_ONLY":raise ValueError("Select exact professional measurement procedure before this check.")
    r=binding["binding"]["source"]
    refs=resolve_reference_roles(db,global_db,project_id,governing_reference=governing_reference,
        method_reference={"standard_id":r["standard_id"],"path":r["locator"]},target="U03")
    m,g=refs["method"],refs["governing"]
    if not (m["source_sha256"]==INDOT and m["locator"].startswith("PDF page 44, native chars 1-")
            and g["source_sha256"]==WISDOT and g["locator"].startswith("PDF page 20, native chars 1-")
            and all(x["quality"]=="NATIVE_SELECTED_REFERENCE_PAGE" for x in (m,g))):
        raise ValueError("Selected technique and controlling worksheet convention have not been qualified for this skill.")
    return refs

def source_snapshot(db,project_id,query):
    match=COMMAND.fullmatch(query.strip())
    if not match:raise ValueError("Select a source worksheet and exact station-row range.")
    name,sheet,lo,hi=match.groups();lo,hi=int(lo),int(hi)
    if lo<7 or hi<=lo or hi-lo>19:raise ValueError("Select 2–20 station rows beginning at or after row 7.")
    headers={"B2":"REAL STATION","C2":"DISTANCE","D2":"AREA (SF)","H2":"INCREMENTAL VOL (CY) (UNADJUSTED)",
             "D3":"CUT","F3":"FILL","H3":"CUT","J3":"FILL"}
    notes=["R12","S12","R13","S13","R14","S14"]
    addrs=list(headers)+notes+[f"{c}{r}" for r in range(lo,hi+1) for c in "BCDFHJMP"]
    snap=bind_selected_cells(db,project_id,name,sheet,addrs)
    cells=snap["cells"]
    if any(cells[k]["value"]!=v for k,v in headers.items()):raise ValueError("Unrecognized authored unit and column headings.")
    return snap,lo,hi,notes

def evaluate(snapshot,lo,hi,notes,call=None):
    c=snapshot["cells"]
    def val(k):
        entry=c[k];n=entry["native_decimal"]
        if n is None:raise ValueError("Missing exact numeric source cell "+k)
        return Decimal(n)
    def op(operation,inputs,expected):
        got=expected if call is None else Decimal(call(operation,[str(v) for v in inputs]))
        if abs(got-expected)>Decimal("1e-20"):raise ValueError("Independent arithmetic check failed.")
        return expected
    rows=[];held=[]
    for r in range(lo+1,hi+1):
        prev=r-1;start,end=val(f"B{prev}"),val(f"B{r}")
        if any(c[f"{col}{n}"]["formula"] is not None for col in "BDF" for n in (prev,r)):
            raise ValueError("Station and cross-sectional areas must be authored numeric cells.")
        distance=op("subtract",[end,start],end-start)
        if distance<=0 or c[f"C{r}"]["formula"]!=f"=B{r}-B{prev}" or abs(val(f"C{r}")-distance)>Decimal("1e-8"):
            raise ValueError("Station interval and saved distance do not reconcile: "+str(r))
        for label,area,volume in (("CUT","D","H"),("FILL","F","J")):
            a,b=val(f"{area}{prev}"),val(f"{area}{r}")
            if min(a,b)<0:raise ValueError("Negative area is invalid.")
            formula=f"=ROUND(AVERAGE({area}{prev},{area}{r})*(C{r})/27,0)"
            if c[f"{volume}{r}"]["formula"]!=formula:raise ValueError("Unqualified authored formula: "+str(r))
            avg=op("average",[a,b],(a+b)/2)
            cubic=op("multiply",[avg,distance],(a+b)*distance/2)
            unrounded=op("divide",[cubic,Decimal(27)],(a+b)*distance/54)
            rounded=int(unrounded.quantize(Decimal(1),rounding=ROUND_HALF_UP))
            saved=val(f"{volume}{r}")
            rows.append({"type":label,"row":r,"station_start_ft":str(start),"station_end_ft":str(end),
                "distance_ft":str(distance),"area_start_ft2":str(a),"area_end_ft2":str(b),
                "calculated_cy":str(unrounded),"rounded_cy":rounded,"saved_cy":str(saved),
                "match":saved==rounded,"formula":formula,"source_cells":[f"B{prev}",f"B{r}",f"C{r}",f"{area}{prev}",f"{area}{r}",f"{volume}{r}"]})
        for k in (f"M{r}",f"P{r}"):
            if "#REF!" in str(c[k]["formula"]):held.append(k)
    if not all(row["match"] for row in rows):raise ValueError("Saved workbook quantities disagree with independent recalculation.")
    totals={label:sum(row["rounded_cy"] for row in rows if row["type"]==label) for label in ("CUT","FILL")}
    return {"comparison_scope":"SELECTED_UNADJUSTED_EARTHWORK_INTERVALS","rows":rows,"rounded_total_cy":totals,
            "matched_intervals":len(rows),"unqualified_adjusted_formula_cells":held,
            "source_notes":[{"cell":k,"value":c[k]["value"]} for k in notes],
            "holds":["Rounded unadjusted increments only; separate material, expansion, shrinkage, mass balance, payment, surveyed cross-sections and suitability not assessed.",
                     "Workbook includes masked invalid references in adjusted calculations; no adjusted totals adopted." if held else "Adjusted calculations outside selected scope."],
            "can_govern_truth":False}

def run(db,global_db,project_id,query,*,governing_reference=None):
    task=EngineeringRequest(db,project_id,query,global_db=global_db,journey="U03",intent=RULE,
        deliverable="Unadjusted earthwork worksheet check",allowed_tools=("calculator.local",),max_calls=140)
    ctx=get_engineering_context(db,project_id);refs={};snapshot=None
    inputs=[];calls=[];policy={}
    def finish(state,reason,result=None):
        holds=(list(result["holds"])+policy.get("holds",[])) if result else [reason]
        work={"run_id":task.run_id,"project_id":project_id,"engineering_context":ctx,"state":state,"reason":reason,
              "inputs":inputs,"references":list(refs.values()),"reference_roles":refs,"tool_results":calls,"result":result,
              "workbook_evidence":snapshot,"can_govern_truth":False}
        task.finish(state,work,classification="PROVISIONAL_CALCULATION" if result else "UNRESOLVED",holds=holds)
        return {"answer":reason,"mode":"answered" if result else "refused","supporting_only":True,
                "citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"],"authority":"support_only"} for i in inputs],
                "engineering_work_run":work}
    try:
        if not validate_current_context(ctx):raise ValueError("Configure engineering context before reviewing quantities.")
        task.advance("CONTEXT_RESOLVED",context=ctx)
        refs=select_methods(db,global_db,project_id,governing_reference)
        policy=status(db,global_db,project_id,"U03")
        task.advance("METHOD_SELECTED",method={"skill_id":RULE,"calculation":"(A1+A2)/2 * L / 27","units":"ft², ft, yd³","rounding":"nearest whole yd³ per increment"})
        snapshot,lo,hi,notes=source_snapshot(db,project_id,query)
        inputs.append(snapshot["identity"])
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority=policy["state"],authority_holds=policy["holds"])
        task.advance("EXECUTING")
        def call(op,args):
            r=task.execute("calculator.local",{"operation":op,"inputs":args});calls.append(r)
            return r["tool_response"]["result"]["computed_result"]
        result=evaluate(snapshot,lo,hi,notes,call)
        check,*_=source_snapshot(db,project_id,query)
        if check!=snapshot or get_engineering_context(db,project_id)!=ctx:raise ValueError("Workbook or context changed during review.")
        task.advance("CHECKED",checks=[{"check":"original_and_project_register_cells","status":"PASS","count":len(snapshot["cells"])},
            {"check":"independent_recalculation_vs_saved_values","status":"PASS","count":result["matched_intervals"]},
            {"check":"adjusted_values_and_professional_applicability","status":"HOLD"}])
        return finish("PROPOSED",f"Checked {result['matched_intervals']} cut/fill interval values: all match the authored rounded results. Selected raw cut {result['rounded_total_cy']['CUT']} yd³; fill {result['rounded_total_cy']['FILL']} yd³. Adjusted and payment quantities held for engineer review.",result)
    except EngineeringWorkCancelled:raise
    except (ValueError,OSError,KeyError,TypeError) as exc:return finish("HOLD",str(exc))

def validate_saved(db,global_db,project_id,query,work):
    refs=work["reference_roles"];g=refs["governing"]
    if select_methods(db,global_db,project_id,(g.get("governing_selection") or {"standard_id":g["standard_id"],"path":g["locator"]}))!=refs:
        raise ValueError("Selected reference changed.")
    snap,lo,hi,notes=source_snapshot(db,project_id,query)
    if snap!=work["workbook_evidence"] or [snap["identity"]]!=work["inputs"] or evaluate(snap,lo,hi,notes)!=work["result"]:
        raise ValueError("Selected workbook cell evidence or recalculation changed.")
