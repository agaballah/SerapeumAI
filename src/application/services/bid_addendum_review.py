"""Bounded bid-row addendum review over current archived native PDF pages.

Rows and payment notes are observations, not adopted contractual quantities.
Reuses the existing engineering evidence, calculator and U02 review envelope.
No OCR/VLM guess, silent unit conversion, document merge or price adoption.
"""
from __future__ import annotations
import re, json, hashlib
from decimal import Decimal
from pathlib import Path
from src.application.services.file_inspector_presentation import verified_inspector_archive
from src.application.services.engineering_context import get_engineering_context,validate_current_context
from src.infra.persistence.original_archive import sha256_file
from src.application.services.engineering_request import EngineeringRequest

ROW=re.compile(r"^\s*(\d{1,6})\s+\*?\s*(.+?)\s+([A-Z]{1,6})\s+(\d+(?:,\d{3})*(?:\.\d+)?)\s+(\$[\d,_]+(?:\.\d+)?|\$[ _]+)\s+(\$[\d,_]+(?:\.\d+)?|\$[ _]+)\s*$")
AMEND=re.compile(r"^\s*(\d{1,6})\s+([\dA-Z]+(?:-[\dA-Z]+)+)\s+(.+?)\s+([A-Z]{1,6})\s+(\d+(?:,\d{3})*(?:\.\d+)?)\s*$")
DRAWING_ROW=re.compile(r"\b(\d{1,6})\s+(\d{3,}(?:-[A-Z0-9]+)+)\s+(.+?)\s+([A-Z]{1,6})\s+(\d+(?:,\d{3})*(?:\.\d+)?)(?=\s+\d{1,6}\s+\d{3,}(?:-[A-Z0-9]+)+\s|$)")
ITEM_LIST=re.compile(r"\bitems?\s+(\d+(?:(?:\s*,\s*|\s+and\s+)\d+)*)",re.I)

def addendum_intent(query):
    return bool(re.search(r"\baddendum\b",query,re.I) and re.search(r"\b(?:impact|review|compare|check)\b",query,re.I) and ITEM_LIST.search(query))

def _items(query):
    match=ITEM_LIST.search(query)
    ids=list(dict.fromkeys(str(int(x)) for x in re.findall(r"\d+",match[1] if match else "")))
    if not 1<=len(ids)<=25:raise ValueError("Select 1–25 explicit bid item numbers.")
    return ids

def _norm(s):
    return " ".join(str(s).split())

def _number(s):
    n=Decimal(s.replace(",",""))
    if not n.is_finite():raise ValueError("Invalid native quantity.")
    return format(n.normalize(),"f")

def _evidence(row,page,line,quote,role):
    return {"field":role,"file_version_id":row["file_version_id"],"source_path":row["source_path"],
            "source_sha256":row["sha256"],"archive_relpath":row["archive_relpath"],"location":f"PDF page {page}, native text line {line}",
            "page_no":page,"line_no":line,"quote":quote,"classification":"NATIVE_SOURCE_UNCERTIFIED"}

def _parse(text,role,row,page,ids):
    output=[]
    for line_no,line in enumerate(text.splitlines(),1):
        mt=(AMEND if role=="ADDENDUM_INSTRUCTION" else ROW).fullmatch(line)
        if not mt or str(int(mt[1])) not in ids:continue
        if role=="ADDENDUM_INSTRUCTION":
            item,code,desc,unit,qty=mt.groups();price=amount=None
        else:
            item,desc,unit,qty,price,amount=mt.groups();code=None
        output.append({"item":str(int(item)),"description":desc.strip(),"unit":unit,"quantity":_number(qty),
                       "price_literal":price,"amount_literal":amount,"code":code,"role":role,
                       "source":_evidence(row,page,line_no,line,role)})
    return output

def _drawing_schedule_rows(text,row,page,ids,raw_norm):
    """Use the explicitly headed continuous bid register, never later notes."""
    rows=[];started=False;last=0
    for line_no,line in enumerate(text.splitlines(),1):
        if not started:
            if "ITEM CODE" not in line.upper() or "UNIT QUANTITY" not in line.upper():continue
            started=True
            first=re.search(r"\b\d{1,6}\s+\d{3,}(?:-[A-Z0-9]+)+\s",line)
            if not first:continue
            line=line[first.start():]
        elif not re.match(r"^\s*\d{1,6}\s+\d{3,}(?:-[A-Z0-9]+)+\s",line):
            break
        matches=list(DRAWING_ROW.finditer(line))
        if not matches:break
        for mt in matches:
            item,code,desc,unit,qty=mt.groups()
            if int(item)<=last: return rows
            last=int(item)
            if str(last) in ids and _norm(mt[0]) in raw_norm:
                rows.append({"item":str(last),"code":code,"description":desc.strip(),
                             "unit":unit,"quantity":_number(qty),"source":_evidence(row,page,line_no,mt[0],"Drawing schedule observation")})
    return rows

def snapshot_bid_review(db,project_id,query):
    from src.infra.services.document_reader_process import execute_document_review
    from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
    ids=_items(query)
    all_rows=[dict(r) for r in db.execute("""SELECT fv.*,er.status FROM file_versions fv
        JOIN file_registry fr ON fr.file_id=fv.file_id JOIN documents d ON d.project_id=fr.project_id
        AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
        JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id)
        WHERE fr.project_id=? AND lower(fv.file_ext)='.pdf' ORDER BY fv.source_path""",(project_id,))]
    project_inventory=[[r["file_version_id"],r["sha256"],r["status"]] for r in all_rows]
    # An explicit filename selection must not silently use an unrelated issue.
    names=re.findall(r"[\"']([^\"'\r\n]+\.pdf)[\"']",query,re.I)
    project_rows=list(all_rows)
    if names:
        selected=[]
        for name in names:
            options=[r for r in all_rows if r["source_path"].replace("\\","/").casefold()==name.replace("\\","/").casefold() or Path(r["source_path"].replace("\\","/")).name.casefold()==name.casefold()]
            if len(options)!=1:raise ValueError("Named bid source is missing or ambiguous.")
            if options[0] not in selected:selected.append(options[0])
        all_rows=selected
    from src.application.services.bid_issue_chain import needs_chain,snapshot_chain,related_issue_rows
    related=related_issue_rows(db,all_rows,project_rows) if names else project_rows
    if needs_chain(db,related):
        if {r["file_version_id"] for r in all_rows}!={r["file_version_id"] for r in related}:
            raise ValueError("Complete consecutive issuer chain must be selected; an additional replacement issue is present.")
        return snapshot_chain(db,project_id,ids,all_rows,project_inventory)
    if names and len(all_rows)!=2:raise ValueError("Name exact original proposal and addendum PDF.")
    if not 2<=len(all_rows)<=20:raise ValueError("Select one original proposal and its issued addendum; bounded PDF review.")
    inventory=[[r["file_version_id"],r["sha256"],r["status"]] for r in all_rows]
    found=[];source_roles={};issues=[];payment=[];pages=[];activity={};predecessors={};drawing_rows=[];receipts={}
    for row in all_rows:
        if row["status"] not in ("SUCCESS","PARTIAL"):continue
        archive=verified_inspector_archive(db,row)
        from src.application.services.project_intake import authorized_source
        live=authorized_source(Path(db.root_dir).parent,row["source_path"])
        if not Path(live).is_file() or sha256_file(live)!=row["sha256"]:
            raise ValueError("Current source changed; finish intake before bid review.")
        dbpages=db.execute("SELECT page_no,text_content,metadata_json FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(row["file_version_id"],)).fetchall()
        selected_pages=sorted(pg for pg,text,_ in dbpages if any(x in text.upper() for x in ("PROPOSAL ATTACHMENT","REPLACE BID ITEM","PAID AS","PAID FOR AS","INCIDENTAL TO THIS ITEM","ESTIMATED PROJECT QUANTITIES")))
        if not selected_pages:continue
        native,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_native_text_set","page":selected_pages[0],"backend":"pdfium","pages":selected_pages,"mode":"bid"})
        exact_pages={r["page_no"]:r["text"] for r in native["pages"]}
        for pg,text,raw in dbpages:
            meta=json.loads(raw or "{}")
            # Mixed pages may contain an independently stored native layer
            # and OCR alternatives. Never parse the merged page text as
            # native; verify the original native character stream alone.
            if pg not in exact_pages:continue
            exact=exact_pages[pg]
            receipt=read_page(db,row["file_version_id"],pg)
            if receipt["status"]!="NATIVE_TEXT_CAPTURED":continue
            raw_text="".join(c.get("text") or "" for c in receipt["characters"])
            if receipt["manifest"].get("unresolved_native_characters"):continue
            receipts[(row["file_version_id"],pg)]=receipt
            full_character_match=_norm(raw_text)==_norm(exact)
            raw_norm=_norm(raw_text)
            def exact_quote(quote):return bool(_norm(quote) and _norm(quote) in raw_norm)
            if meta.get("evidence_quality")=="NATIVE" and _norm(exact)!=_norm(text):continue
            text=exact;upper=text.upper();role=None
            if "PROPOSAL ATTACHMENT" in upper and "BID ITEMS" in upper and "DESCRIPTION" in upper and "QUANTITY" in upper and "PRICE" in upper:
                role="REVISED_PROPOSAL" if re.search(r"REVISED PER ADDENDUM",upper) else "ORIGINAL_PROPOSAL"
            elif "REPLACE BID ITEM" in upper and "ITEM CODE" in upper and "UNIT" in upper and "QTY" in upper:
                role="ADDENDUM_INSTRUCTION"
            is_note=("PAID AS" in upper or "PAID FOR AS" in upper or "INCIDENTAL TO THIS ITEM" in upper)
            drawing_schedule="ESTIMATED PROJECT QUANTITIES" in upper and "ITEM NO." in upper and "ITEM CODE" in upper and "UNIT QUANTITY" in upper
            if not role and not is_note and not drawing_schedule:continue
            pages.append({"source_sha256":row["sha256"],"page_no":pg,
                          "native_manifest_sha256":receipt["manifest"]["chunk_set_sha256"],
                          "source_lane":"ARCHIVED_NATIVE_CHARACTERS_ONLY","full_character_sequence_matches":full_character_match,"page_extraction_quality":meta.get("evidence_quality")})
            if role:
                parsed=[x for x in _parse(text,role,row,pg,ids) if exact_quote(x["source"]["quote"])]
                found.extend(parsed)
                if parsed:source_roles.setdefault(role,set()).add(row["file_version_id"])
                for match in re.finditer(r"ACTIVITY\s+ID\s*([\d-]+)",upper):
                    activity.setdefault(role,set()).add(match[1])
                if role=="ADDENDUM_INSTRUCTION":
                    lines=text.splitlines()
                    for i,line in enumerate(lines):
                        if re.search(r"replace with|delete in its entirety|replace bid item",line,re.I) and exact_quote("\n".join(lines[i:i+2])):
                            issues.append(_evidence(row,pg,i+1,"\n".join(lines[i:i+2]),"supersession wording"))
                        mm=re.match(r"\s*Bid Item (\d+)\b",line,re.I)
                        if mm and str(int(mm[1])) in ids and "replaces" in line.casefold() and exact_quote("\n".join(lines[i:i+2])):
                            predecessors.setdefault(str(int(mm[1])),[]).append(_evidence(row,pg,i+1,"\n".join(lines[i:i+2]),"Issuer description of predecessor; compare actual original row"))
            if drawing_schedule:
                drawing_rows.extend(_drawing_schedule_rows(text,row,pg,ids,raw_norm))
            if is_note:payment.append((row,pg,text,raw_norm))
    if any(len(source_roles.get(role,()))!=1 for role in ("ORIGINAL_PROPOSAL","REVISED_PROPOSAL","ADDENDUM_INSTRUCTION")):
        raise ValueError("Need one independently identified original proposal, revised proposal and explicit replacement instruction; current source is incomplete or ambiguous.")
    prior=next(iter(source_roles["ORIGINAL_PROPOSAL"]));current=next(iter(source_roles["REVISED_PROPOSAL"]))
    if current==prior or source_roles["ADDENDUM_INSTRUCTION"]!={current}:
        raise ValueError("Issuer replacement instruction and revised proposal must be traceably within the same current addendum; prior must be distinct.")
    # Preserve original spellings; the same digit sequence may be printed with
    # or without an activity-number separator on a proposal footer.
    canonical_activity=lambda role:{v.replace("-","") for v in activity.get(role,())}
    if len(canonical_activity("ORIGINAL_PROPOSAL"))!=1 or canonical_activity("ORIGINAL_PROPOSAL")!=canonical_activity("REVISED_PROPOSAL") or canonical_activity("ORIGINAL_PROPOSAL")!=canonical_activity("ADDENDUM_INSTRUCTION") or not issues:
        raise ValueError("Same bid activity or explicit replacement source not established.")
    rows=[];inputs=[];holds=[]
    for item in ids:
        groups={role:[x for x in found if x["item"]==item and x["role"]==role] for role in source_roles}
        # Identical repeat of an explicit instruction is supporting evidence,
        # not a second payable row. Preserve every occurrence; duplicate
        # proposal rows or differing instruction values remain ambiguous.
        instructions=groups["ADDENDUM_INSTRUCTION"]
        distinct={tuple(x[k] for k in ("description","unit","quantity","code")) for x in instructions}
        if len(groups["ORIGINAL_PROPOSAL"])!=1 or len(groups["REVISED_PROPOSAL"])!=1 or len(distinct)!=1:
            holds.append(f"Item {item}: missing or ambiguous selected source row.");continue
        old=groups["ORIGINAL_PROPOSAL"][0];new=groups["REVISED_PROPOSAL"][0]
        asserted={**instructions[0],"source_occurrences":[x["source"] for x in instructions]}
        inputs.extend([old["source"],new["source"],*asserted["source_occurrences"]])
        conflict=new["unit"]!=asserted["unit"] or new["quantity"]!=asserted["quantity"]
        if conflict:holds.append(f"Item {item}: revised proposal {new['quantity']} {new['unit']} differs from addendum instruction {asserted['quantity']} {asserted['unit']}. Confirm pay unit/quantity before pricing.")
        predecessor=predecessors.get(item,[]);inputs.extend(predecessor)
        spelling=lambda t:" ".join(re.findall(r"[A-Z0-9]+",t.upper()))
        predecessor_differs=bool(predecessor and not any(spelling(old["description"]) in spelling(x["quote"].split("replaces",1)[-1]) for x in predecessor))
        drawings=[x for x in drawing_rows if x["item"]==item and x["source"]["file_version_id"]==current]
        inputs.extend(x["source"] for x in drawings)
        if any(x["unit"]!=new["unit"] or x["quantity"]!=new["quantity"] for x in drawings):
            if not conflict:holds.append(f"Item {item}: drawing schedule and revised proposal differ; confirm source applicability.")
            conflict=True
        rows.append({"item":item,"prior":old,"revised":new,"instruction":asserted,"current_unit_quantity_conflict":conflict,
                     "issuer_predecessor_wording":predecessor,"issuer_predecessor_description_differs":predecessor_differs,"drawing_schedule_observations":drawings,
                     "same_printed_amount":new["amount_literal"]==old["amount_literal"] and bool(re.fullmatch(r"\$[\d,]+(?:\.\d+)?",new["amount_literal"] or "")),
                     "same_unit_delta":None if conflict or old["unit"]!=new["unit"] else _number(str(Decimal(new["quantity"])-Decimal(old["quantity"]))),
                     "price_change_certified":False,"classification":"SOURCE_ROW_COMPARISON_REVIEW_ONLY"})
    if not rows:raise ValueError("No complete selected source row groups.")
    # Scope notes are supporting candidates only: show original nearby wording;
    # do not make an unauthored allocation or label a visual element.
    tokens=set()
    for x in rows:
        for word in re.findall(r"[A-Z][A-Z-]{4,}",x["revised"]["description"].upper()):
            if word not in {"CONSTRUCTION","SERVICE","SURVEY","CLASS","INCH"}:tokens.add(word)
    note_refs=[]
    for row,pg,text,raw_norm in payment:
        if row["file_version_id"]!=current:continue
        lines=text.splitlines()
        for i,line in enumerate(lines):
            if not re.search(r"PAID AS|PAID FOR AS|HORIZONTAL LENGTH|VERTICAL LENGTH",line,re.I):continue
            lo=max(0,i-1);hi=min(len(lines),i+5);quote="\n".join(lines[lo:hi])
            if _norm(quote) not in raw_norm or not any(re.search(r"(?<![\w-])"+re.escape(t)+r"(?![\w-])",quote,re.I) for t in tokens):continue
            note=_evidence(row,pg,lo+1,quote,"Payment scope observation — confirm applicability")
            if note not in note_refs:note_refs.append(note)
            if len(note_refs)>=12:break
        if len(note_refs)>=12:break
    inputs.extend(issues[:8]);inputs.extend(note_refs)
    # The same evidence dictionaries are referenced by source observations and
    # inputs. Keep the native region on both; missing/duplicate is not guessed.
    for source in inputs:
        source["native_quote_region"]=locate_native_quote(receipts[(source["file_version_id"],source["page_no"])],source["quote"])
    if len(rows)!=len(ids):holds.append("Some requested items have no complete evidence; omitted items are not zero.")
    holds.append("Drawing-region, payment-scope applicability, and professional confirmation remain engineer review; no separate quantities or prices inferred.")
    return inputs,{"summary":"Preliminary historical bid addendum impact review; no pricing or contractual certification.",
        "items":rows,"payment_scope_candidates":note_refs,"supersession_source":issues[:8],
        "requested_ids":ids,"activity_id_variants":{k:sorted(v) for k,v in activity.items()},"source_inventory":inventory,"project_source_inventory":project_inventory,"verified_page_receipts":pages,
        "holds":holds,"approval_allowed":False,"can_govern_truth":False}

def run_bid_addendum_review(db,global_db,project_id,query):
    task=EngineeringRequest(db,project_id,query,global_db=global_db,journey="U02",intent="BID_ADDENDUM_IMPACT",
                            deliverable="Source-linked tender addendum impact draft",allowed_tools=("calculator.local",),max_calls=25)
    ctx=get_engineering_context(db,project_id);inputs=[];result=None;tools=[]
    def finish(state,reason):
        payload={"run_id":task.run_id,"project_id":project_id,"engineering_context":ctx,"state":state,"reason":reason,
                 "inputs":inputs,"references":[],"tool_results":tools,"result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,payload,classification="OBSERVED_BID_DIFFERENCE_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",
                    holds=result["holds"] if state=="PROPOSED" else [reason])
        response={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":payload,
                  "citations":[{"source_path":r["source_path"],"file_version_id":r["file_version_id"],"location":r["location"],"authority":"support_only"} for r in inputs]}
        if state=="PROPOSED":
            for r in result["items"]:
                response["answer"]+=f"\nItem {r['item']}: {r['prior']['description']} | {r['prior']['quantity']} {r['prior']['unit']} → {r['revised']['description']} | {r['revised']['quantity']} {r['revised']['unit']}."
                if r["current_unit_quantity_conflict"]:response["answer"]+=f" HOLD: current source quantities/units disagree; instruction {r['instruction']['quantity']} {r['instruction']['unit']}."
                elif r["same_unit_delta"] is not None:response["answer"]+=f" Quantity delta {r['same_unit_delta']} {r['revised']['unit']}."
                if r["same_printed_amount"]:response["answer"]+=f" Same printed amount {r['revised']['amount_literal']}; not a new cost."
                if r.get("revision_history"):
                    response["answer"]+=" Issue history: "+" → ".join(f"Issue {x['issue']}: {x['proposal']['quantity']} {x['proposal']['unit']} (printed price {x['proposal']['price_literal']})" for x in r["revision_history"])+"."
                    if r.get("printed_price_terms_changed"):response["answer"]+=f" Printed price terms changed (latest unit price {r['revised']['price_literal']}, amount {r['revised']['amount_literal']}); not an independently approved cost."

                if r["issuer_predecessor_description_differs"]:response["answer"]+=" Issuer predecessor description differs from the actual original proposal; retain both for review."
                if r["drawing_schedule_observations"]:response["answer"]+=" Drawing schedule: "+", ".join(f"{a['quantity']} {a['unit']} ({a['source']['location']})" for a in r["drawing_schedule_observations"])+"."
            if result["payment_scope_candidates"]:
                response["answer"]+="\nNative payment-scope excerpts (review):"
                for n in result["payment_scope_candidates"][:3]:response["answer"]+="\n"+n["location"]+" | "+n["quote"]
            response["answer"]+="\n"+"\n".join(result["holds"])
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project_id,task.run_id,project_output="Working")
            except (ValueError,OSError,TypeError,KeyError) as exc:response["answer"]+="\nSaved review, draft export held: "+str(exc)
        return response
    if re.search(r"\b(?:do not|don.t|never|instead of|not to)\b",query,re.I):return finish("HOLD","A negated or conditional addendum instruction requires clarification.")
    if not validate_current_context(ctx) or ctx["stage"]!="TENDER":return finish("HOLD","Set tender-stage project context before reviewing bid addenda.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U02","algorithm":"Exact current native bid row and explicit issuer replacement review"})
    try:
        inputs,result=snapshot_bid_review(db,project_id,query)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY",authority_holds=result["holds"])
        task.advance("EXECUTING")
        for row in result["items"]:
            if row["same_unit_delta"] is not None:
                calc=task.execute("calculator.local",{"operation":"subtract","inputs":[row["revised"]["quantity"],row["prior"]["quantity"]]})
                tools.append(calc)
                if Decimal(calc["tool_response"]["result"]["computed_result"])!=Decimal(row["same_unit_delta"]):raise ValueError("Independent arithmetic disagreement.")
        if snapshot_bid_review(db,project_id,query)!=(inputs,result) or get_engineering_context(db,project_id)!=ctx:raise ValueError("Current source or context changed during review.")
        from src.application.services.bid_fact_review import persist_bid_assertions
        persist_bid_assertions(db,project_id,query,result)
        task.advance("CHECKED",checks=[{"check":"native bid row/current version and issuer relationship","status":"PASS"},{"check":"same-unit arithmetic","status":"PASS"},{"check":"unit scope and visual evidence","status":"REVIEW_ONLY"}])
        return finish("PROPOSED",result["summary"])
    except (ValueError,OSError,KeyError,TypeError,ImportError,RuntimeError) as exc:
        return finish("HOLD",str(exc))

def validate_saved_bid_review(db,project_id,query,work):
    if snapshot_bid_review(db,project_id,query)!=(work["inputs"],work["result"]):
        raise ValueError("Current bid evidence changed; regenerate.")
