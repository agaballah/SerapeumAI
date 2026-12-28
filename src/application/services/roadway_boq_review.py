"""Whole selected roadway tender register and written station takeoff review.

Existing issuer issue-chain, protected native table, original source quotes,
raw receipt custody and U04 deterministic calculator. No geometric inference,
material grade assumption, governing edition, payment or pricing decision.
"""
from decimal import Decimal as D, ROUND_HALF_UP
import re,json
from src.application.services import tender_schedule_reconciliation as tender
from src.application.services.ruled_table_source_review import review_current_pdf_table,save_table_review,_table_fact
from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
from src.application.services.drawing_note_review import _oriented_labels
from src.application.services.source_recovery import _source as raw_source,_append,_rows,digest
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
from src.domain.facts.repository import FactRepository

KIND="ROADWAY_TENDER_BOQ_STATION_RECONCILIATION_V1"
BASIS="MODEL_SELECTED_APPROVED_ROADWAY_BOQ_REVIEW"
SCENARIO={"scenario_id":"ROADWAY_TENDER_BOQ_REVIEW","procedure":"U04","method":KIND,"description":"Compare complete selected issued tender and drawing schedule chain with explicit project measurement clause, native roadway station and source-column evidence, deterministic written-station takeoff and explicit unmeasured/authority holds."}
REQUEST=re.compile(r'\s*(?:prepare|review|create)\s+(?:a\s+)?roadway tender BOQ reconciliation from\s+("[^"\r\n]+\.pdf"(?:\s*,\s*"[^"\r\n]+\.pdf"){2,8}\s+and\s+"[^"\r\n]+\.pdf")[.]?\s*',re.I)
def intent(q):return isinstance(q,str) and bool(re.search(r'\broadway tender BOQ reconciliation\b',q,re.I))
def norm(x):return " ".join(str(x).split())
def textnum(x):
    if not re.fullmatch(r"\d+(?:,\d{3})*(?:\.\d+)?",x):raise ValueError("Explicit nonnegative native quantity required.")
    v=D(x.replace(",",""))
    if not v.is_finite() or v>10**9:raise ValueError("Invalid native quantity.")
    return v
def val(x):return format(D(x),"f")
def unit(x):return {"TONS":"TON","GALS":"GAL"}.get(x,x)
# Approved schematic table categories only. Item-number assignments are not
# assumed; exact current proposal description, unit and authored header
# identify a unique bounded category. Technical grade/details remain held.
RULES=[
 ("preservation",13,["BINDER","BITUMEN","(GAL)"],r"Binder Bitumen, MC-3000","GAL"),
 ("preservation",14,["AGGREGATE","ROADWAY","COVER","(TON)"],r"Aggregate, Roadway Cover, 3/8\W","TON"),
 ("preservation",15,["FOG","SEAL","(GAL)"],r"Asphalt Emulsion\s*[-–—]\s*Fog Seal \(HMA Pavement\)","GAL"),
 ("preservation",8,["FULL","DEPTH PATCH","(SY)"],r"Patches, Full-Depth Finish, 6-inch, by Area, HMA","SY"),
 ("preservation",9,["FULL","DEPTH PATCH","LENGTH > 50'","(SY)"],r"Patches, Full-Depth Finish, by Area \(Greater than 50 ft in length\)","SY"),
 ("preservation",7,["FULL","DEPTH","PATCH","COUNT"],r"Patches, Full-Depth Finish, 6-inch, by Count, HMA","EACH"),
 ("preservation",10,["SUBBASE,",'6"'," (CY)".strip()],r"Subbase \(Patches\)","CY"),
 ("resurfacing",10,["PAVEMENT","SCARIFICATION","(SY)"],r"Pavement Scarification","SY"),
 ("resurfacing",8,["THIN LIFT","SURFACE","(TON)"],r"Hot Mix Asphalt, Thin Lift Surface, 3/8 In. Mix","TON"),
 ("resurfacing",6,["2-2\" LIFTS","INTERMEDIATE","(TON)"],r"Hot Mix Asphalt Standard Traffic, Intermediate Course, 1/2\W","TON"),
 ("preservation",16,["SLURRY","LEVEL","(MILE)"],r"Slurry Level","MILE"),
 ("preservation",17,["SURFACE","PREPARATION","SLURRY","(MILE)"],r"Surface Preparation-Slurry","MILE"),
 ("preservation",18,["ASPHALT","EMULSION","SLURRY","(GALS)"],r"Asphalt Emulsion-Slurry Level, Wedge, Treatment","GAL")]
STATION=re.compile(r'^(\d+)\+(\d+(?:\.\d+)?)(?:\s+(?:Ford|Bridge))?\s*-\s*(\d+)\+(\d+(?:\.\d+)?)(?:\s+(?:Ford|Bridge))?$')

def _raw_table(db,s,heading,ncols):
    rec=review_current_pdf_table(db,s);t=rec["table"];nt=t.get("native") or {}
    if t["status"]!="NATIVE_TABLE_REVIEW_ONLY" or rec["source_native_binding"]!="STORED_SOURCE_MATCHED" or t.get("deskew") is not None:raise ValueError("Exact unrotated current native roadway table required.")
    rows=nt["rows"]
    if len(rows)<4 or rows[0]["cells"][0]["native_literal"]!=heading:raise ValueError("Exact selected roadway table title missing.")
    # Full selected body/total inventory, not a filter of convenient numeric rows.
    out=[]
    for r in rows[2:]:
        cells=r["cells"]
        if r["status"]!="ROW_GEOMETRY_REVIEW_ONLY" or len(cells)!=ncols or any(c["column"]!=i or c["column_span"]!=1 or c.get("native_reading_status")!="NATIVE_SOURCE_REVIEW_ONLY" for i,c in enumerate(cells)):raise ValueError("Body or totals grid held; no missing row inferred.")
        out.append({"row":r["row"],"cells":[{k:c.get(k) for k in ("column","bbox","native_literal","source_char_indices","native_source_segments")} for c in cells]})
    body=[r for r in out if r["cells"][0]["native_literal"]]
    totals=[r for r in out if not r["cells"][0]["native_literal"] and any(c["native_literal"] for c in r["cells"])]
    if not body or len(body)>100 or not totals or len({r["cells"][0]["native_literal"] for r in body})!=len(body):raise ValueError("Incomplete or repeated roadway source row identity.")
    raw=read_page(db,s["file_version_id"],s["page"])
    if raw["status"]!="NATIVE_TEXT_CAPTURED" or raw["manifest"]["rotation"]!=0 or raw["manifest"]["unresolved_native_characters"]:raise ValueError("Positioned native header source incomplete.")
    labels=_oriented_labels(raw["characters"],raw["manifest"]["page_bbox"],0,max_groups=10000,max_text=200000)
    # The incumbent row reader marks complex merged header held; re-read
    # exact native line labels in each body column's physical projection.
    hr=rows[1];boxes=[c["bbox"] for c in hr["cells"]] if hr["cells"] else [hr["bbox"]]
    y0=min(b[1] for b in boxes);y1=max(b[3] for b in boxes);px=t["pixels_per_display_point"];crop=t["display_crop_points"];ph=raw["manifest"]["page_bbox"][3]
    headers=[]
    for c in body[0]["cells"]:
        x0=crop[0]+c["bbox"][0]/px;x1=crop[0]+c["bbox"][2]/px
        low=ph-crop[1]-y1/px;high=ph-crop[1]-y0/px
        ls=[l for l in labels if x0<=(l["bbox_user_points"][0]+l["bbox_user_points"][2])/2<x1 and low<=(l["bbox_user_points"][1]+l["bbox_user_points"][3])/2<=high]
        headers.append({"column":c["column"],"header_bounds":[x0,low,x1,high],"source_labels":ls,"geometry_hold":hr["status"],"source_manifest":raw["manifest"]["chunk_set_sha256"]})
    ident,_,_=raw_source(db,s["file_version_id"]);entry={"state":"EXPLICIT_ORIGINAL_ROADWAY_TABLE_REINSPECTION","page":s["page"],"selection":s,"heading":heading,"input_sha256":digest([ident,s,t["source_pixels_sha256"],t["native_text_manifest"]])}
    plan={"source":ident,"assessment_sha256":digest([ident,entry])}
    rid=_append(db,plan,"DISPOSITION","EXACT_NATIVE_ROADWAY_TABLE_REINSPECTED",s["page"],{"entry":entry,"receipt":rec},entry["input_sha256"])
    return {"heading":heading,"body":body,"totals":totals,"empty_rows":[r for r in out if r not in body and r not in totals],"headers":headers,"raw_receipt_id":rid,"source":ident,"selection":s},rec

def _header(table,i,phrases):
    h=table["headers"][i];labels=h["source_labels"]
    # Exact required word spans only. Preserve authored control separator in
    # source label receipt; never guess removed punctuation or a grade.
    found=[]
    for p in phrases:
        matches=[l for l in labels if p==l["literal"] or (l["literal"].endswith("\u0002") and p==l["literal"][:-1])]
        if len(matches)!=1:raise ValueError("Unqualified or ambiguous header "+p+" in "+table["heading"]+" column "+str(i))
        found.append(matches[0])
    return {**h,"selected_exact_labels":found}
def _project_method(db,s):
    v=s["specification"]["file_version_id"];pages=s["specification"]["pages"]
    if len(pages)!=3:raise ValueError("Select exact contents and measurement clause pages.")
    pp=tender._pages(db,v,pages);r,t,raw=pp[pages[-1]]
    if "END OF SECTION 01250" not in t or "MEASUREMENT AND BASIS OF PAYMENT" not in t:raise ValueError("Exact project measurement/payment section not established.")
    clauses=[]
    for code in ("1.02","1.03","1.04","1.05","1.06"):
        m=re.search(r'(?m)^'+re.escape(code)+r'\s+.*?(?=\n1\.\d\d\s|\nEND OF SECTION 01250)',t,re.S)
        if not m:raise ValueError("Missing project measurement basis section "+code)
        clauses.append(tender._quote(r,pages[-1],raw,m[0].strip(),"Project measurement/payment §01250 "+code))
    if not all(x in norm(" ".join(v["quote"] for v in clauses)).casefold() for x in ("responsible for verifying all quantities","not intended to be used","preparing his own quantity takeoff")):raise ValueError("Project tender takeoff clause not established.")
    editions=[]
    for n,head in zip(pages[:2],("Division 20. Equipment Requirements:","Division 26. Roadside Development:")):
        rr,tt,raw=pp[n];pattern=re.escape(head)+r'\s+Iowa DOT Standard Specifications for Highway and Bridge Construction, Series 2015, including GS-23005 revisions'
        m=re.search(pattern,tt)
        if not m:raise ValueError("Exact project edition declaration unavailable.")
        editions.append(tender._quote(rr,n,raw,m[0],"Project referenced specification edition"))
    return clauses,editions
def snapshot(db,s):
    if set(s)!={"kind","tender_selection","preservation_table","resurfacing_table","specification"} or s["kind"]!=KIND:raise ValueError("Select complete issuer issue chain, two current C.02 table regions and project clause pages.")
    t=s["tender_selection"];vid=t["revised_table"]["file_version_id"]
    if any(s[n]["file_version_id"]!=vid for n in ("preservation_table","resurfacing_table")) or s["preservation_table"]["page"]!=s["resurfacing_table"]["page"] or s["specification"]["file_version_id"]!=t["manual_proposal"]["file_version_id"]:raise ValueError("Selected quantity source and project clauses must belong to exact current issue chain.")
    inputs,issue,tables=tender.snapshot(db,t)
    upper,ur=_raw_table(db,s["preservation_table"],"ROADWAY PAVEMENT PRESERVATION",19);lower,lr=_raw_table(db,s["resurfacing_table"],"RESURFACING",11)
    clauses,editions=_project_method(db,s);inputs+=clauses+editions
    for z in (upper,lower):
        r=tender._source(db,z["source"]["file_version_id"])
        inputs.append(tender._ref(r,z["selection"]["page"],z["heading"],{"status":"EXACT_NATIVE_TABLE_RECEIPT","raw_reinspection_receipt_id":z["raw_receipt_id"]},"Complete selected roadway source table"))
    return inputs,issue,{"preservation":upper,"resurfacing":lower},clauses,editions,(*tables,ur,lr)

def evaluate(issue,tables,call=None):
    def calc(op,*a):
        z=[D(v) for v in a]
        x=z[0]-z[1] if op=="subtract" else z[0]*z[1] if op=="multiply" else z[0]/z[1] if op=="divide" else sum(z)
        if call and D(call(op,[val(v) for v in z]))!=x:raise ValueError("Independent audited arithmetic differs.")
        return x
    def body_v(row,c):return row["cells"][c]["native_literal"]
    upper=tables["preservation"];lower=tables["resurfacing"]
    for i,p in ((0,["LOCATION"]),(1,["LENGTH","(FT)"]),(2,["WIDTH","(FT)"]),(3,["AREA","(SY)"]),(10,["PAVEMENT","SCARIFICATION","(SY)"])):_header(lower,i,p)
    segments=[];prior_end=None;squares=[]
    for r in lower["body"]:
        location=body_v(r,0);m=STATION.fullmatch(location)
        if not m:raise ValueError("Complete exact resurfacing station endpoints required.")
        a,b,c,d=map(D,m.groups());lo=a*100+b;hi=c*100+d
        if hi<=lo or prior_end is not None and lo<prior_end:raise ValueError("Reversed or overlapping station intervals.")
        prior_end=hi;length=calc("subtract",hi,lo);width=textnum(body_v(r,2))
        if length!=textnum(body_v(r,1)) or width<=0:raise ValueError("Station endpoints/stated width discrepancy.")
        sq=calc("multiply",length,width);squares.append(sq);area=calc("divide",sq,9);display=area.quantize(D(".1"),rounding=ROUND_HALF_UP)
        if display!=textnum(body_v(r,3)) or display!=textnum(body_v(r,10)):raise ValueError("Written station geometry does not reconcile with recorded resurfacing/scarification row.")
        segments.append({"row":r["row"],"station":location,"start_ft":val(lo),"end_ft":val(hi),"length_ft":val(length),"width_ft":val(width),"plan_area_sy":val(area),"display_area_sy":val(display),"source_cells":[r["cells"][i] for i in (0,1,2,3,10)]})
    square_total=calc("sum",*squares);area_total=calc("divide",square_total,9);display_total=area_total.quantize(D(".1"),rounding=ROUND_HALF_UP)
    out=[];used=set();grade_totals={}
    for i,phrases in ((7,["INTERMEDIATE","ASPHALT BINDER","5%","(TON)"]),(9,["SURFACE","ASPHALT BINDER","8%","(TON)"])):
        h=_header(lower,i,phrases);vals=[body_v(r,i) for r in lower["totals"] if body_v(r,i)]
        if len(vals)!=1:raise ValueError("Ambiguous raw ungraded binder total.")
        grade_totals[str(i)]={"header":h,"printed_ungrouped_grade_total":vals[0],"body_values":[body_v(r,i) for r in lower["body"]],"grade_association":"HELD_NOT_AUTHORED_IN_THIS_TABLE"}
    for row in issue["rows"]:
        item=row["item"];x=row["issued_proposal"];desc=x["description"];qty=textnum(x["quantity_literal"]);u=x["unit"]
        matches=[rule for rule in RULES if re.fullmatch(rule[3],desc,re.I) and unit(u)==rule[4]]
        state="ISSUER_REGISTER_ONLY_NO_INDEPENDENT_TAKEOFF";candidate=None;plan=None
        if not row["quantity_unit_match"] or not row["current_description_match"]:state="ISSUER_SOURCE_DISAGREEMENT_HOLD"
        elif re.match(r"Asphalt Binder, PG",desc,re.I):state="TYPE_GRADE_ASSOCIATION_HOLD"
        elif len(matches)==1:
            lane,col,phrases,_,_=matches[0];tab=tables[lane];key=(lane,col)
            if key in used:raise ValueError("One source column mapped to multiple proposal items.")
            used.add(key);header=_header(tab,col,phrases)
            explicit=[[r["row"],r["cells"][col]] for r in tab["body"] if body_v(r,col)!=""]
            if not explicit:raise ValueError("No explicit quantity in mapped source column.")
            values=[textnum(c["native_literal"]) for _,c in explicit]
            st=calc("sum",*values);tot=[[r["row"],r["cells"][col]] for r in tab["totals"] if body_v(r,col)!=""]
            if len(tot)!=1:raise ValueError("Missing/ambiguous current printed total.")
            shown=textnum(tot[0][1]["native_literal"]);delta=calc("subtract",st,qty)
            candidate={"lane":lane,"column":col,"header":header,"source_body_cells":explicit,"source_total_cell":tot[0],"explicit_cell_sum":val(st),"printed_total":val(shown),"delta_vs_issued":val(delta),"source_unit_label":u,"scope":"SUM_OF_EXPLICIT_WRITTEN_COLUMN_CANDIDATES_NOT_PHYSICAL_MEASUREMENT"}
            state="SOURCE_COLUMN_MATCH_UNMEASURED" if st==shown==qty else "SOURCE_COLUMN_DISAGREEMENT_HOLD"
            if lane=="resurfacing" and col==10:
                plan={"square_feet_total":val(square_total),"written_station_area_sy":val(area_total),"display_area_sy":val(display_total),"delta_vs_issued":val(calc("subtract",display_total,qty)),"basis":"Declared station endpoints and written widths; rectangular plan envelope, no field or pavement surface acceptance."}
                state="WRITTEN_STATION_DESIGN_TAKEOFF_MATCH" if display_total==st==shown==qty else "WRITTEN_STATION_DESIGN_TAKEOFF_DISAGREEMENT_HOLD"
        out.append({"item":item,"description":desc,"issuer_quantity":x["quantity_literal"],"issuer_unit":u,"issuer_source":x["source"],"revised_drawing_quantity":row["revised_drawing"]["quantity_literal"],"revised_drawing_unit":row["revised_drawing"]["unit"],"revised_drawing_source":row["revised_drawing"]["source"],"source_match":row["status"],"historical_description_changed":row["historical_description_changed"],"issuer_scope_links":row["issuer_scope_links"],"status":state,"column_comparison":candidate,"design_takeoff":plan,"actual_payable_quantity":None})
    if not any(r["design_takeoff"] for r in out):raise ValueError("No complete eligible scarification station workgroup.")
    return out,segments,grade_totals

def select(db,pid,q,llm,s):
    if not intent(q):return None
    from src.application.services.task_interpretation import _clarify,_mapped,_sources,SCENARIO_SYSTEM
    hold=lambda reason:_clarify(q,reason,reason)
    m=REQUEST.fullmatch(q)
    if not m or not isinstance(s,dict) or s.get("kind")!=KIND:return hold("Select exact original/revised/source proposal chain, two current roadway quantity tables and exact project clause pages; no pricing or approval.")
    try:
        names=re.findall(r'"([^"]+)"',m[1]);sources=_sources(db,pid,{"pdf"});vids=set()
        for n in names:
            hits=[x for x in sources if x["name"].casefold()==n.casefold()]
            if len(hits)!=1:raise ValueError("Exact named project source unavailable.")
            vids.add(hits[0]["file_version_id"])
        if len(vids)!=len(names) or vids!={x["file_version_id"] for x in s["tender_selection"]["identity_pages"]}:raise ValueError("Exact issuer group mismatch.")
        for v in vids:tender._source(db,v)
    except (ValueError,KeyError,TypeError,OSError,RuntimeError) as e:return hold(str(e))
    if llm is None or not hasattr(llm,"chat_json"):return hold("Local approved scenario selector unavailable.")
    schema={"type":"object","properties":{"scenario":{"type":"string","enum":[SCENARIO["scenario_id"],"CLARIFY"]},"source":{"type":"string","enum":["S1","NONE"]}},"required":["scenario","source"],"additionalProperties":False}
    try:r=llm.chat_json(system=SCENARIO_SYSTEM,user=json.dumps({"request":q,"scenario_choices":{SCENARIO["scenario_id"]:SCENARIO["description"]},"source_choices":{"S1":names},"authority":"REVIEW_ONLY"}),schema=schema,enforce_transport_schema=True,task_type="universal",temperature=0,max_tokens=80)
    except Exception:r=None
    if r!={"scenario":SCENARIO["scenario_id"],"source":"S1"}:return hold("Approved source-specific roadway review not selected.")
    rec=_mapped(q,q,"U04",s);rec.update(basis=BASIS,scenario_id=SCENARIO["scenario_id"],approved_scenario=SCENARIO,model_selection=r);return rec

def run(db,g,pid,q,s):
    from src.application.services.task_interpretation import current_interpretation
    ctx=get_engineering_context(db,pid);task=EngineeringRequest(db,pid,q,global_db=g,journey="U04",intent=KIND,deliverable="Source-linked roadway tender BOQ and written station area review",allowed_tools=("calculator.local",),max_calls=100)
    inputs=[];result=None;tools=[]
    def finish(state,reason):
        work={"run_id":task.run_id,"project_id":pid,"engineering_context":ctx,"state":state,"reason":reason,"inputs":inputs,"references":[],"tool_results":tools,"result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,work,classification="SOURCE_EVIDENCE_REVIEW" if result else "UNRESOLVED",holds=result["holds"] if result else [reason])
        reply={"answer":reason,"mode":"answered" if result else "refused","supporting_only":True,"engineering_work_run":work,"citations":[{k:x[k] for k in ("source_path","file_version_id","location")} for x in inputs]}
        if result:
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:reply["artifact_receipt"]=export_engineering_dossier(db,g,pid,task.run_id,project_output="Working")
            except (ValueError,OSError,TypeError,KeyError) as exc:reply["answer"]+=" Draft export held: "+str(exc)
        return reply
    try:
        if (current_interpretation() or {}).get("basis")!=BASIS or not validate_current_context(ctx) or ctx["stage"]!="TENDER":raise ValueError("Approved exact tender context and roadway scenario required.")
        task.advance("CONTEXT_RESOLVED",context=ctx)
        inputs,issue,tables,clauses,editions,receipts=snapshot(db,s)
        task.advance("METHOD_SELECTED",method={"procedure":"U04","algorithm":"Current project §01250 own tender takeoff and same-unit quantity reconciliation. Written stations/widths plan area; external edition unresolved.","authority":"PROJECT_CLAUSES_REVIEW_ONLY"})
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY",authority_holds=["Conflicting project 2015 series and GS-23005 revision applicability; no governing reference adopted.","No field or accepted work evidence."])
        task.advance("EXECUTING")
        def call(op,args):
            r=task.execute("calculator.local",{"operation":op,"inputs":args});tools.append(r);return r["tool_response"]["result"]["computed_result"]
        rows,segments,grades=evaluate(issue,tables,call)
        if get_engineering_context(db,pid)!=ctx:raise ValueError("Current engineering context changed.")
        # Source custody and explicit raw C.02 receipts already persisted;
        # only then separate existing review-only tender/ruled table facts.
        fids=[save_table_review(db,t) for t in receipts];fs=tender._source_facts(db,issue);FactRepository(db).save_facts(fs)
        if not tender._validate_facts(db,fs):raise ValueError("Current separate tender facts differ.")
        counts={state:sum(r["status"]==state for r in rows) for state in sorted({r["status"] for r in rows})}
        result={"comparison_scope":KIND,"selection":s,"summary":f"{len(rows)} complete current tender item dispositions: {sum(r['design_takeoff'] is not None for r in rows)} complete written-station design takeoff and {sum(r['column_comparison'] is not None for r in rows)} C.02 explicit source-column checks. No payable quantity or governing standard approval.","row_register":rows,"segments":segments,"source_tables":tables,"ungraded_binder_totals":grades,"counts":counts,"project_clause_receipts":clauses,"project_edition_receipts":editions,"issuer_date_holds":issue["issuer_date_holds"],"issuer_scope_links":issue["issuer_scope_links"],"project_source_inventory":issue["project_source_inventory"],"table_fact_ids":fids,"source_fact_ids":[f.fact_id for f in fs],"approval_allowed":False,"can_govern_truth":False,"holds":[*issue["holds"],"Project edition declaration cites Iowa DOT Series2015 including GS-23005; external edition applicability must be resolved by issuer before professional/payment decision. No external source admitted as governing.","Unqualified asphalt binder grades 11/12 remain distinct from ungraded source totals; no inferred assignment or rounding.","Source column totals are arithmetic of written estimated table values, not independent physical field measurement; technical grade/material details, missing actual work and payment record require engineer review.","Only written station and stated width plan envelope calculated, not surface slope, actual width, accepted construction or full physical takeoff."]}
        task.advance("CHECKED",checks=[{"check":"Complete source item groups and source-bound exact written quantities","status":"PASS"},{"check":"Independent audited station and same-unit source arithmetic","status":"PASS"},{"check":"External edition, actual accepted work and payment","status":"HOLD"}])
        return finish("PROPOSED",result["summary"])
    except (ValueError,TypeError,KeyError,OSError,RuntimeError,ArithmeticError,ImportError) as exc:result=None;return finish("HOLD",str(exc))

def validate_saved(db,pid,work):
    r=work["result"];s=r["selection"]
    inputs,issue,tables,clauses,editions,receipts=snapshot(db,s);rows,segments,grades=evaluate(issue,tables)
    if inputs!=work["inputs"] or rows!=r["row_register"] or segments!=r["segments"] or grades!=r["ungraded_binder_totals"] or tables!=r["source_tables"] or clauses!=r["project_clause_receipts"] or editions!=r["project_edition_receipts"] or issue["project_source_inventory"]!=r["project_source_inventory"]:raise ValueError("Current roadway source or deterministic quantity review changed.")
    from src.application.services.fact_source_review import fact_source_review
    fs=tender._source_facts(db,issue)
    if [x.fact_id for x in fs]!=r["source_fact_ids"] or not tender._validate_facts(db,fs) or [_table_fact(db,t).fact_id for t in receipts]!=r["table_fact_ids"] or any(fact_source_review(db,f)["status"]!="REVIEW_ONLY" for f in r["table_fact_ids"]):raise ValueError("Current separate source/fact review changed.")
    # Recheck all recorded deterministic calculator calls against exact
    # current inputs, no extra calls or altered arithmetic receipts accepted.
    expected=[]
    def record(op,args):
        from src.application.tools.calculator_tool import calculate
        z=calculate(op,args);expected.append((op,z["normalized_inputs"],z["computed_result"]));return z["computed_result"]
    evaluate(issue,tables,record)
    actual=[]
    for v in work["tool_results"]:
        x=v["tool_response"]["result"];actual.append((x["operation"],x["normalized_inputs"],x["computed_result"]))
    if actual!=expected:raise ValueError("Current audited calculator receipts differ.")
