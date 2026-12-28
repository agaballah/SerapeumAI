"""Explicit native written-value comparison, not a compliance determination.

The engineer selects both exact excerpts, numeric literals and confirms the
measurement criterion/basis. The model cannot select or change any of them.
"""
import json,re
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest,EngineeringWorkCancelled
from src.application.services.engineering_boq_workflow import _source,_identity
from src.application.services.procedure_catalog import status,resolve_reference_roles

METHOD="EXPLICIT_WRITTEN_LIMIT_REVIEW_V1"
FACT_TYPE="project.observation.written_requirement_value"
COMMAND=re.compile(r'^Check applicable requirement limit "([^"\r\n]{1,120})" in "([^"\r\n]{1,250})" (page|line|record) ([0-9]{1,5}) \[([^\[\]]{1,500})\] using \[([^\[\]]{1,80})\] against selected code \[([^\[\]]{1,500})\] using \[([^\[\]]{1,80})\]; same criterion and basis confirmed\.?$',re.I)
def intent(q):return bool(re.match(r"^\s*Check applicable requirement limit\b",q,re.I)) if isinstance(q,str) else False
def norm(s):return " ".join(s.split())

# Independently expressed exact SI factors for bounded length, area and volume.
# Pressure/force/temperature etc. require their own physical-basis contract.
UNIT={
 "mm":("length","m",Decimal(".001")),"cm":("length","m",Decimal(".01")),"m":("length","m",Decimal(1)),"in":("length","m",Decimal(".0254")),"ft":("length","m",Decimal(".3048")),
 "mm2":("area","m2",Decimal(".000001")),"cm2":("area","m2",Decimal(".0001")),"m2":("area","m2",Decimal(1)),"in2":("area","m2",Decimal(".0254")**2),"ft2":("area","m2",Decimal(".3048")**2),
 "m3":("volume","m3",Decimal(1)),"in3":("volume","m3",Decimal(".0254")**3),"ft3":("volume","m3",Decimal(".3048")**3)}
ALIASES={"inch":"in","inches":"in",'"':"in","feet":"ft","foot":"ft","mm²":"mm2","cm²":"cm2","m²":"m2","in²":"in2","ft²":"ft2","m³":"m3","in³":"in3","ft³":"ft3"}
UNIT_RE=r'(?:inches|inch|feet|foot|mm[²2]|cm[²2]|ft[²2³3]|in[²2³3]|m[²2³3]|mm|cm|in|ft|m|")'
NUMBER=re.compile(r'(?<![\w.,+-])(?P<number>[0-9]+(?:\.[0-9]+)?)\s*(?P<unit>'+UNIT_RE+r')(?![\w²³])',re.I)
MIN=re.compile(r"\b(?:minimum|min\.?|not less than|at least|no less than)\b",re.I)
MAX=re.compile(r"\b(?:maximum|max\.?|not exceed|at most|not more than|no more than)\b",re.I)
EQ=re.compile(r"\b(?:equal to|exactly)\b",re.I)
QUALIFIERS=("nominal","clear","gross","net","overall","internal","external","inside","outside","finished","rough","actual")

def _tokens(excerpt,literal):
    text=norm(excerpt);literal=norm(literal)
    found=[m for m in NUMBER.finditer(text) if m.group()==literal]
    if len(found)!=1:raise ValueError("Selected numeric literal must occur exactly once in the selected excerpt.")
    m=found[0];unit=ALIASES.get(m["unit"].lower(),m["unit"].lower())
    if unit not in UNIT:raise ValueError("Unsupported physical dimension.")
    value=Decimal(m["number"])
    if value<=0 or value>Decimal("1000000000"):raise ValueError("Selected dimension outside positive review bounds.")
    secondary=[]
    for other in NUMBER.finditer(text):
        if other.span()==m.span():continue
        # Only an immediately following parenthetic alternate unit is allowed.
        # Other numeric values or conditions must be selected as distinct clauses.
        if not (other.start()>m.end() and re.fullmatch(r"\s*\(\s*",text[m.end():other.start()]) and re.match(r"\s*\)",text[other.end():])):
            raise ValueError("Several numeric dimensions in selected excerpt; narrow to one exact criterion.")
        alt=ALIASES.get(other["unit"].lower(),other["unit"].lower())
        if alt not in UNIT or UNIT[alt][0]!=UNIT[unit][0] or alt==unit:raise ValueError("Ambiguous secondary unit.")
        secondary.append(other.group())
    if len(secondary)>1:raise ValueError("Multiple secondary units.")
    return value,unit,secondary

def _direction(text,*,reference):
    found={name for name,pat in (("MINIMUM",MIN),("MAXIMUM",MAX),("EQUALITY",EQ)) if pat.search(text)}
    if len(found)>1 or (reference and len(found)!=1):raise ValueError("Selected governing excerpt must state exactly one unambiguous inclusive bound.")
    if re.search(r"\b(?:approximately|about|nominal|typical|between|unless|except|if|where|depending)\b",text,re.I):
        raise ValueError("Conditional, nominal, approximate or exception wording requires separate engineering interpretation.")
    return next(iter(found)) if found else "STATED_VALUE"

def _selection(query):
    m=COMMAND.fullmatch(query.strip())
    if not m:raise ValueError("Select both exact excerpts, numeric literals and explicitly confirm the same criterion and basis.")
    criterion,name,kind,index,pquote,plit,rquote,rlit=m.groups()
    return {"criterion":norm(criterion),"file":name,"kind":kind.lower(),"index":int(index),"project_quote":norm(pquote),
            "project_literal":norm(plit),"reference_quote":norm(rquote),"reference_literal":norm(rlit),"basis_confirmation":"ENGINEER_EXPLICIT_SAME_CRITERION_AND_BASIS"}

def _unique_quote(text,quote):
    # Exact characters apart from whitespace; retain original offsets and text.
    chars=[];indices=[];space=None
    for i,ch in enumerate(text):
        if ch.isspace():
            if chars and space is None:space=i
            continue
        if space is not None:chars.append(" ");indices.append(space);space=None
        chars.append(ch);indices.append(i)
    hay="".join(chars);at=[m.start() for m in re.finditer(re.escape(quote),hay)]
    if len(at)!=1:raise ValueError("Selected exact native quote missing or repeated; narrow the source excerpt.")
    a=indices[at[0]];b=indices[at[0]+len(quote)-1]+1
    return {"char_start":a,"char_end_exclusive":b,"exact_text":text[a:b]}

def source_snapshot(db,project_id,selection):
    name=selection["file"];ext=Path(name).suffix.lower().lstrip(".");kind=selection["kind"];i=selection["index"]
    if i<1 or (ext,kind) not in (("pdf","page"),("txt","line"),("docx","record")):raise ValueError("Choose exact PDF page, TXT line or DOCX logical record.")
    row,archive=_source(db,project_id,name,ext,allow_partial_pdf_review=ext=="pdf")
    if ext=="pdf":
        from src.infra.services.document_reader_process import execute_document_review
        from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
        payload,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_native_text_set","page":i,"backend":"pdfium","pages":[i],"mode":"bid"})
        exact=payload["pages"][0]["text"]
        receipt=read_page(db,row["file_version_id"],i)
        loc=locate_native_quote(receipt,selection["project_quote"])
        if loc.get("status")!="EXACT_NATIVE_QUOTE":raise ValueError("Exact unique native drawing quotation is missing or unqualified: "+str(loc.get("reason")))
        original=_unique_quote(exact,selection["project_quote"])
        identity=_identity(row,"selected written requirement",f"PDF page {i}, exact native quote",selection["project_quote"])
        identity.update(native_quote=loc,original_native_span=original,page_no=i)
    else:
        from src.application.services.engineering_document_workflow import _read
        records=_read(db,row,explicit_native=True)
        if i>len(records):raise ValueError("Selected native logical record unavailable.")
        record=records[i-1];original=_unique_quote(record["text"],selection["project_quote"])
        identity=_identity(row,"selected written requirement",record["location"],selection["project_quote"])
        identity.update(original_native_span=original,record_index=i)
    return identity

def selected_reference(db,global_db,project_id,choice,selection):
    if global_db is None:raise ValueError("Open the selected professional reference library.")
    method=status(db,global_db,project_id,"U01",include_policies=False)
    if method["state"]!="BOUND_REVIEW_ONLY":raise ValueError("Select the exact applicable review method first.")
    m=method["binding"]["source"]
    refs=resolve_reference_roles(db,global_db,project_id,governing_reference=choice,
        method_reference={"standard_id":m["standard_id"],"path":m["locator"]},target="U01")
    g=refs["governing"]
    if not re.search(r"(?<!\w)"+re.escape(selection["criterion"].casefold())+r"(?!\w)",norm(refs["method"]["excerpt"]).casefold()):
        raise ValueError("Selected review method does not explicitly address the same stated criterion.")
    if g["source_type"] not in ("CODE","STANDARD","MANUAL"):raise ValueError("Selected method is not a governing requirement source.")
    span=_unique_quote(g["excerpt"],selection["reference_quote"])
    return refs,span

def evaluate(selection,call=None):
    p,r=selection["project_quote"],selection["reference_quote"];criterion=selection["criterion"].casefold()
    if not all(re.search(r"(?<!\w)"+re.escape(criterion)+r"(?!\w)",x.casefold()) for x in (p,r)):
        raise ValueError("Same exact physical criterion must be stated in both excerpts.")
    for q in QUALIFIERS:
        if bool(re.search(r"\b"+q+r"\b",p,re.I))!=bool(re.search(r"\b"+q+r"\b",r,re.I)):
            raise ValueError("Physical basis qualifier differs: "+q)
    pv,pu,ps=_tokens(p,selection["project_literal"]);rv,ru,rs=_tokens(r,selection["reference_literal"])
    pd=_direction(p,reference=False);rd=_direction(r,reference=True)
    if pd not in (rd,"STATED_VALUE"):raise ValueError("Selected project and reference bounds have different directions.")
    dim,base,pfactor=UNIT[pu];rdim,rbase,rfactor=UNIT[ru]
    if (dim,base)!=(rdim,rbase):raise ValueError("Selected source quantities have incompatible dimensions.")
    if pu!=ru and (ps or rs):raise ValueError("Alternate published units may be rounded; select the same authored unit basis before comparing.")
    a,b=pv*pfactor,rv*rfactor
    if call:
        for v,u,expected in ((pv,pu,a),(rv,ru,b)):
            x=Decimal(call("unit_conversion.local",{"value":str(v),"from_unit":u,"to_unit":base,"dimension":dim},"converted_value"))
            if x!=expected:raise ValueError("Independent unit conversion disagrees.")
        delta=Decimal(call("calculator.local",{"operation":"subtract","inputs":[str(a),str(b)]},"computed_result"))
        if delta!=a-b:raise ValueError("Independent subtraction disagrees.")
    else:delta=a-b
    satisfied={"MINIMUM":a>=b,"MAXIMUM":a<=b,"EQUALITY":a==b}[rd]
    canonical=lambda x:format(x.normalize(),"f")
    return {"comparison_scope":METHOD,"criterion":selection["criterion"],"basis_confirmation":selection["basis_confirmation"],
        "project_direction":pd,"reference_direction":rd,"project_literal":selection["project_literal"],"reference_literal":selection["reference_literal"],
        "project_quote":p,"reference_quote":r,
        "project_secondary_uncompared":ps,"reference_secondary_uncompared":rs,"base_unit":base,"physical_dimension":dim,
        "project_base":canonical(a),"reference_base":canonical(b),"project_minus_reference":canonical(delta),
        "relation":"WITHIN_SELECTED_NUMERICAL_BOUND" if satisfied else "OUTSIDE_SELECTED_NUMERICAL_BOUND",
        "summary":"Selected written numerical requirement aligns with the selected bound." if satisfied else "Selected written numerical requirement differs in the limiting direction; clarify before use.",
        "holds":["Only the two expressly selected written excerpts; no actual physical measurement, code applicability, other conditions, exceptions, conflicting project requirements or compliance determination.",
                 "Engineer confirmed the compared criterion and basis; independently review full original clauses, applicable editions and physical evidence before deciding."],
        "can_govern_truth":False,"approval_allowed":False}

def project_fact(db,project_id,query,selection,identity):
    from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
    v,u,secondary=_tokens(selection["project_quote"],selection["project_literal"])
    val={"criterion":selection["criterion"],"value":str(v),"unit":u,"literal":selection["project_literal"],"secondary_uncompared":secondary,"quote":selection["project_quote"]}
    loc={"query":query,"location_label":identity["location"],"source_receipt":identity}
    fid="fact_written_requirement_"+sha256(json.dumps([project_id,identity["source_sha256"],val,loc],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return Fact(fid,project_id,FACT_TYPE,"selected_written_requirement",selection["criterion"],{"file_version_id":identity["file_version_id"]},
        {"authority":"SOURCE_WORDING_REVIEW_ONLY"},ValueType.JSON,val,None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(identity["file_version_id"],loc,"deterministic")],db._ts(),db._ts())

def verify_project_fact(db,project_id,query,selection,identity):
    f=project_fact(db,project_id,query,selection,identity)
    row=db.execute("SELECT status,fact_type,method_id,value_json FROM facts WHERE project_id=? AND fact_id=?",(project_id,f.fact_id)).fetchone()
    loc=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(f.fact_id,)).fetchall()
    if (not row or tuple(row[:3])!=("CANDIDATE",FACT_TYPE,METHOD) or json.loads(row[3])!=f.value or
        {(v[0],json.dumps(json.loads(v[1]),sort_keys=True),v[2]) for v in loc}!={(i.file_version_id,json.dumps(i.location,sort_keys=True),i.input_kind) for i in f.inputs}):
        raise ValueError("Selected written requirement fact or exact source lineage changed.")
    return f

def review_fact(db,fact,result):
    try:
        [loc]=db.execute("SELECT location_json FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        q=json.loads(loc[0])["query"];selection=_selection(q);identity=source_snapshot(db,db.project_id,selection)
        f=verify_project_fact(db,db.project_id,q,selection,identity)
        if f.fact_id!=fact["fact_id"]:raise ValueError("Selected candidate identity changed.")
        result.update(status="REVIEW_ONLY",reason="EXACT_WRITTEN_SOURCE_VALUE_NOT_PHYSICAL_COMPLIANCE",unique_matching_hashes=1,matches=[{
            "relation":"NATIVE_WRITTEN_REQUIREMENT","source_path":identity["source_path"],"file_version_id":identity["file_version_id"],
            "page_no":identity.get("page_no"),"location_label":identity["location"],"literal":selection["project_quote"]}])
    except (ValueError,KeyError,OSError,TypeError,RuntimeError):result["reason"]="WRITTEN_REQUIREMENT_SOURCE_OR_CANDIDATE_CHANGED"
    return result

def reference_records(global_db,refs):
    return [{**v,"source_path":json.loads(global_db.get_standard(v["standard_id"])["meta"])["source_path"],
             "path":v["locator"],"method_quote":v["excerpt"]} for v in refs.values()]

def run(db,global_db,project_id,query,*,governing_reference=None):
    ctx=get_engineering_context(db,project_id);inputs=[];refs={};references=[];span=None;result=None;calls=[];selection=None
    task=EngineeringRequest(db,project_id,query,global_db=global_db,journey="U01",intent=METHOD,deliverable="Explicit selected written numerical requirement check",
        allowed_tools=("unit_conversion.local","calculator.local"),max_calls=3)
    def finish(state,reason):
        work={"run_id":task.run_id,"project_id":project_id,"engineering_context":ctx,"phase":(ctx or {}).get("stage"),"formula_id":METHOD,"state":state,"reason":reason,
              "inputs":inputs,"references":references,"reference_roles":refs,"reference_span":span,"selection":selection,"tool_results":calls,"result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        holds=[reason] if state=="HOLD" else result["holds"]+task.data.get("authority_holds",[])
        task.finish(state,work,classification="REQUIREMENT_EVIDENCE_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",holds=holds)
        response={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":work,
                  "citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i.get("location",i.get("path"))} for i in inputs+references]}
        if state=="PROPOSED":
            response["answer"]+=f" {result['project_literal']} versus {result['reference_literal']}; difference {result['project_minus_reference']} {result['base_unit']}. Written values only; engineer must review applicability and exceptions, not compliance."
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project_id,task.run_id,project_output="Working")
            except (ValueError,OSError,KeyError,TypeError) as exc:response["answer"]+="\nDraft export held: "+str(exc)
        return response
    try:
        if not validate_current_context(ctx):raise ValueError("Set current engineering context first.")
        task.advance("CONTEXT_RESOLVED",context=ctx)
        selection=_selection(query);identity=source_snapshot(db,project_id,selection);inputs.append(identity)
        refs,span=selected_reference(db,global_db,project_id,governing_reference,selection)
        references=reference_records(global_db,refs)
        evaluate(selection) # all comparability/qualification checks before any tool call
        task.advance("METHOD_SELECTED",method={"procedure":"U01","algorithm":METHOD,"criterion":selection["criterion"],"basis":selection["basis_confirmation"]})
        policy=status(db,global_db,project_id,"U01")
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,reference=refs["governing"],method_authority=policy["state"],authority_holds=policy["holds"])
        task.advance("EXECUTING")
        def call(tool,args,key):
            t=task.execute(tool,args);calls.append(t);return t["tool_response"]["result"][key]
        result={**evaluate(selection,call),"reference_original_span":span}
        if source_snapshot(db,project_id,selection)!=identity or selected_reference(db,global_db,project_id,governing_reference,selection)!=(refs,span) or get_engineering_context(db,project_id)!=ctx:
            raise ValueError("Selected source, governing excerpt, method or project context changed.")
        from src.domain.facts.repository import FactRepository
        FactRepository(db).save_facts([project_fact(db,project_id,query,selection,identity)])
        task.advance("CHECKED",checks=[{"check":"exact source and reference original excerpts","status":"PASS"},{"check":"independent conversion and arithmetic","status":"PASS"},{"check":"physical applicability and compliance","status":"REVIEW_ONLY"}])
        return finish("PROPOSED",result["summary"])
    except EngineeringWorkCancelled:raise
    except (ValueError,OSError,KeyError,TypeError,RuntimeError) as exc:return finish("HOLD",str(exc))

def validate_saved(db,global_db,project_id,query,work):
    selection=_selection(query)
    if selection!=work["selection"]:raise ValueError("Selected written requirement changed.")
    identity=source_snapshot(db,project_id,selection);g=work["reference_roles"]["governing"]
    refs,span=selected_reference(db,global_db,project_id,(g.get("governing_selection") or {"standard_id":g["standard_id"],"path":g["locator"]}),selection)
    if [identity]!=work["inputs"] or refs!=work["reference_roles"] or reference_records(global_db,refs)!=work["references"] or span!=work["reference_span"] or {**evaluate(selection),"reference_original_span":span}!=work["result"]:
        raise ValueError("Selected source, reference or written numerical review changed.")
    verify_project_fact(db,project_id,query,selection,identity)
    # Check tool receipts against the independently recomputed calls as well.
    expected=[]
    def receipt(t,args,key):
        index=len(expected);expected.append((t,args,key))
        try:
            r=work["tool_results"][index];attempt=work["request_envelope"]["attempts"][index]
        except IndexError as exc:raise ValueError("Saved arithmetic receipt missing.") from exc
        if (r["tool_id"]!=t or r["response_status"]!="success" or not r["audit_accepted"] or r.get("can_govern_truth") is not False
                or attempt.get("tool_id")!=t or attempt.get("arguments")!=args or attempt.get("status")!="SUCCEEDED" or attempt.get("response")!=r):
            raise ValueError("Saved arithmetic receipt changed.")
        return r["tool_response"]["result"][key]
    if {**evaluate(selection,receipt),"reference_original_span":span}!=work["result"] or len(expected)!=len(work["tool_results"]) or len(expected)!=len(work["request_envelope"]["attempts"]):raise ValueError("Saved arithmetic tool record changed.")
