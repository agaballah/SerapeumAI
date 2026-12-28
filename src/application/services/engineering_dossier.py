"""Export an immutable, review-only dossier from a saved engineering work record."""
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import tempfile

from src.application.services.engineering_review_state import validate_current_work as _current, can_draft_clarification

def _dump(v):
    return json.dumps(v,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+"\n"

def _clarification_text(work):
    lines=["DRAFT TECHNICAL CLARIFICATION / RFI — NOT ISSUED",
           "Prepared from current native project evidence. Engineer review required; no value selected, no contractual or construction approval.",
           "Saved review: "+work["run_id"], "",
           "Subject: possible discrepancy in project requirement", "",
           "Observed source statements:"]
    for assertion in work["project_source_review"]["assertions"]:
        matches=assertion.get("matches",[])
        if not any(m["relation"]=="POSSIBLE_DIFFERING_VALUE" for m in matches):
            continue
        lines.append("Selected wording: "+assertion["assertion"])
        for m in matches:
            name=Path(m["source_path"].replace("\\","/")).name
            lines.extend([f"- {name} | {m['location_label']} | {m['relation']}",
                          "  Exact statement: "+m["literal"],
                          f"  Version SHA-256: {m['sha256']} | Record: {m['record_id']} | Characters: {m['char_start']}–{m['char_end']}"])
    lines.extend(["", "Clarification requested:",
                  "Please confirm whether the cited statements apply to the same element and scope, identify the applicable requirement and governing revision, and provide corrected/coordinated documents if required.",
                  "Until clarification is received, the discrepancy remains unresolved. No instruction to proceed or change the work is implied.", "",
                  "Engineer to complete before issuing: project reference, addressee, RFI number, date and any verified impact."])
    return "\n".join(lines)+"\n"



def _email_text(work,clarification=False):
    """Local unaddressed draft; no invented recipient, instruction or approval."""
    if clarification:
        body=_clarification_text(work)
        return ("DRAFT EMAIL — NOT SENT\nTo: [engineer to complete]\n"
                "Subject: Request for technical clarification\n\nDear [recipient],\n\n"
                +body+"\nRegards,\n[Engineer]\n")
    result=work.get("result") or {}
    summary=str(result.get("summary") or work.get("reason") or "Current local engineering review.")
    journey=work.get("request_envelope",{}).get("journey")
    subject="Preliminary project scope for review" if journey=="SCOPE" else "Engineering review for confirmation"
    lines=["DRAFT EMAIL — NOT SENT","To: [engineer to complete]",
           "Subject: "+subject,"","Dear [recipient],","",
           "Please review the following recorded preliminary engineering result:",summary]
    if result.get("computed_result") is not None:
        lines.append("Recorded calculation: "+str(result["computed_result"])+" | "+str(result.get("result_unit","see method")))
    statements=result.get("statements") or []
    if statements:
        lines.append("Selected source wording (not governing scope):")
        for statement in statements[:3]:
            literal=str(statement["statement"])
            lines.append("- "+literal[:500]+(" [excerpt shortened; see review]" if len(literal)>500 else "")+
                         " | "+str(statement["source"])+" | "+str(statement["location"]))
    lines.extend(["","Source references:"])
    all_sources=work.get("inputs",[])
    for source in all_sources[:10]:
        name=Path(str(source.get("source_path","")).replace("\\","/")).name
        lines.append(f"- {name} | {source.get('location','see evidence register')} | Version {source.get('source_sha256','not recorded')}")
    if len(all_sources)>10:
        lines.append(f"See the accompanying exact source register for {len(all_sources)-10} additional source entries.")
    for reference in work.get("references",[])[:5]:
        lines.append(f"- Reference {reference.get('standard_title',reference.get('code','selected reference'))} | edition {reference.get('edition','not recorded')} | {reference.get('path',reference.get('locator','see review'))}")
    lines.extend(["","Please confirm applicability and identify any corrections or additional evidence required.",
                  "This draft is for review only; no instruction to proceed, construction approval, or contractual certification is implied.",
                  "","Regards,","[Engineer]"])
    return "\n".join(lines)+"\n"


def _literal(v):
    x=v if isinstance(v,str) else json.dumps(v,ensure_ascii=False,sort_keys=True,allow_nan=False)
    # CSV can be opened as a spreadsheet; never emit an active formula.
    if x.lstrip().startswith(("=","+","-","@","\t","\r")) or x.startswith(("\t","\r","\n")):return "'"+x
    return x

def _rows(packet):
    rows=[["Section","Field","Value"],["Authority","Status",packet["status"]],["Authority","Can certify","false"]]
    for section in ("context","method","result","review"):
        v=packet[section]
        for k,val in (v.items() if isinstance(v,dict) else [("value",v)]):
            if section=="result" and k=="source_tables" and packet["result"].get("comparison_scope")=="XER_AUTHORED_SOURCE_INVENTORY_V1":
                for table,records in val.items():
                    rows.append([section,table+".fields",_literal(records["fields"])])
                    for record in records["rows"]:
                        label=f"{table} line {record['line']}";data=_literal(record)
                        if len(data)<=12000:rows.append([section,label,data])
                        else:
                            parts=[data[i:i+12000] for i in range(0,len(data),12000)]
                            for i,part in enumerate(parts):rows.append([section,label+f" chunk {i}",_literal({"part":i,"total":len(parts),"json_fragment":part})])
            elif section=="result" and k=="source_categories" and packet["result"].get("comparison_scope") in ("IFC_DISTRIBUTION_AUTHORED_REGISTER_V1","IFC_MATERIAL_ASSIGNMENT_SOURCE_REGISTER_V1"):
                for category,records in val.items():
                    for i,record in enumerate(records,1):rows.append([section,f"{category}[{i}]",_literal(record)])
            elif section=="result" and k in ("native_task_register","native_dependency_register","native_calendar_register","printed_rows","row_register","material_definitions","rows","statements","coverage","source_holds","view_source_notes","chain_checks","held_chains") and isinstance(val,list):
                # Complete row-oriented CSV rather than one oversized JSON cell.
                for i,record in enumerate(val,1):rows.append([section,f"{k}[{i}]",_literal(record)])
            elif section=="result" and k=="native_revision_source_register":
                for field,value in val.items():
                    if isinstance(value,list):
                        for i,record in enumerate(value,1):rows.append([section,f"{k}.{field}[{i}]",_literal(record)])
                    else:rows.append([section,f"{k}.{field}",_literal(value)])
            elif section=="result" and k=="programme_controls" and isinstance(val,dict):
                for field,value in val.items():
                    if isinstance(value,list):
                        for i,record in enumerate(value,1):rows.append([section,f"{k}.{field}[{i}]",_literal(record)])
                    else:rows.append([section,f"{k}.{field}",_literal(value)])
            elif section=="result" and k=="calendar_date_review" and isinstance(val,dict):
                for field,value in val.items():
                    if field=="date_checks":
                        for i,record in enumerate(value,1):rows.append([section,f"{k}.{field}[{i}]",_literal(record)])
                    else:rows.append([section,f"{k}.{field}",_literal(value)])
            elif section=="result" and k in ("held_rows","empty_rows") and isinstance(val,dict):
                for side,records in val.items():
                    for i,record in enumerate(records,1):rows.append([section,f"{k}.{side}[{i}]",_literal(record)])
            else:rows.append([section,k,_literal(val)])
    for section in ("revision_of","continuation_of","procedure_bindings","method_execution_basis","geometry_basis","output_classification"):
        if packet.get(section):
            for k,val in packet[section].items():rows.append([section,k,_literal(val)])
    if packet.get("door_workgroup_scenario"):
        for k,v in packet["door_workgroup_scenario"].items():rows.append(["door_workgroup_scenario",k,_literal(v)])
    if packet.get("site_scenario"):
        for k,v in packet["site_scenario"].items():rows.append(["site_scenario",k,_literal(v)])
    if packet.get("programme_scenario"):
        for k,v in packet["programme_scenario"].items():rows.append(["programme_scenario",k,_literal(v)])
    if packet.get("inspector_selection"):
        for k,v in packet["inspector_selection"].items():rows.append(["inspector_selection",k,_literal(v)])
    if packet.get("engineer_selected_sources"):
        for k,v in packet["engineer_selected_sources"].items():rows.append(["engineer_selected_sources",k,_literal(v)])
    if packet.get("tender_schedule_scenario"):
        for k,v in packet["tender_schedule_scenario"].items():rows.append(["tender_schedule_scenario",k,_literal(v)])
    if packet.get("bid_chain_scenario"):
        for k,v in packet["bid_chain_scenario"].items():rows.append(["bid_chain_scenario",k,_literal(v)])
    if packet.get("payment_scenario"):
        for k,v in packet["payment_scenario"].items():rows.append(["payment_scenario",k,_literal(v)])
    if packet.get("drawing_scenario"):
        sc=packet["drawing_scenario"]
        rows.append(["drawing_scenario","Approved procedure",_literal(sc["approved_scenario"])])
        for k,v in sc["sheet_register"].items():
            if k=="candidate_labels":
                for i,c in enumerate(v,1):rows.append(["drawing_sheet",f"candidate {i}",_literal(c)])
            else:rows.append(["drawing_sheet",k,_literal(v)])
    for section in ("sources","references","checks","holds"):
        for idx,value in enumerate(packet[section],1):rows.append([section,str(idx),_literal(value)])
    if packet.get("workbook_evidence"):
        for key,cell in packet["workbook_evidence"]["cells"].items():rows.append(["workbook_evidence",key,_literal(cell)])
    if packet.get("project_source_review"):
        for i,assertion in enumerate(packet["project_source_review"]["assertions"],1):
            rows.append(["project_source_review",f"assertion {i}",_literal(assertion["assertion"])])
            for j,m in enumerate(assertion["matches"],1):
                rows.append(["project_source_review",f"{i}.{j}",_literal(m)])
        rows.append(["project_source_review","status",_literal(packet["project_source_review"]["status"])])
        rows.append(["project_source_review","reason",_literal(packet["project_source_review"]["reason"])])
    if packet.get("clarification"):
        rows.append(["clarification","draft",_literal(packet["clarification"])])
    if packet.get("email_draft"):
        rows.append(["email_draft","draft",_literal(packet["email_draft"])])
    if packet.get("site_draft"):
        rows.append(["site_draft","draft",_literal(packet["site_draft"])])
    return rows

def render_saved_pdf_review(packet):
    """Existing report generator, qualified roadway draft format only."""
    from src.application.services.artifact_service import ArtifactService
    r=packet["result"]
    if packet["status"]!="PROPOSED_REVIEW_ONLY" or not r or r.get("comparison_scope")!="ROADWAY_TENDER_BOQ_STATION_RECONCILIATION_V1" or r.get("approval_allowed") is not False:
        raise ValueError("This PDF output currently supports the complete source-linked roadway BOQ draft only.")
    sources={}
    def cite(v):
        key=(Path(v["source_path"].replace("\\","/")).name,v["source_sha256"])
        if key not in sources:sources[key]="S"+str(len(sources)+1)
        return f'{sources[key]} / {v["location"]}'
    data=[]
    for x in r["row_register"]:
        c=x["column_comparison"];d=x["design_takeoff"]
        source=cite(x["issuer_source"])+"; "+cite(x["revised_drawing_source"])
        if c:
            t=r["source_tables"][c["lane"]]
            source+="; "+cite({"source_path":t["source"]["source_path"],"source_sha256":t["source"]["source_sha256"],"location":"PDF page "+str(t["selection"]["page"])+", C.02 "+t["heading"]+" column "+str(c["column"]+1)})
        data.append(f'ITEM {x["item"]} | {x["description"]} | ISSUED {x["issuer_quantity"]} {x["issuer_unit"]} | REVISED DRAWING {x["revised_drawing_quantity"]} {x["revised_drawing_unit"]}\n'
                    f'Disposition: {x["status"]}. Written source sum: {c["explicit_cell_sum"] if c else "HELD"}. Written design area SY: {d["display_area_sy"] if d else "HELD"}. Actual payable quantity: HELD.\nSource: {source}')
    seg=[]
    l=r["source_tables"]["resurfacing"]
    loc={"source_path":l["source"]["source_path"],"source_sha256":l["source"]["source_sha256"],"location":"PDF page "+str(l["selection"]["page"])+", C.02 resurfacing"}
    for x in r["segments"]:
        seg.append(f'STATION {x["station"]} | length {x["length_ft"]} ft | width {x["width_ft"]} ft | written plan area {x["display_area_sy"]} SY | {cite(loc)} row {x["row"]}')
    clauses=[f'{cite(x)}\n{x["quote"]}' for x in r["project_clause_receipts"]+r["project_edition_receipts"]]
    # Register every original, even if no direct current quantity row.
    for x in packet["sources"]:cite(x)
    sections=[{"heading":"Current issued BOQ - all item dispositions","rows":data},
              {"heading":"Written station plan-area takeoff (not installed quantities)","rows":seg},
              {"heading":"Project measurement clauses and declared edition","rows":clauses},
              {"heading":"Unresolved authority and scope holds","rows":[*r["holds"],"Ungraded C.02 binder totals remain separate: "+", ".join(x["printed_ungrouped_grade_total"]+" TON" for x in r["ungraded_binder_totals"].values())]},
              {"heading":"Original source and revision register","rows":[f'{ident} | {name} | SHA256 {sha}' for (name,sha),ident in sources.items()]}]
    summary=r["summary"]+"\nSaved run: "+packet["run_id"]+" | Project context revision: "+str(packet["context"]["revision"])+"\nComplete exact native evidence and calculations in accompanying JSON; not a certified or payable quantity."
    with tempfile.TemporaryDirectory(prefix="serapeum-pdf-") as tmp:
        target=ArtifactService(tmp).generate_pdf_report("review.pdf","Roadway tender BOQ review",{"review_only":True,"recorded_at":packet["context"]["created_at"],"summary":summary,"sections":sections})
        if not target or not Path(target).is_file():raise ValueError("Qualified local PDF runtime unavailable.")
        return Path(target).read_bytes()

def export_engineering_dossier(db,global_db,project_id,run_id,*,project_output=None,clarification=False,email_draft=False,pdf_report=False):
    if not isinstance(run_id,str) or not re.fullmatch(r"[a-f0-9]{32}",run_id) or db.project_id!=project_id:
        raise ValueError("Exact mounted project and saved run required.")
    row=db.execute("SELECT state,query,payload_json FROM engineering_work_runs WHERE project_id=? AND run_id=?",(project_id,run_id)).fetchone()
    if not row or (row[0]!="PROPOSED" and not (clarification and row[0]=="HOLD")):raise ValueError("Only complete proposed work or eligible local clarification can be exported.")
    review=db.execute("SELECT decision,note,created_at FROM engineering_work_reviews WHERE project_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1",(project_id,run_id)).fetchone()
    if review and review[0]!="APPROVE":raise ValueError("Rejected or revision-requested work cannot be exported as current.")
    work=json.loads(row[2]);envelope=work["request_envelope"]
    if clarification and (project_output!="Working" or review or not can_draft_clarification(work)):
        raise ValueError("A clarification may only be saved as an unissued draft to Working.")
    if email_draft and project_output!="Working":
        raise ValueError("An email draft may only be saved to Working.")
    if row[0]!=work["state"]:
        raise ValueError("Saved workflow state does not match its payload.")
    _current(db,global_db,project_id,row[1],work)
    packet={"format":"serapeum-engineering-dossier-v2","run_id":run_id,"project_id":project_id,
        "status":"STAGE_REVIEW_RECORDED_NOT_CERTIFIED" if review else "PROPOSED_REVIEW_ONLY","can_govern_truth":False,
        "journey":envelope["journey"],"context":work["engineering_context"],"method":envelope.get("method"),
        "sources":work["inputs"],"references":work["references"],"checks":envelope.get("checks",[]),
        "holds":envelope.get("holds",[]),"result":work["result"],
        "review":dict(zip(("decision","reason","timestamp"),review)) if review else None}
    if envelope.get("executable_procedure") is not None:packet["executable_procedure"]=envelope["executable_procedure"]
    roles=work.get("reference_roles") or {};governing=roles.get("governing") or {}
    if governing.get("state")=="HOLD_NOT_SELECTED" or governing.get("governing_selection") or (governing.get("source") or {}).get("governing_selection"):
        packet["reference_roles"]=roles
    scenario=envelope.get("task_interpretation") or {}
    if scenario.get("inspector_selection"):
        packet["inspector_selection"]=scenario["inspector_selection"]
    if scenario.get("engineer_selected_sources"):
        packet["engineer_selected_sources"]=scenario["engineer_selected_sources"]
    if scenario.get("basis")=="MODEL_SELECTED_APPROVED_DRAWING_SCENARIO":
        packet["drawing_scenario"]={k:scenario[k] for k in ("scenario_id","approved_scenario","selection","sheet_register","model_selection")}
    if scenario.get("basis")=="MODEL_SELECTED_APPROVED_ESTIMATE_SCENARIO":
        packet["estimate_scenario"]={k:scenario[k] for k in ("scenario_id","approved_scenario","selection","model_selection")}
        packet["estimate_presentation"]={"schema":"recorded-estimate-register/v1","authority":"PROVISIONAL_REVIEW_ONLY","exact_literals":"JSON dossier","editable_numeric_columns":"quantity,rate_per_unit,extension"}
    if scenario.get("basis")=="MODEL_SELECTED_APPROVED_PAYMENT_SCENARIO":
        packet["payment_scenario"]={k:scenario[k] for k in ("scenario_id","approved_scenario","selection","model_selection")}
    if scenario.get("basis")=="MODEL_SELECTED_APPROVED_PARTIAL_TENDER_COMPARISON":
        packet["tender_schedule_scenario"]={k:scenario[k] for k in ("scenario_id","approved_scenario","selection","model_selection")}
    if scenario.get("basis")=="MODEL_SELECTED_APPROVED_TENDER_SCHEDULE_SCENARIO":
        packet["tender_schedule_scenario"]={k:scenario[k] for k in ("scenario_id","approved_scenario","selection","model_selection")}
    if scenario.get("basis")=="MODEL_SELECTED_APPROVED_BID_CHAIN_SCENARIO":
        packet["bid_chain_scenario"]={k:scenario[k] for k in ("scenario_id","approved_scenario","selection","model_selection")}
    if scenario.get("basis")=="MODEL_SELECTED_APPROVED_PROGRAMME_SCENARIO":
        packet["programme_scenario"]={k:scenario[k] for k in ("scenario_id","approved_scenario","selection","model_selection")}
    if scenario.get("basis")=="MODEL_SELECTED_APPROVED_SITE_SCENARIO":
        packet["site_scenario"]={k:scenario[k] for k in ("scenario_id","approved_scenario","selection","model_selection")}
    if scenario.get("basis")=="MODEL_SELECTED_APPROVED_DOOR_WORKGROUP_SCENARIO":
        packet["door_workgroup_scenario"]={k:scenario[k] for k in ("scenario_id","approved_scenario","selection","model_selection")}
    if (work.get("result") or {}).get("programme_controls") is not None:
        packet["programme_controls_presentation"]={"schema":"source-field-presence/v1","states":{"PRESENT_VALUE":"Literal value recorded","PRESENT_EMPTY":"Source field present with empty value","ABSENT":"No value in this projected source slot; may be inapplicable"},"authority":"PRESENTATION_ONLY; original result/source literals unchanged"}
    if work.get("workbook_evidence") is not None:packet["workbook_evidence"]=work["workbook_evidence"]
    if work.get("output_classification") is not None:
        packet["output_classification"]=work["output_classification"]
    if envelope["journey"] in ("U06","U07"):
        packet["site_draft"]=work["result"]["draft_text"]
        packet["site_draft_filename"]="inspection_request" if envelope["journey"]=="U06" else "method_statement"
    if work.get("geometry_basis") is not None:
        packet["geometry_basis"]=work["geometry_basis"]
    if work.get("project_source_review") is not None:
        packet["project_source_review"]=work["project_source_review"]
    if clarification:
        packet["status"]="DRAFT_CLARIFICATION_NOT_ISSUED"
        packet["clarification"]=_clarification_text(work)
    if email_draft:
        packet["status"]="DRAFT_EMAIL_NOT_SENT"
        packet["email_draft"]=_email_text(work,clarification)
    for lineage in ("revision_of","continuation_of","procedure_bindings","method_execution_basis"):
        if envelope.get(lineage):packet[lineage]=envelope[lineage]
    from src.application.services.artifact_service import ReviewOfficeArtifacts
    if pdf_report:
        if project_output!="Working" or clarification or email_draft:raise ValueError("PDF review must be an unissued draft in Working.")
        packet["pdf_report"]={"format":"source-linked-roadway-review/v2","status":"PROPOSED_REVIEW_ONLY"}
    office=ReviewOfficeArtifacts.render(packet)
    if pdf_report:office["review.pdf"]=render_saved_pdf_review(packet)
    raw=_dump(packet);digest=hashlib.sha256(raw.encode("utf-8")).hexdigest()
    rows=_rows(packet);buf=io.StringIO(newline="");csv.writer(buf,lineterminator="\r\n").writerows(rows)
    state_root=Path(db.root_dir).resolve()
    from src.application.services.project_intake import is_link,project_output_folders
    if project_output is not None:
        destination="Deliverables" if review and not email_draft else "Working"
        if project_output != destination:
            raise ValueError("Review status changed. Reopen the saved result before exporting.")
        if state_root.name != ".serapeum":
            raise ValueError("A mounted project output folder is required.")
        root=state_root.parent
        folder=project_output_folders(root)[destination]
    else:
        root=state_root
        folder=root/"engineering_work_products"
        folder.mkdir(exist_ok=True)
    if is_link(folder) or folder.resolve().parent!=root:raise ValueError("Unsafe work-product folder.")
    dest=folder/(run_id+"-"+digest[:16])
    def check(path):
        if not path.is_dir() or is_link(path) or path.resolve().parent!=folder.resolve():
            raise ValueError("Unsafe dossier destination.")
        j=path/"dossier.json";c=path/"dossier.csv"
        if not j.is_file() or not c.is_file() or is_link(j) or is_link(c):
            raise ValueError("Dossier incomplete or unsafe.")
        if j.read_bytes()!=raw.encode("utf-8"):raise ValueError("JSON dossier differs from saved record.")
        with c.open("r",encoding="utf-8-sig",newline="") as f:
            if list(csv.reader(f))!=rows:raise ValueError("CSV dossier differs from saved record.")
        hashes={"dossier.json":digest,"dossier.csv":hashlib.sha256(c.read_bytes()).hexdigest()}
        for name,expected in office.items():
            artifact=path/name
            if not artifact.is_file() or is_link(artifact) or artifact.read_bytes()!=expected:
                raise ValueError("Office review document differs from saved record: "+name)
            hashes[name]=hashlib.sha256(expected).hexdigest()
        if clarification:
            draft=path/"clarification.txt"
            content=packet["clarification"].encode("utf-8")
            if not draft.is_file() or is_link(draft) or draft.read_bytes()!=content:
                raise ValueError("Clarification text differs from saved evidence.")
            hashes["clarification.txt"]=hashlib.sha256(content).hexdigest()
        if email_draft:
            draft=path/"email_draft.txt";content=packet["email_draft"].encode("utf-8")
            if not draft.is_file() or is_link(draft) or draft.read_bytes()!=content:
                raise ValueError("Email draft differs from saved evidence.")
            hashes["email_draft.txt"]=hashlib.sha256(content).hexdigest()
        if packet.get("site_draft"):
            name=packet["site_draft_filename"]+".txt"
            draft=path/name;content=packet["site_draft"].encode("utf-8")
            if not draft.is_file() or is_link(draft) or draft.read_bytes()!=content:
                raise ValueError("Site draft differs from saved evidence.")
            hashes[name]=hashlib.sha256(content).hexdigest()
        return {"relative_path":path.relative_to(root).as_posix(),"status":packet["status"],"sha256":hashes}
    def revalidate(conn):
        _current(db,global_db,project_id,row[1],work)
        newer=conn.execute("SELECT decision,note,created_at FROM engineering_work_reviews WHERE project_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1",(project_id,run_id)).fetchone()
        current=conn.execute("SELECT state,query,payload_json FROM engineering_work_runs WHERE project_id=? AND run_id=?",(project_id,run_id)).fetchone()
        if (tuple(newer) if newer else None)!=(tuple(review) if review else None) or tuple(current or ())!=tuple(row):
            raise ValueError("Review changed during export; retry.")
    if dest.exists() or dest.is_symlink():
        with db.transaction() as conn:
            revalidate(conn)
            return check(dest)
    temp=Path(tempfile.mkdtemp(prefix=".dossier-",dir=folder))
    try:
        (temp/"dossier.json").write_bytes(raw.encode("utf-8"))
        (temp/"dossier.csv").write_bytes(buf.getvalue().encode("utf-8-sig"))
        for name,data in office.items():
            (temp/name).write_bytes(data)
        if clarification:
            (temp/"clarification.txt").write_bytes(packet["clarification"].encode("utf-8"))
        if email_draft:
            (temp/"email_draft.txt").write_bytes(packet["email_draft"].encode("utf-8"))
        if packet.get("site_draft"):
            (temp/(packet["site_draft_filename"]+".txt")).write_bytes(packet["site_draft"].encode("utf-8"))
        check(temp)
        with db.transaction() as conn:
            revalidate(conn)
            if dest.exists() or dest.is_symlink():return check(dest)
            temp.rename(dest)
            return check(dest)
    finally:
        if temp.is_dir():shutil.rmtree(temp)


_EXPORT_COMMAND = re.compile(
    r"\s*(?:export|save|create)\s+(?:the\s+)?(?:last|latest)\s+"
    r"(?:engineering\s+)?review\s+(?:as|to|in)\s+(?:word(?:\s+and\s+excel)?|excel(?:\s+and\s+word)?)"
    r"(?:\s+report)?\s*[.!]?\s*$",re.I)
_PDF_COMMAND=re.compile(r"\s*(?:export|save|create)\s+(?:the\s+)?(?:last|latest)\s+(?:engineering\s+)?review\s+(?:as|to|in)\s+pdf(?:\s+report)?\s*[.!]?\s*$",re.I)
_RFI_COMMAND = re.compile(
    r"\s*(?:draft|create|save)\s+(?:an?\s+)?(?:rfi|technical clarification)\s+"
    r"(?:for|from)\s+(?:the\s+)?(?:last|latest)\s+(?:engineering\s+)?review\s*[.!]?\s*$",re.I)


_EMAIL_COMMAND=re.compile(r"\s*(?:draft|create|save)\s+(?:an?\s+)?(?:email|e-mail)(?:\s+draft)?\s+"
                          r"(?:for|from)\s+(?:the\s+)?(?:last|latest)\s+(?:engineering\s+)?review\s*[.!]?\s*$",re.I)

def saved_review_export_intent(query):
    return bool(_PDF_COMMAND.fullmatch(query) or _EXPORT_COMMAND.fullmatch(query) or _RFI_COMMAND.fullmatch(query) or _EMAIL_COMMAND.fullmatch(query))


def export_latest_review_from_chat(db,global_db,project_id,query):
    """Explicit local export command; latest work, not latest passing work."""
    try:
        if not project_id or db is None or db.project_id!=project_id:
            raise ValueError("Open the original project before exporting a review.")
        pdf=bool(_PDF_COMMAND.fullmatch(query))
        draft=bool(_RFI_COMMAND.fullmatch(query))
        email=bool(_EMAIL_COMMAND.fullmatch(query))
        latest=db.execute("SELECT run_id,state FROM engineering_work_runs WHERE project_id=? ORDER BY rowid DESC LIMIT 1",
                          (project_id,)).fetchone()
        if not latest or latest["state"] not in ("PROPOSED","HOLD"):
            raise ValueError("The latest engineering review is not complete. Finish it before exporting.")
        review=db.execute("SELECT decision FROM engineering_work_reviews WHERE project_id=? AND run_id=? ORDER BY rowid DESC LIMIT 1",
                          (project_id,latest["run_id"])).fetchone()
        if email and latest["state"]=="HOLD":
            draft=True
        output="Deliverables" if review and review[0]=="APPROVE" and not draft and not email else "Working"
        receipt=export_engineering_dossier(db,global_db,project_id,latest["run_id"],
                                          project_output="Working" if pdf else output,clarification=draft,email_draft=email,pdf_report=pdf)
        return {"answer":("Unsent email draft" if email else "Unissued RFI draft" if draft else "Evidence-linked PDF review" if pdf else "Evidence-linked Word and Excel review")+" saved in "+receipt["relative_path"]+
                         ". Engineer review remains required; nothing was sent.",
                "mode":"answered","supporting_only":True,"citations":[],"artifact_receipt":receipt}
    except (ValueError,OSError,KeyError,TypeError) as exc:
        return {"answer":str(exc),"mode":"refused","supporting_only":True,"citations":[]}
