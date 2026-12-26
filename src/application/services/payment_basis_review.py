"""Bounded U04 measurement/payment basis review, reconstructed from EV364.
Native positioned proposal cells and exact selected project/standard clauses;
never convert proposed tender quantities into payable accepted-work quantities.
"""
import re
from decimal import Decimal
from src.application.services.engineering_boq_workflow import _source,_identity
from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
from src.application.services.source_quantity_observations import _lines,_clean_glyph
from src.application.services.requirement_limit_review import source_snapshot
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.procedure_catalog import status
from src.infra.services.document_reader_process import execute_document_review
from src.engine.extractors.pdfium_vector_evidence import canonical
RULE="NATIVE_PROPOSAL_MEASUREMENT_PAYMENT_REVIEW_V1"
COMMAND=re.compile(r'^Review payment basis for item (\d{1,6}) in "([^"\r\n]+\.pdf)" page (\d{1,4}) against (?:project specification )?"([^"\r\n]+\.pdf)" page (\d{1,4})\.?$',re.I)
NCDOT2012="f18383385acd2a6f5897e7309a7f394133023fb3d237924bf83a91d155d60cd8"
METHODS={
 "665":{"page":311,"item":"MILLED RUMBLE STRIPS (ASPHALT CONCRETE)","unit":"LF",
        "reference_markers":["665-4 MEASUREMENT AND PAYMENT","per linear foot for the actual number of linear feet of shoulder","the surface of each shoulder, where rumble strips have been constructed"],
        "project_clause":r"Milled Rumble Strips will be measured and paid for as the actual number of linear feet, measured longitudinally along the surface of each centerline or shoulder, where rumble strips have been acceptably constructed\.",
        "method_steps":["Inspect issued line alignment and surface extents for each centerline or shoulder.","Measure actual longitudinal surface length of acceptably constructed segments.","Sum only eligible nonoverlapping lengths; verify approved measurement records and reconcile against tender quantity."],
        "missing":["Current issued alignment and qualifying segment lengths","Accepted construction records for each measured segment","Engineer confirmation of project-specific centerline/shoulder scope versus standard shoulder scope"],
        "scope_difference":"Project wording includes centerline or shoulder and acceptable construction; standard wording is shoulder. Do not assume identical scope or precedence."},
 "858":{"page":370,"item":"ADJUSTMENT OF MANHOLES","unit":"EA",
        "reference_markers":["858-4 MEASUREMENT AND PAYMENT","Adjustment of Manholes will be measured and paid in units of each for manholes satisfactorily adjusted","multiple adjustments will be counted as one adjustment","by subtracting the elevation at the highest point of the original structure from the elevation at the highest point of the adjusted structure and then subtracting 2 ft from the results"],
        "project_clause":r"Basis of payment will be under Adjustment of Manholes, per each\.",
        "method_steps":["Identify each actually adjusted manhole and its acceptance record.","Count satisfactorily adjusted unique manholes; repeated adjustments due to milling count once.","Check original and adjusted highest-point elevations; where rise exceeds 2 ft, determine separate excess-length measurement under Article 840-4."],
        "missing":["Unique completed manhole identifiers and satisfactory acceptance records","Milling repeat-adjustment records","Original and adjusted highest-point elevations and Article 840-4 applicability"],
        "scope_difference":"Project per-each wording agrees with count unit, but does not itself resolve repeated adjustments or separate excess-height payment."}
}
TOPIC=re.compile(r"^\s*(?:review|explain|show|check)\s+(?:the\s+)?payment basis (?:for|of)\s+(.+?)[?.!]?\s*$",re.I)
TOPIC_METHODS={"milled rumble strips":"665","milled rumble strips (asphalt concrete)":"665","adjustment of manholes":"858","manhole adjustment":"858"}
def intent(q):return isinstance(q,str) and bool(TOPIC.fullmatch(q) or COMMAND.fullmatch(q.strip()))
def norm(x):return " ".join(str(x).split())
def _box(chars):
    b=[c["bbox_user_points"] for c in chars if (c.get("text") or "").strip()]
    if not b or not all(_clean_glyph(c) for c in chars):raise ValueError("Unqualified positioned source characters.")
    return [min(x[0] for x in b),min(x[1] for x in b),max(x[2] for x in b),max(x[3] for x in b)]
def _current_page(db,pid,name,page):
    row,archive=_source(db,pid,name,"pdf",allow_partial_pdf_review=True)
    receipt=read_page(db,row["file_version_id"],page)
    if receipt.get("status")!="NATIVE_TEXT_CAPTURED" or receipt["manifest"].get("unresolved_native_characters"):raise ValueError("Exact native positioned page unavailable.")
    fresh,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_source_manifests","page":page})
    stable=lambda m:{k:v for k,v in m.items() if k not in ("run_id","first_ordinal")}
    if stable(receipt["manifest"])!=stable(fresh["text_manifest"]):raise ValueError("Native glyphs differ from protected original recapture.")
    return row,receipt
def positioned_row(receipt,item):
    if receipt.get("status")!="NATIVE_TEXT_CAPTURED" or receipt["manifest"].get("unresolved_native_characters") or receipt["manifest"].get("rotation")!=0:
        raise ValueError("Unsupported or incomplete positioned proposal page.")
    text=norm("".join(c.get("text") or "" for c in receipt["characters"]))
    if "ITEMIZED PROPOSAL FOR CONTRACT NO." not in text:raise ValueError("Unrecognized native proposal header.")
    headers={}
    for h in ("Item Number","Sec","Description","Quantity","Unit Cost","Amount"):
        loc=locate_native_quote(receipt,h)
        if loc.get("status")!="EXACT_NATIVE_QUOTE" or len(loc["regions_user_points"])!=1:raise ValueError("Missing unique positioned heading: "+h)
        headers[h]=loc["regions_user_points"][0]
    starts=[headers[h][0] for h in headers]
    if starts!=sorted(starts) or max(x[1] for x in headers.values())-min(x[1] for x in headers.values())>5:raise ValueError("Ambiguous proposal column geometry.")
    chars=receipt["characters"];ident=[]
    for q in re.finditer(r"(?<!\w)\d{1,6}(?!\w)",text):
        if int(q[0])==int(item):
            loc=locate_native_quote(receipt,q[0])
            if loc.get("status")=="EXACT_NATIVE_QUOTE" and len(loc["regions_user_points"])==1:
                b=loc["regions_user_points"][0]
                if b[2]<starts[0] and b[3]<headers["Item Number"][1]:ident.append((q[0],b))
    if len(ident)!=1:raise ValueError("Unique native item number not established.")
    label,b=ident[0];y=(b[1]+b[3])/2;dividers=[]
    for line in _lines(chars):
        t="".join(c.get("text") or "" for c in line).strip()
        if re.fullmatch(r"-{40,}",t):
            bb=_box(line)
            if bb[0]<starts[0] and bb[2]>starts[-1]:dividers.append(bb)
    upper=[x[1] for x in dividers if x[1]>y];lower=[x[3] for x in dividers if x[3]<y]
    if not upper or not lower:raise ValueError("Item not bounded by visible source row separators.")
    top,bottom=min(upper),max(lower)
    if not 5<top-bottom<=100:raise ValueError("Unqualified proposal row height.")
    bounds=[x-4 for x in starts];columns=[[] for _ in range(7)]
    for c in chars:
        if not (c.get("text") or "").strip():continue
        bb=c.get("bbox_user_points")
        if not bb or not bottom<((bb[1]+bb[3])/2)<top:continue
        if not _clean_glyph(c) or bb[1]<bottom or bb[3]>top:raise ValueError("Ambiguous row glyph.")
        col=sum(bb[0]>=x for x in bounds)
        if col<6 and bb[2]>bounds[col]+0.5:raise ValueError("Glyph crosses proposal column boundary.")
        columns[col].append(c)
    def cell(group):
        if not group:return {"text":"","char_ranges":[],"bbox":None}
        lines=[]
        for c in sorted(group,key=lambda v:(-((v["bbox_user_points"][1]+v["bbox_user_points"][3])/2),v["bbox_user_points"][0])):
            cy=(c["bbox_user_points"][1]+c["bbox_user_points"][3])/2
            if not lines or abs(cy-lines[-1][0])>3:lines.append((cy,[]))
            lines[-1][1].append(c)
        values=[]
        for _,line in lines:
            ordered=sorted(line,key=lambda c:c["bbox_user_points"][0]);pieces=[];prev=None;last_idx=None
            for c in ordered:
                if last_idx is not None and c["char_index"]!=last_idx+1:
                    between=chars[last_idx+1:c["char_index"]] if c["char_index"]>last_idx else []
                    if (between and all(not (x.get("text") or "").strip() for x in between)) or (prev is not None and c["bbox_user_points"][0]-prev>1.6):pieces.append(" ")
                pieces.append(c["text"]);prev=c["bbox_user_points"][2];last_idx=c["char_index"]
            values.append(norm("".join(pieces)))
        idx=sorted(c["char_index"] for c in group);ranges=[]
        for i in idx:
            if ranges and ranges[-1][1]==i:ranges[-1][1]=i+1
            else:ranges.append([i,i+1])
        return {"text":" ".join(values),"lines":values,"char_ranges":ranges,"bbox":_box(group)}
    names=("line","item_code","section","description","quantity_and_unit","unit_price","amount")
    cells=dict(zip(names,map(cell,columns)))
    if cells["line"]["text"]!=label or not re.fullmatch(r"\d{10}-[A-Z]",cells["item_code"]["text"]) or not re.fullmatch(r"\d{3}",cells["section"]["text"]):raise ValueError("Native proposal item identity or section ambiguous.")
    q=cells["quantity_and_unit"].get("lines",[])
    if len(q)!=2 or not re.fullmatch(r"\d+(?:,\d{3})*(?:\.\d+)?",q[0]) or q[1] not in ("LF","EA","SY","TON"):raise ValueError("Native proposal quantity and unit not independently positioned.")
    qty=Decimal(q[0].replace(",",""))
    if not 0<=qty<=Decimal("1000000000"):raise ValueError("Proposal quantity outside review scope.")
    return {"item":label,"code":cells["item_code"]["text"],"section":cells["section"]["text"],"description":cells["description"]["text"],"quantity":str(qty),"unit":q[1],"cells":cells,"row_bounds_user_points":[bottom,top],"native_manifest_sha256":receipt["manifest"]["chunk_set_sha256"]}
def discover_selection(db,pid,query):
    """Bounded ordinary request: exact known item wording and current native
    source row/requirement only. Ambiguity/missing coverage requires selection."""
    topic_match=TOPIC.fullmatch(query)
    topic=norm(topic_match[1]).casefold() if topic_match else ""
    code=TOPIC_METHODS.get(topic)
    if not code:raise ValueError("Choose a supported exact item: milled rumble strips or adjustment of manholes, or select the exact proposal item and specification pages.")
    rule=METHODS[code];needle=rule["item"].split(" (")[0].lower()
    rows=db.execute("""SELECT fv.source_path,p.page_no,p.text_content FROM pdf_pages p JOIN file_versions fv ON fv.file_version_id=p.file_version_id JOIN file_registry fr ON fr.file_id=fv.file_id JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256 WHERE fr.project_id=? AND lower(fv.file_ext)='.pdf' AND instr(lower(p.text_content),?)>0 ORDER BY fv.source_path,p.page_no LIMIT 31""",(pid,needle)).fetchall()
    if len(rows)>30:raise ValueError("Too many current candidate pages; select exact proposal item and specification.")
    proposals=[];clauses=[]
    for name,page,text in rows:
        text=norm(text)
        if "ITEMIZED PROPOSAL FOR CONTRACT NO." in text:
            _,receipt=_current_page(db,pid,name,page)
            ids=list(dict.fromkeys(re.findall(r"(?<!\w)\d{4}(?!\w)",text)))
            if len(ids)>100:raise ValueError("Proposal item candidate budget exceeded; select exact item.")
            for item in ids:
                try:b=positioned_row(receipt,item)
                except ValueError:continue
                if b["section"]==code and norm(b["description"]).upper()==rule["item"]:proposals.append((b["item"],name,page))
        for m in re.finditer(rule["project_clause"],text):
            # exact original recapture before retaining candidate
            _,receipt=_current_page(db,pid,name,page)
            source_snapshot(db,pid,{"file":name,"kind":"page","index":page,"project_quote":m[0]})
            clauses.append((name,page))
    if len(proposals)!=1 or len(clauses)!=1:
        raise ValueError(f"Ordinary request found {len(proposals)} unambiguous positioned proposal rows and {len(clauses)} exact project clauses; select exact item and pages before review.")
    return (*proposals[0],*clauses[0])
def snapshot(db,global_db,pid,query):
    m=COMMAND.fullmatch(query.strip())
    if m:item,name,page,spec,sp=m.groups();page=int(page);sp=int(sp)
    else:item,name,page,spec,sp=discover_selection(db,pid,query)
    row,receipt=_current_page(db,pid,name,page);boq=positioned_row(receipt,item);rule=METHODS.get(boq["section"])
    if not rule or norm(boq["description"]).upper()!=rule["item"]:raise ValueError("No implemented measurement method for this exact item and section.")
    binding=status(db,global_db,pid,"U04",include_policies=False)
    ref=(binding.get("binding") or {}).get("source") or {}
    if binding["state"]!="BOUND_REVIEW_ONLY" or ref.get("source_sha256")!=NCDOT2012 or ref.get("edition")!="2012" or not ref.get("locator","").startswith(f"PDF page {rule['page']}, native chars 1-"):
        raise ValueError("Select the exact implemented published measurement/payment article for the current context.")
    reftext=norm(re.sub(r"(?m)^\d+\s+","",ref["excerpt"]))
    if not all(s in reftext for s in rule["reference_markers"]):raise ValueError("Selected method source does not contain all implemented clauses.")
    _,specreceipt=_current_page(db,pid,spec,sp);st=norm("".join(c.get("text") or "" for c in specreceipt["characters"]))
    matches=list(re.finditer(rule["project_clause"],st))
    if len(matches)!=1:raise ValueError("Exact supported project payment wording missing or ambiguous; inspect specification.")
    project=source_snapshot(db,pid,{"file":spec,"kind":"page","index":sp,"project_quote":matches[0][0]})
    evidence={**_identity(row,"native proposal row",f"PDF page {page}, positioned item {boq['item']}",f"{boq['item']} | {boq['code']} | {boq['section']} | {boq['description']} | {boq['quantity']} {boq['unit']}"),"page_no":page,"positioned_row":boq,"classification":"NATIVE_POSITIONED_CELLS_REVIEW_ONLY"}
    inventory=[[r[0],r[1],r[2]] for r in db.execute("""SELECT fv.file_version_id,fv.sha256,er.status FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256 JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id) WHERE fr.project_id=? ORDER BY fv.source_path""",(pid,))]
    return [evidence,project],ref,rule,boq,inventory
def evaluate(rule,boq,inventory,call=None):
    qty=Decimal(boq["quantity"]);unit=boq["unit"];expected=rule["unit"]
    if unit!=expected:raise ValueError("Proposal unit differs from implemented method; no conversion or payment quantity authorized.")
    if not qty.is_finite() or not 0<=qty<=Decimal("1000000000"):raise ValueError("Invalid quantity.")
    if unit=="EA" and qty!=qty.to_integral_value():raise ValueError("Noninteger authored count; hold.")
    value=qty*Decimal("0.3048") if unit=="LF" else qty;normalized="m" if unit=="LF" else "EA"
    if unit=="LF" and call:
        got=Decimal(call("unit_conversion.local",{"value":str(qty),"from_unit":"ft","to_unit":"m","dimension":"length"},"converted_value"))
        if got!=value:raise ValueError("Independent unit conversion disagrees.")
    return {"comparison_scope":RULE,"summary":f"Item {boq['item']}: issued proposal {qty} {unit}; payment-unit basis matches selected written method. Actual payable quantity is HELD.","row_register":[{"item":boq["item"],"code":boq["code"],"section":boq["section"],"description":boq["description"],"authored_tender_quantity":str(qty),"authored_unit":unit,"review_normalized_quantity":format(value.normalize(),"f"),"review_unit":normalized,"method_unit":expected,"actual_payable_quantity":None,"payment_status":"HOLD_MISSING_ACTUAL_EVIDENCE"}],"method_steps":rule["method_steps"],"scope_difference":rule["scope_difference"],"project_source_inventory":inventory,"holds":[*rule["missing"],"Full document hierarchy, amendments, actual measurements and payment authority not established."],"can_govern_truth":False,"approval_allowed":False}
def run(db,global_db,pid,query):
    ctx=get_engineering_context(db,pid);inputs=[];refs=[];calls=[];result=None
    task=EngineeringRequest(db,pid,query,journey="U04",intent=RULE,global_db=global_db,deliverable="Source-bound proposal measurement and payment review",allowed_tools=("unit_conversion.local",),max_calls=1)
    def finish(state,reason):
        work={"run_id":task.run_id,"project_id":pid,"engineering_context":ctx,"state":state,"reason":reason,"inputs":inputs,"references":refs,"tool_results":calls,"result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,work,classification="SOURCE_EVIDENCE_REVIEW" if state=="PROPOSED" else "UNRESOLVED",holds=result["holds"] if state=="PROPOSED" else [reason])
        reply={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":work,"citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"]} for i in inputs]}
        if state=="PROPOSED":
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:reply["artifact_receipt"]=export_engineering_dossier(db,global_db,pid,task.run_id,project_output="Working")
            except (ValueError,OSError,TypeError,KeyError) as exc:reply["answer"]+=" Draft export held: "+str(exc)
        return reply
    try:
        if not validate_current_context(ctx):raise ValueError("Configure current engineering context.")
        if ctx["stage"] not in ("TENDER","CONSTRUCTION"):raise ValueError("Payment-basis review scoped to tender or construction.")
        task.advance("CONTEXT_RESOLVED",context=ctx)
        inputs,ref,rule,boq,inventory=snapshot(db,global_db,pid,query);refs=[ref];policy=status(db,global_db,pid,"U04")
        task.advance("METHOD_SELECTED",method={"skill_id":RULE,"section":boq["section"],"steps":rule["method_steps"],"source":"Exact selected published article and original project payment clause"})
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority=policy["state"],authority_holds=policy["holds"])
        task.advance("EXECUTING")
        def call(tool,args,key):
            r=task.execute(tool,args);calls.append(r);return r["tool_response"]["result"][key]
        result=evaluate(rule,boq,inventory,call)
        if canonical(snapshot(db,global_db,pid,query))!=canonical([inputs,ref,rule,boq,inventory]) or get_engineering_context(db,pid)!=ctx:raise ValueError("Source or method changed.")
        task.advance("CHECKED",checks=[{"check":"Positioned original cells, exact project clause, selected published article and unit","status":"PASS"},{"check":"Actual payment prerequisites","status":"HOLD","missing":result["holds"]}])
        return finish("PROPOSED",result["summary"]+" "+result["scope_difference"])
    except (ValueError,OSError,TypeError,KeyError,ArithmeticError,RuntimeError) as exc:return finish("HOLD",str(exc))
def validate_saved(db,global_db,pid,query,work):
    inputs,ref,rule,boq,inventory=snapshot(db,global_db,pid,query);expected=evaluate(rule,boq,inventory)
    if canonical([inputs,[ref],expected])!=canonical([work["inputs"],work["references"],work["result"]]):raise ValueError("Payment basis sources or result changed.")
    calls=work["tool_results"]
    if boq["unit"]=="LF":
        if len(calls)!=1 or Decimal(calls[0]["tool_response"]["result"]["converted_value"])!=Decimal(expected["row_register"][0]["review_normalized_quantity"]):raise ValueError("Saved conversion receipt differs.")
    elif calls:raise ValueError("Unexpected count conversion receipt.")
