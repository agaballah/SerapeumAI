"""Exact selected source package; written arithmetic and review-only U02 draft."""
import re
from decimal import Decimal
from src.application.services.related_evidence_review import _from_fact,proposed_pairs,KIND,SCOPE
from src.application.services.requirement_limit_review import source_snapshot
from src.application.services.source_quantity_observations import tokens
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.application.services.logical_source_review import logical_review_snapshot

def _text(x,n):
    if not isinstance(x,str) or not x.strip() or len(x)>n:raise ValueError("Explicit bounded selection required.")
    return x.strip()
def _quote(db,pid,s):
    if set(s)=={"fact_id"}:return _from_fact(db,pid,_text(s["fact_id"],150))
    if set(s)=={"file","page","quote"}:
        page=s["page"];name=_text(s["file"],250)
        if type(page) is not int or not 1<=page<=4096:raise ValueError("Exact original page required.")
        e=source_snapshot(db,pid,{"file":name,"kind":"page","index":page,"project_quote":" ".join(_text(s["quote"],500).split())})
        from src.application.services.related_evidence_review import _verify_native
        _,e=_verify_native(db,pid,e["file_version_id"],page,e["quote"])
        return e
    raise ValueError("Select exact native PDF excerpt or verified existing source observation.")
def _selected(entries,item):
    if not isinstance(item,dict) or set(item)!={"source","literal"} or type(item["source"]) is not int or not 1<=item["source"]<=len(entries):raise ValueError("Select a valid source and literal.")
    e=entries[item["source"]-1];literal=_text(item["literal"],300)
    if e["status"]!="SOURCE_VERIFIED_REVIEW_ONLY" or " ".join(e["quote"].split()).count(" ".join(literal.split()))!=1:raise ValueError("Exact unique source literal unavailable.")
    return e,literal
def _operand(entries,item):
    e,literal=_selected(entries,item)
    values=[v for v in tokens(" ".join(e["quote"].split())) if v["literal"]==" ".join(literal.split())]
    if len(values)!=1:raise ValueError("Exact numeric written literal required.")
    q=values[0]
    if q["numeric_basis"]!="AS_WRITTEN_NO_CONVERSION":raise ValueError("Compound notation is not eligible for same-unit arithmetic.")
    n=Decimal(q["number"])
    if not n.is_finite() or not 0<=n<=Decimal("1000000000"):raise ValueError("Invalid authored quantity.")
    return {"source":item["source"],"literal":literal,"unit":q["unit"],"value":format(n,"f"),"classification":e["classification"]}
def _calculate(entries,c):
    if set(c)!={"title","operation","inputs","expected","same_basis_confirmed"} or c["same_basis_confirmed"] is not True:raise ValueError("Explicit same written basis confirmation required.")
    op=c["operation"]
    if op not in ("sum","subtract") or not 2<=len(c["inputs"])<=10 or op=="subtract" and len(c["inputs"])!=2:raise ValueError("Bounded same-unit written arithmetic only.")
    v=[_operand(entries,x) for x in c["inputs"]];e=_operand(entries,c["expected"])
    if len({x["unit"] for x in [*v,e]})!=1:raise ValueError("Different authored units.")
    if len({(x["source"],x["literal"]) for x in v})!=len(v):raise ValueError("Duplicate input.")
    if any(x["source"]==e["source"] and x["literal"]==e["literal"] for x in v):raise ValueError("Expected quantity must be a separate literal.")
    n=[Decimal(x["value"]) for x in v];result=sum(n) if op=="sum" else n[0]-n[1];diff=result-Decimal(e["value"])
    return {"title":_text(c["title"],150),"operation":op,"operands":v,"expected":e,"computed":format(result,"f"),"unit":e["unit"],"difference":format(diff,"f"),"status":"ARITHMETIC_MATCH_REVIEW_ONLY" if not diff else "ARITHMETIC_DISAGREEMENT_REVIEW_ONLY","basis":"EXPLICIT_SELECTED_WRITTEN_BASIS_NOT_INDEPENDENT_PHYSICAL_MEASUREMENT"}
def _compare(entries,c):
    if set(c)!={"title","left","right","same_subject_confirmed","authority_source"} or c["same_subject_confirmed"] is not True:raise ValueError("Explicit common subject selection required.")
    l,lt=_selected(entries,c["left"]);r,rt=_selected(entries,c["right"])
    if c["left"]["source"]==c["right"]["source"]:raise ValueError("Distinct observations required.")
    auth=None
    if c["authority_source"] is not None:
        _,a=_selected(entries,c["authority_source"]);auth={**c["authority_source"],"literal":a}
    return {"title":_text(c["title"],150),"left":c["left"],"right":c["right"],"authority_statement":auth,"status":"MATCHING_SELECTED_LITERALS_REVIEW_ONLY" if " ".join(lt.split()).casefold()==" ".join(rt.split()).casefold() else "DIFFERENT_SELECTED_LITERALS_REVIEW_ONLY","basis":"Explicit common subject selection only; no precedence or approval."}
def snapshot(db,pid,s):
    with logical_review_snapshot():return _snapshot(db,pid,s)

def _snapshot(db,pid,s):
    if set(s) not in ({"title","groups","checks","comparisons"},{"title","groups","checks","comparisons","candidate_review"}):raise ValueError("Exact selected linked review required.")
    title=_text(s["title"],150);groups=s["groups"];checks=s["checks"];comparisons=s["comparisons"]
    if not 1<=len(groups)<=8 or len(checks)>8 or len(comparisons)>8:raise ValueError("Bounded selection exceeded.")
    entries=[];inputs=[];register=[];holds=[]
    for g in groups:
        if set(g)!={"topic","question","sources"} or not 1<=len(g["sources"])<=8:raise ValueError("Select exact source groups.")
        topic=_text(g["topic"],150);numbers=[]
        for selected in g["sources"]:
            if len(entries)>=24:raise ValueError("Maximum 24 selected source observations.")
            try:
                e={**_quote(db,pid,selected),"field":topic,"status":"SOURCE_VERIFIED_REVIEW_ONLY"}
                inputs.append(e);entry={**e,"source_number":len(entries)+1}
            except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:
                entry={"source_number":len(entries)+1,"status":"HOLD","selected_source":selected,"reason":str(exc)[:300]};holds.append(f"{topic}: {entry['reason']}")
            entries.append(entry);numbers.append(entry["source_number"])
        register.append({"topic":topic,"review_question":_text(g["question"],500),"sources":numbers,"status":"REVIEW_SELECTED_STATEMENTS" if all(entries[n-1]["status"]=="SOURCE_VERIFIED_REVIEW_ONLY" for n in numbers) else "HOLD_MISSING_OR_UNVERIFIED_EVIDENCE"})
    if not inputs:raise ValueError("No verified current selected evidence.")
    calculations=[];compared=[]
    for c in checks:
        try:calculations.append(_calculate(entries,c))
        except (ValueError,KeyError,TypeError,ArithmeticError) as exc:calculations.append({"title":str(c.get("title","Written check")),"status":"HOLD","reason":str(exc)});holds.append(str(exc))
    for c in comparisons:
        try:compared.append(_compare(entries,c))
        except (ValueError,KeyError,TypeError) as exc:compared.append({"title":str(c.get("title","Comparison")),"status":"HOLD","reason":str(exc)});holds.append(str(exc))
    relationships=[]
    if "candidate_review" in s:
        cr=s["candidate_review"]
        if set(cr)!={"topic","relationship_ids","holds"}:raise ValueError("Invalid candidate relationship selection.")
        available=proposed_pairs(db,pid,[e for e in inputs if e.get("fact_id")],cr["topic"],persist=False)
        by_id={x["link_id"]:x for x in available}
        if any(i not in by_id for i in cr["relationship_ids"]):raise ValueError("Selected relationship rejected, stale or missing.")
        relationships=[by_id[i] for i in cr["relationship_ids"]]
        holds += [str(h) for h in cr["holds"]]
    holds += ["Selected source evidence only; completeness, common subject, contractual precedence, applicability and physical quantity not established.","Written arithmetic is not a measurement, nor a payable or approved quantity."]
    def display(e):
        if e["status"]=="HOLD":return e
        return {k:e[k] for k in ("source_number","status","source_path","file_version_id","source_sha256","location","quote","classification")}
    result={"comparison_scope":SCOPE,"title":title,"summary":f"{len(inputs)}/{len(entries)} selected source observations verified; {len(register)} evidence groups; {sum(c['status'].startswith('ARITHMETIC_') for c in calculations)} written arithmetic checks.","source_register":[display(e) for e in entries],"groups":register,"arithmetic_checks":calculations,"comparisons":compared,"candidate_relationships":relationships,"holds":holds,"can_govern_truth":False,"approval_allowed":False}
    return inputs,result
def run_review(db,global_db,pid,q,selection):
    task=EngineeringRequest(db,pid,q,journey="U02",intent=KIND,global_db=global_db,deliverable="Selected linked evidence draft",allowed_tools=("calculator.local",),max_calls=16)
    ctx=get_engineering_context(db,pid);inputs=[];result=None;calls=[]
    def finish(state,reason):
        w={"run_id":task.run_id,"project_id":pid,"engineering_context":ctx,"state":state,"reason":reason,"inputs":inputs,"references":[],"result":result if state=="PROPOSED" else None,"tool_results":calls,"linked_selection":selection,"can_govern_truth":False}
        task.finish(state,w,classification="LINKED_EVIDENCE_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",holds=result["holds"] if state=="PROPOSED" else [reason])
        reply={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":w,"citations":[{"source_path":e["source_path"],"file_version_id":e["file_version_id"],"location":e["location"]} for e in inputs]}
        if state=="PROPOSED":
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:reply["artifact_receipt"]=export_engineering_dossier(db,global_db,pid,task.run_id,project_output="Working")
            except (ValueError,OSError,KeyError,TypeError,ImportError) as exc:reply["answer"]+=" Draft export held: "+str(exc)
        return reply
    if not validate_current_context(ctx):return finish("HOLD","Configure engineering context first.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U02","algorithm":"Exact independently selected original statements, candidate links and audited same-unit written arithmetic"})
    try:
        if set(selection)!={"kind","selection"} or selection["kind"]!=KIND:raise ValueError("Exact linked review selection required.")
        inputs,result=snapshot(db,pid,selection["selection"])
        if len({e["file_version_id"] for e in inputs})<2:raise ValueError("At least two exact current source documents required.")
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY",authority_holds=result["holds"])
        task.advance("EXECUTING")
        for c in result["arithmetic_checks"]:
            if c["status"]=="HOLD":continue
            for op,values,expected in ((c["operation"],[x["value"] for x in c["operands"]],c["computed"]),("subtract",[c["computed"],c["expected"]["value"]],c["difference"])):
                r=task.execute("calculator.local",{"operation":op,"inputs":values});calls.append(r)
                if Decimal(r["tool_response"]["result"]["computed_result"])!=Decimal(expected):raise ValueError("Independent arithmetic disagreement.")
        if get_engineering_context(db,pid)!=ctx or canonical(snapshot(db,pid,selection["selection"]))!=canonical([inputs,result]):raise ValueError("Exact source evidence changed.")
        task.advance("CHECKED",checks=[{"check":"Exact current original observations and arithmetic receipts","status":"PASS"},{"check":"Common subject, precedence and physical quantities","status":"HOLD"}])
        return finish("PROPOSED",result["summary"]+" Review-only; engineering holds retained.")
    except (ValueError,OSError,TypeError,KeyError,RuntimeError,ArithmeticError) as exc:return finish("HOLD",str(exc))
def validate_saved_review(db,pid,work):
    inputs,result=snapshot(db,pid,work["linked_selection"]["selection"])
    if canonical([inputs,result])!=canonical([work["inputs"],work["result"]]):raise ValueError("Saved linked evidence or arithmetic changed.")
    expected=[Decimal(x) for c in result["arithmetic_checks"] if c["status"]!="HOLD" for x in (c["computed"],c["difference"])]
    actual=[Decimal(x["tool_response"]["result"]["computed_result"]) for x in work["tool_results"]]
    if actual!=expected:raise ValueError("Saved calculator receipt differs.")
