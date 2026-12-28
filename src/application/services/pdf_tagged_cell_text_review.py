"""Source-only top-level tagged cell literal membership, not table semantics."""
import json,hashlib,collections
from src.engine.extractors.pdfium_vector_evidence import digest
from src.application.services.pdf_tagged_table_review import read_page as tags
from src.application.services.pdfium_raw_text_review import read_page as text

SKILL="PDF_TAGGED_NATIVE_CELL_TEXT"

def prepare(db,vid,page):
    """Exact known table cell structures; independent native text remains untouched."""
    t=tags(db,vid,page)
    if t.get("status") not in ("CAPTURED","PARTIAL_SOURCE_HOLD"):return None
    cells=[r for r in t["records"] if r["mapped_role"] in ("/TH","/TD") and any(x.get("page")==page for x in r["content_refs"])]
    if not cells:return None
    raw=text(db,vid,page)
    if raw["status"]!="NATIVE_TEXT_CAPTURED" or raw["manifest"].get("unresolved_native_characters"):return {"status":"KNOWN_TAGGED_CELL_NATIVE_TEXT_HELD","page":page,"table_sha256":digest(t),"cell_count":len(cells),"eligible":False}
    marks=collections.defaultdict(list)
    for m in t["marks"]:
        if m["stream"] is None:marks[m["mcid"]].append(m)
    count=collections.Counter(x.get("mcid") for c in cells for x in c["content_refs"] if x.get("page")==page and x.get("stream") is None)
    rows=[];ids=set();has_text=False
    for c in cells:
        refs=[]
        for x in c["content_refs"]:
            if x.get("page")!=page:continue
            mid=x.get("mcid");m=marks.get(mid,[])
            state="UNRESOLVED_OR_NESTED_MARK_HOLD";selected=None
            if x.get("stream") is None and type(mid) is int and mid>=0 and len(m)==1 and m[0]["scope"]==[]:
                selected=m[0]
                if count[mid]!=1:state="AMBIGUOUS_SHARED_MCID_HOLD"
                elif any(l["scope"]!=[] for l in selected["text_show_locations"]):state="NESTED_TEXT_SHOW_HOLD"
                elif not selected["text_show_locations"]:state="NON_TEXT_MARK_HOLD";ids.add(mid)
                else:state="EXACT_TOP_LEVEL_TEXT_MARK";ids.add(mid);has_text=True
            refs.append({"ref":x,"mark":selected,"source_state":state})
        rows.append({"cell":c,"claims":refs})
    return {"status":"KNOWN_AUTHORED_TAGGED_CELL_LITERAL_BINDING_GAP","page":page,"cell_count":len(cells),
            "eligible":has_text and 0<len(ids)<=1000,"requested_mcids":sorted(ids),"cells":rows,
            "table_sha256":digest(t),"table_source_status":t["status"],"table_source_holds":t["holds"],
            "primary_native_manifest_sha256":raw["manifest"]["chunk_set_sha256"],"source_sha256":raw["manifest"]["source_sha256"]}

def validate_worker(payload,sha,page,ids):
    from src.engine.extractors.pdfium_text_evidence import SCHEMA,MAX_PAGE_CHARS
    if not isinstance(payload,dict) or set(payload)!={"source_sha256","page","native_manifest","marks","can_govern_truth"} or payload["source_sha256"]!=sha or payload["page"]!=page or payload["can_govern_truth"] is not False:raise ValueError("Native cell reinspection identity mismatch.")
    m=payload["native_manifest"];marks=payload["marks"]
    if not isinstance(m,dict) or m.get("schema")!=SCHEMA or m.get("source_sha256")!=sha or m.get("page_no")!=page or m.get("status")!="NATIVE_TEXT_CAPTURED" or type(m.get("characters")) is not int or not 0<=m["characters"]<=MAX_PAGE_CHARS or not isinstance(marks,list) or [x.get("mcid") for x in marks]!=ids:raise ValueError("Native cell reinspection manifest unavailable.")
    used=set()
    for mark in marks:
        if set(mark)!={"mcid","native_indices","generated_whitespace_indices"}:raise ValueError("Unexpected cell mark fields.")
        for key in ("native_indices","generated_whitespace_indices"):
            ix=mark[key]
            if not isinstance(ix,list) or any(type(i) is not int or not 0<=i<m["characters"] for i in ix) or ix!=sorted(set(ix)) or used.intersection(ix):raise ValueError("Ambiguous native marked character index.")
            used.update(ix)

def protected_mapping(path,sha,page,ids):
    import ctypes as C
    import pypdfium2
    import pypdfium2.raw as R
    from types import SimpleNamespace
    from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count
    from src.engine.extractors.pdfium_text_evidence import capture_page_text,MAX_PAGE_BYTES
    check_source_size(path);doc=pypdfium2.PdfDocument(str(path))
    try:
        if not 1<=page<=check_page_count(len(doc)):raise ValueError("Exact page required.")
        pg=doc[page-1]
        try:
            m,rows,_=capture_page_text(SimpleNamespace(_page=pg,rotation=pg.get_rotation()),sha,page,"tagged-cell-review",0,MAX_PAGE_BYTES)
            if m["status"]!="NATIVE_TEXT_CAPTURED" or m["unresolved_native_characters"]:raise ValueError("Complete native page character capture required.")
            chars=[c for r in rows for c in r["data"]["raw"]["records"]]
            tp=pg.get_textpage()
            try:
                if tp.count_chars()!=len(chars):raise ValueError("Native character sequence changed.")
                top={C.cast(R.FPDFPage_GetObject(pg.raw,i),C.c_void_p).value for i in range(R.FPDFPage_CountObjects(pg.raw))}
                mapping=[];by={i:{"mcid":i,"native_indices":[],"generated_whitespace_indices":[]} for i in ids}
                for c in chars:
                    i=c["char_index"];obj=R.FPDFText_GetTextObject(tp.raw,i)
                    mid=R.FPDFPageObj_GetMarkedContentID(obj) if obj and C.cast(obj,C.c_void_p).value in top else -1
                    mapping.append(mid)
                    if mid in by and c["pdfium_generated_flag"]==0:by[mid]["native_indices"].append(i)
                j=0
                while j<len(chars):
                    c=chars[j]
                    if mapping[j]>=0 or c["pdfium_generated_flag"]!=1 or not (c["text"] or "").isspace():j+=1;continue
                    k=j
                    while k<len(chars) and mapping[k]<0 and chars[k]["pdfium_generated_flag"]==1 and (chars[k]["text"] or "").isspace():k+=1
                    if j and k<len(chars) and mapping[j-1] in by and mapping[j-1]==mapping[k] and chars[j-1]["pdfium_generated_flag"]==chars[k]["pdfium_generated_flag"]==0:
                        by[mapping[k]]["generated_whitespace_indices"].extend(range(j,k))
                    j=k
            finally:tp.close()
            payload={"source_sha256":sha,"page":page,"native_manifest":m,"marks":[by[x] for x in ids],"can_govern_truth":False}
            validate_worker(payload,sha,page,ids);return payload
        finally:pg.close()
    finally:doc.close()

def compose(db,vid,page,plan,payload):
    current=prepare(db,vid,page)
    if current!=plan or not plan.get("eligible"):raise ValueError("Current authored tagged cell eligibility differs.")
    raw=text(db,vid,page);m=raw["manifest"];chars=raw["characters"]
    validate_worker(payload,plan["source_sha256"],page,plan["requested_mcids"])
    stable=lambda x:{k:v for k,v in x.items() if k not in ("run_id","first_ordinal")}
    if stable(m)!=stable(payload["native_manifest"]):raise ValueError("Protected original native character receipt differs from stored primary source.")
    marks={x["mcid"]:x for x in payload["marks"]};out=[];lines=[]
    for c in plan["cells"]:
        claims=[]
        for x in c["claims"]:
            mid=x["ref"].get("mcid");state=x["source_state"];indices=marks.get(mid) if state in ("EXACT_TOP_LEVEL_TEXT_MARK","NON_TEXT_MARK_HOLD") else None
            literal=None;authored=None
            if indices:
                native=indices["native_indices"];generated=indices["generated_whitespace_indices"]
                if any(chars[i]["pdfium_generated_flag"]!=0 or chars[i]["unicode_map_error_flag"]!=0 for i in native) or any(chars[i]["pdfium_generated_flag"]!=1 or not (chars[i]["text"] or "").isspace() for i in generated):raise ValueError("Source character flags differ from native mapping.")
                # No whitespace is fabricated. Verify each generated run is
                # bracketed by native character indices in this exact MCID.
                ns=set(native);gs=set(generated)
                for i in generated:
                    lo=i-1;hi=i+1
                    while lo in gs:lo-=1
                    while hi in gs:hi+=1
                    if lo not in ns or hi not in ns:raise ValueError("Generated whitespace not bracketed by same source mark.")
                literal="".join(chars[i]["text"] or "" for i in sorted(native+generated));authored="".join(chars[i]["text"] or "" for i in native)
                if state=="EXACT_TOP_LEVEL_TEXT_MARK":
                    if not native or not literal.strip():state="NATIVE_LITERAL_MARK_UNRESOLVED"
                    elif any(not ch.isprintable() and not ch.isspace() for ch in literal):state="NATIVE_LITERAL_CONTROL_CHARACTER_HOLD"
                    else:state="EXACT_NATIVE_MARK_LITERAL_REVIEW_ONLY"
            elif state=="EXACT_TOP_LEVEL_TEXT_MARK":state="NATIVE_LITERAL_MARK_UNRESOLVED"
            claim={**x,"status":state,"native_indices":indices["native_indices"] if indices else [],"generated_whitespace_indices":indices["generated_whitespace_indices"] if indices else [],
                   "native_authored_literal":authored,"native_literal_with_generated_spacing":literal,"source_native_manifest_sha256":m["chunk_set_sha256"]}
            claims.append(claim)
            if state=="EXACT_NATIVE_MARK_LITERAL_REVIEW_ONLY":lines.append({"literal":literal,"source_cell_path":c["cell"]["path"],"source_mcid":mid,"authority":"SOURCE_REVIEW_ONLY"})
        out.append({"cell":c["cell"],"claims":claims})
    return {"status":"TAGGED_NATIVE_CELL_LITERAL_REVIEW_ONLY","page":page,"source_sha256":plan["source_sha256"],"source_plan_sha256":digest(plan),
            "protected_mapping":payload,"source_cells":out,"lines":lines,"can_govern_truth":False,"can_govern_quantity":False}

def recover(db,ident,archive,page):
    from src.infra.services.document_reader_process import execute_document_review
    p=prepare(db,ident["file_version_id"],page)
    if not p or not p.get("eligible"):raise ValueError("No verified authored top-level tagged cell scope.")
    payload,*_=execute_document_review(archive,ident["source_sha256"],{"kind":"pdf_tagged_native_cell_text","page":page,"mcids":p["requested_mcids"]},timeout=65)
    return compose(db,ident["file_version_id"],page,p,payload)

def verify_saved(db,ident,result):
    p=prepare(db,ident["file_version_id"],result["page"])
    if compose(db,ident["file_version_id"],result["page"],p,result["protected_mapping"])!=result:raise ValueError("Saved tagged literal source associations changed.")
