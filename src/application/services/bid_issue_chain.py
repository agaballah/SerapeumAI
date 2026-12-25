"""Exact full-attachment supersession within the existing bid review skill.

A proposal and the issuer's information-only contract attachment are separate
observations. Only complete consecutive replacement clauses establish order;
file name, upload time, and repeated quantities never establish precedence.
"""
import json,re
from decimal import Decimal
from pathlib import Path

PROPOSAL=r"PROPOSAL ATTACHMENT:\s*PART C\s*-\s*BID\s+ITEMS,\s*QUANTITIES\s+AND\s+PRICES"
CONTRACT=r"CONTRACT ATTACHMENT:\s*ITEM 2\s*-\s*BID\s+ITEMS,\s*QUANTITIES\s+AND\s+PRICES"
HEAD={role:re.compile(pattern+r":\s*(\d+) of (\d+)",re.I) for role,pattern in (("PROPOSAL",PROPOSAL),("CONTRACT_INFORMATION",CONTRACT))}
ISSUE=re.compile(r"REVISED PER ADDENDUM(?: NO\.)?\s*(\d+)",re.I)
ACTIVITY=re.compile(r"ACTIVITY\s+ID(?:\s+NO\.?)?\s*([\d-]+)",re.I)
BASE=r"([\d]{1,6})\s+\*?\s*(\d{3,}(?:-[A-Z0-9]+)+)\s+(.+?)\s+([A-Z]{1,6})\s+(\d+(?:,\d{3})*(?:\.\d+)?)"
MONEY=r"(\$[\d,_]+(?:\.\d+)?|\$[ _]+)"
PROPOSAL_ROW=re.compile(r"^\s*"+BASE+r"\s+"+MONEY+r"\s+"+MONEY+r"\s*$")
CONTRACT_ROW=re.compile(r"^\s*"+BASE+r"(?:\s+"+MONEY+r"\s+"+MONEY+r")?\s*$")
def _clause(pattern):
    # The complete issuer sentence is bound as an original source quotation.
    return re.compile(r"Delete\s+in\s+its\s+entirety\s+"+pattern+r"(?:,\s*REVISED PER ADDENDUM(?: NO\.)?\s*(\d+))?,\s*Page\s+1\s+of\s+(\d+)\s+through\s+Page\s+\2\s+of\s+\2\.\s*Replace\s+with\s+"+pattern+r",\s*REVISED PER ADDENDUM(?: NO\.)?\s*(\d+),\s*Page\s+1\s+of\s+(\d+)\s+through\s+Page\s+\4\s+of\s+\4, attached herein\.",re.I)
CLAUSES={"PROPOSAL":_clause(PROPOSAL),"CONTRACT_INFORMATION":_clause(CONTRACT)}

def needs_chain(db,rows):
    # A positive literal predecessor clause warrants complete revision-chain
    # review rather than the old two-file item-instruction route.
    for row in rows:
        for text, in db.execute("SELECT text_content FROM pdf_pages WHERE file_version_id=?",(row["file_version_id"],)):
            if text and any((m:=c.search(text)) and m[1] for c in CLAUSES.values()):
                return True
    return False

def related_issue_rows(db,selected,project_rows):
    """Routing hint only: positive extracted activity and attachment markers.
    The later source-bound chain review still verifies every exact original.
    """
    def candidate_activity(row):
        ids=set()
        for text, in db.execute("SELECT text_content FROM pdf_pages WHERE file_version_id=?",(row["file_version_id"],)):
            if text and (any(h.search(text) for h in HEAD.values()) or any(c.search(text) for c in CLAUSES.values())):
                ids.update(m[1].replace("-","") for m in ACTIVITY.finditer(text))
        return ids
    active=set().union(*(candidate_activity(r) for r in selected))
    return [r for r in project_rows if candidate_activity(r)&active] if len(active)==1 else selected

def snapshot_chain(db,project_id,ids,selected,project_inventory):
    from src.application.services.bid_addendum_review import _norm,_number,_evidence
    from src.application.services.file_inspector_presentation import verified_inspector_archive
    from src.application.services.project_intake import authorized_source
    from src.infra.persistence.original_archive import sha256_file
    from src.infra.services.document_reader_process import execute_document_review
    from src.application.services.pdfium_raw_text_review import read_page,locate_native_quote
    if not 2<=len(selected)<=6:raise ValueError("Select the original plus every consecutive issued addendum.")
    issues={};all_refs=[];verified=[]
    for row in selected:
        if row["status"] not in ("SUCCESS","PARTIAL"):raise ValueError("One chain source is unreadable.")
        archive=verified_inspector_archive(db,row)
        live=authorized_source(Path(db.root_dir).parent,row["source_path"])
        if not Path(live).is_file() or sha256_file(live)!=row["sha256"]:raise ValueError("Current chain source changed; finish intake.")
        dbpages=db.execute("SELECT page_no,text_content FROM pdf_pages WHERE file_version_id=? ORDER BY page_no",(row["file_version_id"],)).fetchall()
        page_ids=[pg for pg,text in dbpages if text and (any(h.search(text) for h in HEAD.values()) or any(c.search(text) for c in CLAUSES.values()))]
        if not page_ids:raise ValueError("No bounded native attachment or issuer replacement pages.")
        native,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_native_text_set","page":page_ids[0],"backend":"pdfium","pages":page_ids,"mode":"bid"})
        tables={k:{} for k in HEAD};clauses={};activity=set();numbers=set();observations={k:{} for k in HEAD}
        for entry in native["pages"]:
            page,text=entry["page_no"],entry["text"]
            receipt=read_page(db,row["file_version_id"],page)
            if receipt["status"]!="NATIVE_TEXT_CAPTURED" or receipt["manifest"].get("unresolved_native_characters"):
                raise ValueError("Native attachment character evidence is incomplete.")
            raw_norm=_norm("".join(c.get("text") or "" for c in receipt["characters"]))
            verified.append({"source_sha256":row["sha256"],"page_no":page,"native_manifest_sha256":receipt["manifest"]["chunk_set_sha256"],"source_lane":"ARCHIVED_NATIVE_CHARACTERS_ONLY","full_character_sequence_matches":_norm(text)==raw_norm})
            def evidence(quote,line,role):
                if not _norm(quote) or _norm(quote) not in raw_norm:raise ValueError("Source quotation not retained.")
                source=_evidence(row,page,line,quote,role)
                source["native_quote_region"]=locate_native_quote(receipt,quote)
                return source
            for role,h in HEAD.items():
                match=h.search(text)
                if not match:continue
                if _norm(match[0]) not in raw_norm:raise ValueError("Attachment header identity not present in original character receipt.")
                sheet,total=map(int,match.groups())
                if not 1<=sheet<=total<=20 or sheet in tables[role]:raise ValueError("Incomplete, duplicated or oversized attachment pagination.")
                tables[role][sheet]=total
                a={m[1].replace("-","") for m in ACTIVITY.finditer(text) if _norm(m[0]) in raw_norm}
                if len(a)!=1:raise ValueError("Attachment activity identity is missing or ambiguous.")
                activity.update(a)
                rev={int(m[1]) for m in ISSUE.finditer(text) if _norm(m[0]) in raw_norm}
                if len(rev)>1:raise ValueError("Ambiguous attachment revision.")
                numbers.add(next(iter(rev)) if rev else 0)
                if role=="CONTRACT_INFORMATION" and ("FOR INFORMATION ONLY" not in text.upper() or "FOR INFORMATION ONLY" not in raw_norm.upper()):
                    raise ValueError("Contract attachment authority not established for this review route.")
                parser=PROPOSAL_ROW if role=="PROPOSAL" else CONTRACT_ROW
                for line_no,line in enumerate(text.splitlines(),1):
                    m=parser.fullmatch(line)
                    if not m or str(int(m[1])) not in ids:continue
                    item,code,desc,unit,qty,price,amount=m.groups()
                    item=str(int(item))
                    if item in observations[role]:raise ValueError("Duplicate selected item within same issue attachment.")
                    observations[role][item]={"item":item,"code":code,"description":desc.strip(),"unit":unit,"quantity":_number(qty),
                        "price_literal":price,"amount_literal":amount,"source":evidence(line,line_no,role)}
            for role,pattern in CLAUSES.items():
                matches=list(pattern.finditer(text))
                if not matches:continue
                if len(matches)!=1 or role in clauses:raise ValueError("Ambiguous issuer attachment replacement.")
                m=matches[0];pre,old_count,rev,new_count=int(m[1] or 0),int(m[2]),int(m[3]),int(m[4])
                a={x[1].replace("-","") for x in ACTIVITY.finditer(text) if _norm(x[0]) in raw_norm}
                if len(a)!=1:raise ValueError("Issuer clause activity identity is missing or ambiguous.")
                activity.update(a)
                clauses[role]={"previous_issue":pre,"issue":rev,"previous_pages":old_count,"pages":new_count,
                    "source":evidence(m[0],1+text[:m.start()].count("\n"),"ISSUER_FULL_ATTACHMENT_REPLACEMENT")}
        if len(activity)!=1 or len(numbers)!=1:raise ValueError("Attachment activity or issue identity does not agree.")
        issue=next(iter(numbers))
        if issue in issues:raise ValueError("Duplicate attachment issue.")
        for role in ("PROPOSAL","CONTRACT_INFORMATION") if issue else ("PROPOSAL",):
            totals=set(tables[role].values())
            if len(totals)!=1 or set(tables[role])!=set(range(1,next(iter(totals))+1)):
                raise ValueError("Complete attachment page sequence required.")
        if issue and (set(clauses)!=set(HEAD) or any(c["issue"]!=issue or c["previous_issue"]!=issue-1 or c["pages"]!=len(tables[role]) for role,c in clauses.items())):
            raise ValueError("Exact consecutive issuer replacement clauses not established.")
        issues[issue]={"issue":issue,"activity":next(iter(activity)),"source_path":row["source_path"],"file_version_id":row["file_version_id"],
            "source_sha256":row["sha256"],"proposal_pages":len(tables["PROPOSAL"]),"contract_information_pages":len(tables["CONTRACT_INFORMATION"]),
            "clauses":clauses,"observations":observations}
    sequence=sorted(issues)
    if sequence!=list(range(len(issues))) or len({v["activity"] for v in issues.values()})!=1:
        raise ValueError("Same activity and complete consecutive issuer chain required; a predecessor is missing or unrelated.")
    for j in sequence[1:]:
        for role,clause in issues[j]["clauses"].items():
            if j>1 or role=="PROPOSAL":
                prev=issues[j-1]["proposal_pages" if role=="PROPOSAL" else "contract_information_pages"]
                if clause["previous_pages"]!=prev:raise ValueError("Issuer predecessor pagination differs from archived issue.")
            all_refs.append(clause["source"])
    rows=[];holds=[];latest=sequence[-1]
    for item in ids:
        hist=[]
        for j in sequence:
            obs=issues[j]["observations"]
            p=obs["PROPOSAL"].get(item);c=obs["CONTRACT_INFORMATION"].get(item)
            if not p or (j and not c):break
            hist.append({"issue":j,"proposal":p,"contract_information":c})
        if len(hist)!=len(sequence):
            holds.append(f"Item {item}: incomplete or wrapped native row; no quantity or price inferred.");continue
        old,new,mirror=hist[0]["proposal"],hist[-1]["proposal"],hist[-1]["contract_information"]
        for step in hist:
            all_refs.append(step["proposal"]["source"])
            if step["contract_information"]:all_refs.append(step["contract_information"]["source"])
        def value(row):return (row["code"],row["unit"],row["quantity"])
        conflict=(new["unit"],new["quantity"])!=(mirror["unit"],mirror["quantity"])
        code_conflict=new["code"]!=mirror["code"] or old["code"]!=new["code"]
        if code_conflict:holds.append(f"Item {item}: item code differs; no quantity delta inferred.")
        if conflict:holds.append(f"Item {item}: current proposal and information-only attachment disagree; confirm issuer scope.")
        amount_change=old["amount_literal"]!=new["amount_literal"] or old["price_literal"]!=new["price_literal"]
        price_conflict=any(mirror[k] is not None and mirror[k]!=new[k] for k in ("price_literal","amount_literal"))
        if price_conflict:holds.append(f"Item {item}: printed terms in current proposal and information-only attachment differ; confirm issuer.")
        row={"item":item,"prior":old,"revised":new,"instruction":{**mirror,"source_occurrences":[mirror["source"]]},
            "revision_history":hist,"current_unit_quantity_conflict":conflict,"current_code_quantity_unit_conflict":conflict or code_conflict,
            "issuer_predecessor_wording":[],"issuer_predecessor_description_differs":False,"drawing_schedule_observations":[],
            "same_printed_amount":new["amount_literal"]==old["amount_literal"] and bool(re.fullmatch(r"\$[\d,]+(?:\.\d+)?",new["amount_literal"] or "")),
            "printed_price_terms_changed":amount_change,"current_printed_price_terms_conflict":price_conflict,"same_unit_delta":None if conflict or code_conflict or old["unit"]!=new["unit"] else _number(str(Decimal(new["quantity"])-Decimal(old["quantity"]))),
            "price_change_certified":False,"classification":"SOURCE_ROW_COMPARISON_REVIEW_ONLY"}
        rows.append(row)
    if not rows:raise ValueError("No complete selected source row groups.")
    holds.extend(["Information-only attachment is a separate observation, not governing approval. Prior issues are historical, not current contradictions.",
        "Verify all issued documents and scope before pricing; blank price fields are not zero. No contractual approval or quantity inference."])
    chain=[{k:v for k,v in issues[j].items() if k!="observations"} for j in sequence]
    inventory=[[r["file_version_id"],r["sha256"],r["status"]] for r in selected]
    a=chain[0]["activity"]
    return all_refs,{"summary":"Historical consecutive bid attachment replacement review; no pricing or contractual certification.","items":rows,
        "issue_chain":chain,"payment_scope_candidates":[],"supersession_source":[c["source"] for x in chain for c in x["clauses"].values()],
        "requested_ids":ids,"activity_id_variants":{"ORIGINAL_PROPOSAL":[a],"REVISED_PROPOSAL":[a]},"source_inventory":inventory,
        "project_source_inventory":project_inventory,"verified_page_receipts":verified,"holds":holds,"approval_allowed":False,"can_govern_truth":False}
