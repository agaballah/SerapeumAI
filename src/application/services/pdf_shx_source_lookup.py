"""Read exact existing PDF author-supplied SHX comment source records.

No source re-extraction, OCR, interpretation, measurement, or duplicate data
store. Annotation literals are not proof of visible drawing glyphs.
"""
import hashlib,json,math
from src.engine.extractors.pdfium_vector_evidence import digest

def inventory(meta,page):
    """Only exact known SHX /Square annotation identity; preserve holds."""
    records=[];held=[]
    for row in meta.get("pdf_markup_source_fields",[]):
        f=row.get("fields") or {}
        def value(k):return (f.get(k) or {}).get("value")
        if value("/Subtype")!="/Square" or value("/T")!="AutoCAD SHX Text":continue
        rect=value("/Rect");contents=value("/Contents");index=row.get("annotation_index");obj=row.get("object")
        identity={"page":page,"annotation_index":index,"object":obj}
        if (row.get("page")!=page or type(index) is not int or index<0 or not isinstance(obj,dict)
            or type(obj.get("object")) is not int or type(obj.get("generation")) is not int
            or (f.get("/Contents") or {}).get("kind")!="text" or not isinstance(contents,str)
            or not contents or not isinstance(rect,list) or len(rect)!=4
            or any(not isinstance(v,dict) or v.get("kind")!="number" or type(v.get("value")) not in (int,float) or not math.isfinite(v["value"]) for v in rect)):
            held.append({**identity,"reason":"EXACT_SHX_SOURCE_FIELD_UNAVAILABLE"});continue
        # Rectangle order is authored; normalized bounds are separate and
        # remain PDF user space, not engineering coordinates.
        x0,y0,x1,y1=[v["value"] for v in rect]
        records.append({**identity,"author":value("/T"),"subtype":value("/Subtype"),"literal":contents,
            "ordered_rect":[x0,y0,x1,y1],"normalized_bbox_user_points":[min(x0,x1),min(y0,y1),max(x0,x1),max(y0,y1)],
            "flags":value("/F"),"annotation_name":value("/NM"),"primary_annotation_sha256":digest(row),
            "coordinate_space":"PDF_USER_SPACE_NOT_CALIBRATED","authority":"AUTHORED_SHX_ANNOTATION_LITERAL_ONLY",
            "visible_glyph_status":"UNVERIFIED","can_govern_truth":False})
    indexes=[x["annotation_index"] for x in records]
    if len(set(indexes))!=len(indexes):raise ValueError("Ambiguous SHX source annotation identities.")
    budget=meta.get("pdf_markup_source_budget_hold",0)
    return {"records":records,"held":held,"markup_budget_hold":budget,"record_sha256":digest(records),
            "scope_status":"AUTHORED_SHX_SOURCE_SCOPE_HELD" if held or budget else "AUTHORED_SHX_SOURCE_RECORDS_PRESENT",
            "visible_text_complete":False}

def read_current(db,vid,page=None):
    from src.application.services.source_recovery import _source,_rows,assess
    ident,_,_=_source(db,vid)
    if ident["file_ext"]!=".pdf" or page is not None and (type(page) is not int or page<1):raise ValueError("Select exact current PDF physical page.")
    rows=_rows(db,ident);prior=[r for r in rows if r["kind"]=="ASSESSMENT"]
    if not prior or prior[-1]["status"]=="SOURCE_CUSTODY_MISMATCH_HOLD":raise ValueError("Existing source coverage/custody not verified; no SHX lookup.")
    old={e["page"]:e["input_sha256"] for e in prior[-1]["payload"]["body"]["entries"]}
    now,_=assess(db,vid)
    current={e["page"]:e for e in now["entries"]}
    result=[];held=[];pages=[];sql="SELECT page_no,metadata_json FROM pdf_pages WHERE file_version_id=?";params=[vid]
    if page is not None:sql+=" AND page_no=?";params.append(page)
    for n,raw in db.execute(sql+" ORDER BY page_no",tuple(params)):
        x=inventory(json.loads(raw or "{}"),n)
        if not x["records"] and not x["held"] and not x["markup_budget_hold"]:continue
        if n not in old or n not in current or old[n]!=current[n]["input_sha256"]:
            raise ValueError("Current primary source annotation metadata differs from intake assessment.")
        metadata_sha=hashlib.sha256(raw.encode()).hexdigest()
        for rr in x["records"]:
            loc=f"PDF page {n}, primary annotation index {rr['annotation_index']}, object {rr['object']['object']} {rr['object']['generation']}"
            result.append({**rr,"source_path":ident["source_path"],"file_version_id":vid,"source_sha256":ident["source_sha256"],
                "extraction_run_id":ident["extraction_run_id"],"primary_page_metadata_sha256":metadata_sha,"location":loc})
        held.extend(x["held"]);pages.append({"page":n,"record_count":len(x["records"]),"primary_page_metadata_sha256":metadata_sha,"markup_budget_hold":x["markup_budget_hold"]})
    if len(result)>1000 or sum(len(x["literal"]) for x in result)>100000:raise ValueError("Source comment output exceeds bounded lookup; select a physical page.")
    if not result:raise ValueError("No qualifying authored SHX annotation text in current stored source; absence of visible text is not established.")
    return {"status":"EXACT_PRIMARY_SHX_ANNOTATION_LOOKUP_REVIEW_ONLY","source":ident,"pages":pages,"records":result,"held":held,
            "primary_source_assessment_id":prior[-1]["receipt_id"],"can_govern_truth":False,"secondary_reinspection":False,
            "visible_text_complete":False}
