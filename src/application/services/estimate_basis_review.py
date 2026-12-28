"""Bounded source-backed estimate extension; never derive or certify a rate."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
import re

from src.application.services.engineering_boq_workflow import _identity
from src.application.services.engineering_context import get_engineering_context, validate_current_context
from src.application.services.engineering_request import EngineeringRequest, EngineeringWorkCancelled
from src.application.services.procedure_catalog import status, resolve_clause
from src.application.services.structured_register_review import _load

METHOD="TXDOT_RECORDED_ENGINEER_ESTIMATE_V1"
SOURCE_SHA="99c7383fba8ce086b930d299f974d776c17f39df2848d96b25c132c663bcfe08"
SOURCE_EDITION="October 2024"
MAX_ROWS=200
COMMAND=re.compile(r'^Prepare (?:a )?recorded engineer(?:\x27|’)s estimate review from "([^"\r\n]+\.csv)" for project ([A-Z0-9-]{1,30}); currency (USD) confirmed\.?$',re.I)
HOLD=["Only the published engineer's recorded dated estimate; rate selection, transfer to another project, market adjustment and price reasonableness not independently established.",
      "Quantity takeoff/payment basis, item inclusions, allowances/contingency, tax, escalation and commercial approval not inferred; blank special account, A+B and alternate fields are not proof of zero outside this recorded export.",
      "Currency basis explicitly selected for this review; no FX conversion. No procurement, payment or governing contractual approval."]
FIELDS=("project_id","control_section_job_csj","controlling_project_id_ccsj","bid_item_sequence_number","bid_code","bid_item_description","bid_item_quantity","measurement_unit","bid_item_unit_price_amount","engineer_s_estimate_unit","bid_rank_sequence_number","bid_submit_sequence_number","vendor_name","project_actual_let_date","project_classification","spec_book_year","sealed_engineer_s_estimate","sealed_engineer_s_estimate_1","bid_total_amount","alternative_bid_code","a_b_engineer_s_estimate_amount","force_account_amount","force_account_description")

def intent(q): return bool(isinstance(q,str) and re.search(r'\b(?:prepare|review|check)\b',q,re.I) and re.search(r'\b(?:engineer(?:\x27|’)s estimate|recorded estimate)\b',q,re.I))

def selection(q):
    match=COMMAND.fullmatch(q.strip())
    if not match:raise ValueError("Select the exact recorded engineer's estimate CSV, project ID and explicitly confirm USD currency; no rate or adjustment is guessed.")
    return match.group(1),match.group(2).upper(),match.group(3).upper()

def method_sources(db,g,pid):
    if g is None:raise ValueError("Select the exact current TxDOT estimate method in the reference library.")
    binding=status(db,g,pid,"U04",include_policies=False)
    ref=(binding.get("binding") or {}).get("source") or {}
    if (binding["state"]!="BOUND_REVIEW_ONLY" or ref.get("source_sha256")!=SOURCE_SHA or
        ref.get("edition")!=SOURCE_EDITION or ref.get("quality")!="NATIVE_SELECTED_REFERENCE_PAGE" or
        not ref.get("locator","").startswith("PDF page 80, native chars 1-")):
        raise ValueError("Select the exact TxDOT PS&E Preparation Manual October 2024 section 5.4, physical page 80, as the U04 review method.")
    meta=json.loads(g.get_standard(ref["standard_id"])["meta"])
    rows=g.execute("SELECT path FROM clauses WHERE standard_id=? ORDER BY path",(ref["standard_id"],)).fetchall()
    selected=[]
    for page in (69,80,82):
        matches=[r[0] for r in rows if r[0].startswith(f"PDF page {page}, native chars 1-")]
        if len(matches)!=1:raise ValueError("Exact authorized estimate overview, price method and assumption pages are required.")
        r=resolve_clause(db,g,pid,"U04",ref["standard_id"],matches[0])
        selected.append({**r,"source_path":meta["source_path"],"path":r["locator"],"authority":"SELECTED_METHOD_REVIEW_ONLY"})
    return selected

def decimal(value,name):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,6})?",value):
        raise ValueError("Exact finite nonnegative recorded numeric value required: "+name)
    return Decimal(value)

def money(value):return value.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
def fmt(value):return format(value,"f")

def source_snapshot(db,pid,q):
    file,project,currency=selection(q)
    row,headers,items=_load(db,pid,file)
    if not 1<=len(items)<=MAX_ROWS or not set(FIELDS)<=set(headers):
        raise ValueError("Complete bounded TxDOT engineer estimate register with all exact required source columns required.")
    records=[]
    for r in items:
        if len(r["cells"])!=len(headers):raise ValueError("Malformed source estimate row; entire total held.")
        d=dict(zip(headers,r["cells"]));rec={k:d[k] for k in FIELDS}
        rec.update(row=r["row"],line_start=r["line_start"],line_end=r["line_end"])
        records.append(rec)
    identity=_identity(row,"Published TxDOT engineer's estimate register",f"All {len(records)} native CSV records: exact quantity, unit, item, rate, total and source line locations","EE source records only; no rate adoption or market update")
    return identity,records,project,currency

def evaluate(records,project,currency,call=None):
    rows=[];keys=set();seq=set();context=None;sealed=set()
    for r in records:
        if r["project_id"]!=project or r["bid_rank_sequence_number"]!="EE" or r["bid_submit_sequence_number"]!="EE" or r["vendor_name"].casefold()!="txdot engineer's estimate":
            raise ValueError("Selected record set is not a single exact published engineer's estimate project.")
        if not re.fullmatch(r"[0-9]+-[0-9]+",r["bid_code"]) or not r["bid_item_description"].strip() or r["measurement_unit"] not in ("EA","LF","DAY","SF","SY","CY","TON","LB","HR","GAL","LS"):
            raise ValueError("Missing exact supported item, scope or unit.")
        if any(r[x] for x in ("alternative_bid_code","a_b_engineer_s_estimate_amount","force_account_amount","force_account_description")):
            raise ValueError("Alternate, A+B or force-account basis needs separate method; total held.")
        key=(r["control_section_job_csj"],r["bid_code"]);n=decimal(r["bid_item_sequence_number"],"sequence")
        if key in keys or n in seq or n!=n.to_integral_value() or n<=0:raise ValueError("Duplicate or invalid item identity.")
        keys.add(key);seq.add(n)
        c=(r["project_actual_let_date"],r["project_classification"],r["spec_book_year"],r["controlling_project_id_ccsj"])
        if not all(c) or (context is not None and c!=context):raise ValueError("Project identity/date/specification basis differs.")
        context=c
        q=decimal(r["bid_item_quantity"],"quantity");rate=decimal(r["engineer_s_estimate_unit"],"engineer estimate unit rate")
        if q<=0 or rate!=decimal(r["bid_item_unit_price_amount"],"published unit rate"):raise ValueError("Quantity missing or matching recorded rate disagrees.")
        if rate<=0:raise ValueError("Zero or missing rate requires explicit separate review.")
        total=money(q*rate)
        if call and money(Decimal(call("multiply",[fmt(q),fmt(rate)])))!=total:raise ValueError("Independent line extension differs.")
        published=decimal(r["sealed_engineer_s_estimate"],"sealed estimate")
        if published!=decimal(r["sealed_engineer_s_estimate_1"],"sealed estimate duplicate") or published!=decimal(r["bid_total_amount"],"published total"):
            raise ValueError("Published totals disagree; no estimate approved.")
        sealed.add(published)
        rows.append({"item_sequence":str(int(n)),"bid_code":r["bid_code"],"description":r["bid_item_description"],"unit":r["measurement_unit"],"quantity":r["bid_item_quantity"],"rate_per_unit":r["engineer_s_estimate_unit"],"extension":fmt(total),"currency":currency,"source_row":r["row"],"source_line_start":r["line_start"],"source_line_end":r["line_end"],"rate_basis":"PUBLISHED_EE_SAME_ITEM_AND_UNIT","commercial_adjustment":"NOT_ADOPTED"})
    if seq!=set(map(Decimal,range(1,len(rows)+1))) or len(sealed)!=1:raise ValueError("Missing sequence or inconsistent sealed estimate; complete total held.")
    subtotal=sum(Decimal(r["extension"]) for r in rows)
    if call and Decimal(call("sum",[r["extension"] for r in rows]))!=subtotal:raise ValueError("Independent subtotal computation differs.")
    target=next(iter(sealed))
    if subtotal!=target:raise ValueError("Calculated line-extension subtotal does not match the recorded sealed estimate; unresolved discrepancy.")
    return {"comparison_scope":METHOD,"row_register":rows,"project_id":project,"source_let_date":context[0],"source_classification":context[1],"specification_book_year":context[2],"controlling_project_id":context[3],"currency":currency,"currency_authority":"ENGINEER_EXPLICIT_CURRENCY_CONFIRMATION_NO_FX","rounding":"Each recorded quantity times rate, nearest cent half-up; sum exact line extensions; compare exact recorded sealed estimate","subtotal":fmt(subtotal),"recorded_sealed_estimate":fmt(target),"difference":"0.00","holds":list(HOLD),"summary":f"{len(rows)} distinct recorded estimate items; {currency} {subtotal:,.2f} checked subtotal matches published sealed estimate. No rate adoption or commercial approval.","can_govern_truth":False,"approval_allowed":False}

def snapshot(db,g,pid,q):
    identity,rows,project,currency=source_snapshot(db,pid,q);refs=method_sources(db,g,pid)
    return identity,rows,project,currency,refs

def run(db,g,pid,q):
    ctx=get_engineering_context(db,pid);task=EngineeringRequest(db,pid,q,global_db=g,journey="U04",intent=METHOD,deliverable="Source-linked recorded engineer's estimate",allowed_tools=("calculator.local",),max_calls=MAX_ROWS+1)
    inputs=[];refs=[];calls=[];result=None
    def finish(state,reason):
        work={"run_id":task.run_id,"project_id":pid,"engineering_context":ctx,"state":state,"reason":reason,"inputs":inputs,"references":refs,"tool_results":calls,"result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,work,classification="PROVISIONAL_ESTIMATE_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",holds=result["holds"] if state=="PROPOSED" else [reason])
        response={"mode":"answered" if state=="PROPOSED" else "refused","answer":reason,"citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"]} for i in inputs],"engineering_work_run":work}
        if state=="PROPOSED":
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,g,pid,task.run_id,project_output="Working")
            except (ValueError,OSError,KeyError,TypeError) as exc:response["answer"]+="\nDraft export held: "+str(exc)
        return response
    try:
        if not validate_current_context(ctx):raise ValueError("Set current engineering context before estimating.")
        task.advance("CONTEXT_RESOLVED",context=ctx)
        ident,rows,project,currency,refs=snapshot(db,g,pid,q);inputs.append(ident)
        evaluate(rows,project,currency)
        task.advance("METHOD_SELECTED",method={"procedure":"U04","skill_id":METHOD,"calculation":"quantity × recorded same-item same-unit rate; sum exact extensions","currency":currency})
        policy=status(db,g,pid,"U04")
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority=policy["state"],authority_holds=policy["holds"])
        task.advance("EXECUTING")
        def call(op,args):
            tool=task.execute("calculator.local",{"operation":op,"inputs":args});calls.append(tool)
            return tool["tool_response"]["result"]["computed_result"]
        result=evaluate(rows,project,currency,call)
        if snapshot(db,g,pid,q)!=(ident,rows,project,currency,refs):raise ValueError("Current estimate source or method changed.")
        task.advance("CHECKED",checks=[{"check":"exact original quantity/identity/unit and same item rate","status":"PASS"},{"check":"independent line extensions and recorded sealed total","status":"PASS"},{"check":"actual price, allowances and commercial applicability","status":"HOLD"}])
        return finish("PROPOSED",result["summary"])
    except EngineeringWorkCancelled:raise
    except (ValueError,OSError,KeyError,TypeError,InvalidOperation,RuntimeError) as exc:
        if task.terminal:raise
        return finish("HOLD",str(exc))

def validate_saved(db,g,pid,q,work):
    ident,records,project,currency,refs=snapshot(db,g,pid,q);expected=evaluate(records,project,currency)
    if work["inputs"]!=[ident] or work["references"]!=refs or work["result"]!=expected:
        raise ValueError("Saved estimate source/method/result changed.")
    calls=work["tool_results"]
    actual=[Decimal(x["tool_response"]["result"]["computed_result"]) for x in calls]
    target=[Decimal(r["extension"]) for r in expected["row_register"]]+[Decimal(expected["subtotal"])]
    if len(actual)!=len(target) or any(money(a)!=b for a,b in zip(actual,target)):
        raise ValueError("Saved estimate deterministic arithmetic receipts differ.")
    attempts=work["request_envelope"]["attempts"]
    expected_args=[{"operation":"multiply","inputs":[fmt(Decimal(x["quantity"])),fmt(Decimal(x["rate_per_unit"]))]} for x in expected["row_register"]]
    expected_args.append({"operation":"sum","inputs":[x["extension"] for x in expected["row_register"]]})
    if [a["arguments"] for a in attempts]!=expected_args or any(a["tool_id"]!="calculator.local" or a["status"]!="SUCCEEDED" for a in attempts):
        raise ValueError("Saved estimate tool inputs differ from the exact source rate/quantity.")
