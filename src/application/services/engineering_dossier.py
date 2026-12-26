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
            if section=="result" and k in ("native_task_register","native_dependency_register","native_calendar_register","printed_rows","row_register","rows","statements","coverage","source_holds","view_source_notes","chain_checks","held_chains") and isinstance(val,list):
                # Complete row-oriented CSV rather than one oversized JSON cell.
                for i,record in enumerate(val,1):rows.append([section,f"{k}[{i}]",_literal(record)])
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

def export_engineering_dossier(db,global_db,project_id,run_id,*,project_output=None,clarification=False,email_draft=False):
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
    office=ReviewOfficeArtifacts.render(packet)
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
_RFI_COMMAND = re.compile(
    r"\s*(?:draft|create|save)\s+(?:an?\s+)?(?:rfi|technical clarification)\s+"
    r"(?:for|from)\s+(?:the\s+)?(?:last|latest)\s+(?:engineering\s+)?review\s*[.!]?\s*$",re.I)


_EMAIL_COMMAND=re.compile(r"\s*(?:draft|create|save)\s+(?:an?\s+)?(?:email|e-mail)(?:\s+draft)?\s+"
                          r"(?:for|from)\s+(?:the\s+)?(?:last|latest)\s+(?:engineering\s+)?review\s*[.!]?\s*$",re.I)

def saved_review_export_intent(query):
    return bool(_EXPORT_COMMAND.fullmatch(query) or _RFI_COMMAND.fullmatch(query) or _EMAIL_COMMAND.fullmatch(query))


def export_latest_review_from_chat(db,global_db,project_id,query):
    """Explicit local export command; latest work, not latest passing work."""
    try:
        if not project_id or db is None or db.project_id!=project_id:
            raise ValueError("Open the original project before exporting a review.")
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
                                          project_output=output,clarification=draft,email_draft=email)
        return {"answer":("Unsent email draft" if email else "Unissued RFI draft" if draft else "Evidence-linked Word and Excel review")+" saved in "+receipt["relative_path"]+
                         ". Engineer review remains required; nothing was sent.",
                "mode":"answered","supporting_only":True,"citations":[],"artifact_receipt":receipt}
    except (ValueError,OSError,KeyError,TypeError) as exc:
        return {"answer":str(exc),"mode":"refused","supporting_only":True,"citations":[]}
