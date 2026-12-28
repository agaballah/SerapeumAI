"""Exact archived native char observations; no word/element inference."""
import json,sqlite3
from src.engine.extractors.pdfium_text_evidence import SCHEMA,RECORD_TYPE,MAX_PAGE_CHARS,MAX_PAGE_BYTES,MAX_CHUNK_BYTES,MAX_CHUNK_ROWS
from src.engine.extractors.pdfium_vector_evidence import canonical,digest
from src.infra.persistence.original_archive import resolve_archive,sha256_file

def read_page(db,vid,page):
    def hold(reason):return {"status":"HOLD","reason":reason,"use":"SOURCE_REVIEW_ONLY"}
    try:
        if type(page) is not int or page<1:return hold("EXACT_PAGE_REQUIRED")
        row=db.execute("SELECT fv.sha256,fv.archive_relpath,fr.project_id FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id WHERE fv.file_version_id=?",(vid,)).fetchone()
        if not row or row["project_id"]!=db.project_id:return hold("SOURCE_VERSION_NOT_IN_PROJECT")
        run=db.execute("SELECT run_id,status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(vid,)).fetchone()
        if not run or run["status"] not in ("SUCCESS","PARTIAL"):return hold("LATEST_EXTRACTION_NOT_COMPLETE")
        pg=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page)).fetchone()
        m=json.loads(pg[0]).get("pdfium_raw_text_manifest") if pg else None
        if not isinstance(m,dict) or m.get("schema")!=SCHEMA or m.get("status")!="NATIVE_TEXT_CAPTURED" or m.get("run_id")!=run["run_id"] or m.get("source_sha256")!=row["sha256"] or m.get("page_no")!=page:
            return hold("NO_EXACT_COMPLETE_MANIFEST")
        if not row["archive_relpath"] or sha256_file(resolve_archive(db.root_dir,row["sha256"],row["archive_relpath"]))!=row["sha256"]:return hold("ARCHIVE_MISSING_OR_CHANGED")
        n,start=m["chunks"],m["first_ordinal"]
        if type(n) is not int or not 0<=n<=MAX_PAGE_CHARS or type(start) is not int or start<0:return hold("INVALID_MANIFEST")
        rows=db.execute("SELECT ordinal,native_or_derivative_id,record_type,raw_json,derivative_sha256 FROM native_reader_records WHERE run_id=? AND file_version_id=? AND ordinal>=? AND ordinal<? ORDER BY ordinal",(run["run_id"],vid,start,start+n)).fetchall()
        if len(rows)!=n:return hold("TEXT_CHUNK_MISSING")
        chars=[];hashes=[];size=0
        for j,r in enumerate(rows):
            raw=json.loads(r["raw_json"]);chunk_bytes=len(canonical(raw).encode("utf-8"))
            if (r["ordinal"]!=start+j or r["native_or_derivative_id"]!=f"pdf-text:{page}:{j}" or r["record_type"]!=RECORD_TYPE or raw.get("page_no")!=page or raw.get("chunk")!=j or raw.get("source_sha256")!=row["sha256"] or raw.get("schema")!=SCHEMA or digest(raw)!=r["derivative_sha256"] or chunk_bytes>MAX_CHUNK_BYTES or not isinstance(raw.get("records"),list) or len(raw["records"])>MAX_CHUNK_ROWS):return hold("TEXT_CHUNK_INTEGRITY_FAILED")
            size+=chunk_bytes;hashes.append(r["derivative_sha256"])
            for ch in raw["records"]:
                if ch.get("char_index")!=len(chars):return hold("TEXT_CHARACTER_SEQUENCE_MISMATCH")
                chars.append(ch)
            if size>MAX_PAGE_BYTES or len(chars)>MAX_PAGE_CHARS:return hold("TEXT_STORAGE_BUDGET")
        if len(chars)!=m["characters"] or size!=m["encoded_bytes"] or digest(hashes)!=m["chunk_set_sha256"]:return hold("TEXT_MANIFEST_INTEGRITY_FAILED")
        from src.engine.extractors.pdfium_text_evidence import mode_evidence
        mode_evidence(m,chars)
        return {"status":"NATIVE_TEXT_CAPTURED","use":"SOURCE_REVIEW_ONLY","manifest":m,"characters":chars}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,sqlite3.Error):return hold("TEXT_EVIDENCE_UNAVAILABLE")

def locate_native_quote(receipt, quote):
    """Map whitespace-normalized exact quote back to native character indices.

    Retain ambiguity. Coordinates are PDF user points, never engineering units.
    Generated whitespace has no geometry; no guessed region for repeats.
    """
    import math
    if receipt.get("status")!="NATIVE_TEXT_CAPTURED" or receipt["manifest"].get("unresolved_native_characters"):
        return {"status":"HOLD","reason":"NATIVE_CHARACTER_SEQUENCE_UNAVAILABLE"}
    chars=receipt["characters"]; out=[]; indices=[]; space=None
    for ch in chars:
        for letter in ch.get("text") or "":
            if letter.isspace():
                if out and space is None:space=ch["char_index"]
                continue
            if space is not None:out.append(" ");indices.append(space);space=None
            out.append(letter);indices.append(ch["char_index"])
    hay="".join(out); needle=" ".join(str(quote).split())
    found=[]; offset=0
    if needle:
        while len(found)<101:
            pos=hay.find(needle,offset)
            if pos<0:break
            found.append((indices[pos],indices[pos+len(needle)-1]+1));offset=pos+1
    base={"source_sha256":receipt["manifest"]["source_sha256"],"page_no":receipt["manifest"]["page_no"],
          "native_text_manifest_sha256":receipt["manifest"]["chunk_set_sha256"],
          "coordinate_frame":receipt["manifest"]["coordinate_frame"],"page_bbox":receipt["manifest"]["page_bbox"],
          "rotation":receipt["manifest"]["rotation"],"match_count":len(found)}
    if len(found)!=1:
        return {**base,"status":"HOLD","reason":"QUOTE_NOT_UNIQUE_OR_MISSING"}
    a,b=found[0]; boxes=[]; line=[]; previous=None
    def flush():
        if line:
            boxes.append([min(x[0] for x in line),min(x[1] for x in line),max(x[2] for x in line),max(x[3] for x in line)]);line.clear()
    for ch in chars[a:b]:
        s=ch.get("text") or ""
        if s in ("\r","\n"):flush();previous=None;continue
        if not s or s.isspace() or ch["pdfium_generated_flag"]==1:continue
        box=ch.get("bbox_user_points")
        if ch["pdfium_generated_flag"]!=0 or ch["unicode_map_error_flag"]!=0 or not box or len(box)!=4 or not all(math.isfinite(x) for x in box):
            return {**base,"status":"HOLD","reason":"QUOTE_GLYPH_POSITION_UNAVAILABLE"}
        # Split disconnected drawing rows/columns rather than one huge guessed rectangle.
        if previous and (min(previous[3],box[3])<=max(previous[1],box[1]) or abs(box[0]-previous[2])>max(12,4*(previous[3]-previous[1]))):
            flush()
        line.append(box);previous=box
    flush()
    if not boxes:return {**base,"status":"HOLD","reason":"QUOTE_WITHOUT_NATIVE_BOX"}
    result={**base,"status":"EXACT_NATIVE_QUOTE","char_start":a,"char_end_exclusive":b,"regions_user_points":boxes}
    # Old immutable quote identities stay unchanged. New current source
    # quotes distinguish native command provenance from visible accuracy.
    if "render_command_spans" in receipt["manifest"]:
        from collections import Counter
        from src.engine.extractors.pdfium_text_evidence import mode_evidence
        try:
            mode=mode_evidence(receipt["manifest"],chars);counts=Counter()
            for x,y,rm,obj in mode.get("spans",[]):
                if min(b,y)>max(a,x):counts[str(rm)]+=min(b,y)-max(a,x)
            held=mode.get("status")!="RENDER_COMMAND_SCOPE_CAPTURED" or any(counts[str(k)] for k in (-1,3,7))
            result["render_command_review"]={"status":"NONPAINTED_OR_UNKNOWN_SOURCE_REVIEW" if held else "PAINT_COMMAND_SOURCE_ONLY",
                "counts":dict(counts),"visible_text_verified":False}
        except ValueError:return {**base,"status":"HOLD","reason":"INVALID_RENDER_COMMAND_RECEIPT"}
    return result

def render_native_quote_crop(db,vid,page,quote,expected):
    """Render the exact authenticated source region in the bounded reader."""
    from PIL import Image
    from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
    from src.infra.services.document_reader_process import execute_document_review
    actual=locate_native_quote(read_page(db,vid,page),quote)
    if actual!=expected or actual.get("status")!="EXACT_NATIVE_QUOTE":
        raise ValueError("Exact unique native quotation region is unavailable or changed.")
    row=resolve_inspector_version(db,file_version_id=vid)
    path=verified_inspector_archive(db,row)
    _,pixels,raw=execute_document_review(path,row["sha256"],{"kind":"pdf_quote_crop","page":page,"regions":actual["regions_user_points"]})
    image=Image.frombytes("RGB",(pixels["width"],pixels["height"]),raw)
    return image,{**actual,"crop_size_pixels":list(image.size),"crop_sha256":pixels["sha256"],
                  "renderer":"PDFium exact archived page; native quote region"}


def native_quote_crop(path,page,regions):
    import math
    import pypdfium2 as pdfium
    from pypdfium2._helpers.bitmap import PdfPosConv
    from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count,check_render
    check_source_size(path)
    doc=pdfium.PdfDocument(str(path))
    try:
        if type(page) is not int or not 1<=page<=check_page_count(len(doc)):raise ValueError("Invalid physical source page.")
        pg=doc[page-1]
        try:
            w,h=pg.get_width(),pg.get_height()
            if not all(math.isfinite(v) and 0<v<=20000 for v in (w,h)):raise ValueError("Invalid page bounds.")
            # PDFium itself transforms user coordinates including page rotation;
            # the crop is taken from the same native page renderer.
            conv=PdfPosConv(pg,(0,0,math.ceil(w),math.ceil(h),0))
            pts=[]
            for x0,y0,x1,y1 in regions:
                pts.extend(conv.to_bitmap(x,y) for x in (x0,x1) for y in (y0,y1))
            left=max(0,min(x for x,y in pts)-8);top=max(0,min(y for x,y in pts)-8)
            right=min(w,max(x for x,y in pts)+8);bottom=min(h,max(y for x,y in pts)+8)
            if right<=left or bottom<=top:raise ValueError("Empty source excerpt.")
            scale=min(2.0,1600/(right-left),1000/(bottom-top))
            if scale<.35:raise ValueError("Source excerpt too wide; open exact archived page.")
            check_render(right-left,bottom-top,scale)
            bm=pg.render(scale=scale,crop=(left,h-bottom,w-right,top),may_draw_forms=False)
            try:image=bm.to_pil().convert("RGB").copy()
            finally:bm.close()
            return image
        finally:pg.close()
    finally:doc.close()

def validate_selected_native_page(payload,sha,page):
    """Validate protected selected-page unchanged capture, same native schema."""
    if not isinstance(payload,dict) or set(payload)!={"manifest","chunks","can_govern_truth"} or payload["can_govern_truth"] is not False:raise ValueError("Invalid selected-page receipt.")
    m=payload["manifest"];chunks=payload["chunks"]
    if not isinstance(m,dict) or not isinstance(chunks,list) or m.get("schema")!=SCHEMA or m.get("source_sha256")!=sha or m.get("page_no")!=page or m.get("run_id")!="query-reinspection" or m.get("status")!="NATIVE_TEXT_CAPTURED" or m.get("unresolved_native_characters")!=0 or m.get("first_ordinal")!=0 or len(chunks)!=m.get("chunks"):raise ValueError("Selected native page hold or identity mismatch.")
    chars=[];hashes=[];size=0
    for j,raw in enumerate(chunks):
        n=len(canonical(raw).encode("utf8"))
        if not isinstance(raw,dict) or raw.get("schema")!=SCHEMA or raw.get("source_sha256")!=sha or raw.get("page_no")!=page or raw.get("chunk")!=j or not isinstance(raw.get("records"),list) or len(raw["records"])>MAX_CHUNK_ROWS or n>MAX_CHUNK_BYTES:raise ValueError("Selected-page chunk mismatch.")
        hashes.append(digest(raw));size+=n
        for c in raw["records"]:
            if not isinstance(c,dict) or c.get("char_index")!=len(chars):raise ValueError("Selected-page character sequence mismatch.")
            chars.append(c)
    if size>2*1024*1024 or len(chars)>MAX_PAGE_CHARS or size!=m.get("encoded_bytes") or len(chars)!=m.get("characters") or digest(hashes)!=m.get("chunk_set_sha256"):raise ValueError("Selected-page manifest mismatch.")
    from src.engine.extractors.pdfium_text_evidence import mode_evidence
    mode_evidence(m,chars)
    return {"status":"NATIVE_TEXT_CAPTURED","use":"SOURCE_REVIEW_ONLY","manifest":m,"characters":chars}

def recover_budgeted_native_page(db,vid,page,*,automatic_budget_limit=None):
    """Only explicit intact storage-budget holds may recover; never conceal corruption."""
    prior=read_page(db,vid,page)
    if prior["status"]=="NATIVE_TEXT_CAPTURED":return prior
    if prior.get("reason")!="NO_EXACT_COMPLETE_MANIFEST":raise ValueError("Native source custody hold cannot be bypassed.")
    from src.application.services.source_recovery import _source,_append,_rows,digest
    from src.infra.services.document_reader_process import execute_document_review
    ident,archive,_=_source(db,vid)
    pg=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page)).fetchone()
    m=json.loads(pg[0]).get("pdfium_raw_text_manifest") if pg else None
    if not isinstance(m,dict) or m.get("status")!="HOLD" or m.get("reason")!="NATIVE_TEXT_STORAGE_BUDGET" or m.get("run_id")!=ident["extraction_run_id"] or m.get("source_sha256")!=ident["source_sha256"] or m.get("page_no")!=page:raise ValueError("No eligible exact native page storage-budget hold.")
    inp=digest([ident,page,m,"EXACT_NATIVE_PAGE_BUDGET_RECOVERY"])
    prior=[r for r in _rows(db,ident) if r["status"]=="EXACT_NATIVE_PAGE_BUDGET_RECOVERED" and r["page_no"]==page and r["input_sha256"]==inp]
    old_raw=None
    if prior:
        previous=prior[-1];body=previous["payload"]["body"]
        if body.get("prior_manifest")!=m:raise ValueError("Previous recovered source hold changed.")
        old_raw=validate_selected_native_page(body["capture"],ident["source_sha256"],page)
        from src.engine.extractors.pdfium_text_evidence import mode_evidence
        if mode_evidence(old_raw["manifest"],old_raw["characters"])["status"]=="RENDER_COMMAND_SCOPE_CAPTURED":
            old_raw["source_recovery_receipt_id"]=previous["receipt_id"];return old_raw
        # Older recovery records lack the current render-mode provenance.
        # One exact original reinspection may add it, never rewrite the old
        # raw record or accept a changed native character projection.
    payload,*_=execute_document_review(archive,ident["source_sha256"],{"kind":"pdf_native_page_characters","page":page},timeout=65)
    raw=validate_selected_native_page(payload,ident["source_sha256"],page)
    if any(raw["manifest"].get(k)!=m.get(k) for k in ("backend","coordinate_frame","page_bbox","rotation")) or raw["manifest"]["characters"]!=m.get("characters_observed"):raise ValueError("Recovered source differs from original bounded hold.")
    if old_raw and (old_raw["manifest"]["chunk_set_sha256"]!=raw["manifest"]["chunk_set_sha256"] or old_raw["characters"]!=raw["characters"]):
        raise ValueError("Earlier exact recovered character projection differs; hold mode qualification.")
    plan={"source":ident,"assessment_sha256":digest([ident,m])}
    rid=_append(db,plan,"DISPOSITION","EXACT_NATIVE_PAGE_BUDGET_RECOVERED",page,{"prior_manifest":m,"capture":payload},inp,native_budget_limit=automatic_budget_limit)
    # Refuse any corrupt stored receipt; keep intake primary record unchanged.
    matches=[r for r in _rows(db,ident) if r["receipt_id"]==rid]
    if len(matches)!=1:raise ValueError("Immutable selected native page receipt unavailable.")
    raw["source_recovery_receipt_id"]=rid
    return raw


def read_fact_native_page(db,vid,page):
    """Separate candidate-fact source input; only exact approved native custody.
    No OCR/visual/model words, no inferred absent glyphs. Existing primary
    record unchanged, old recovery without mode evidence held until qualified.
    """
    primary=read_page(db,vid,page)
    if primary.get("status")=="NATIVE_TEXT_CAPTURED":
        # Old primary native chars are immutable. A distinct exact selected
        # render-command receipt may qualify them for source-only candidates.
        if "render_command_spans" in primary["manifest"]:return primary
        if not db.execute("SELECT 1 FROM source_recovery_receipts WHERE file_version_id=? AND page_no=? AND status='PDF_RENDER_COMMAND_REVIEW_ONLY' LIMIT 1",(vid,page)).fetchone():return primary
        try:
            from src.application.services.source_recovery import _source,_rows,fact_stage
            from src.application.services.pdf_render_command_review import read_current,legacy_fact_receipt
            ident,_,_=_source(db,vid)
            matches=[(r,legacy_fact_receipt(db,ident,r)) for r in _rows(db,ident) if r["page_no"]==page and r["status"]=="PDF_RENDER_COMMAND_REVIEW_ONLY"]
            eligible=[(r,b) for r,b in matches if b]
            if len(eligible)!=1:return primary
            r,provenance=eligible[0];stage=fact_stage(db,vid)
            if stage.get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED" or r["receipt_id"] not in stage.get("receipt_ids",[]):return primary
            review=read_current(db,vid,page,allow_reinspection=False)
            if review["source_recovery_receipt_id"]!=r["receipt_id"] or review["render_command_spans"]["sha256"]!=provenance["render_command_manifest_sha256"]:return primary
            return {**primary,"manifest":{**primary["manifest"],"render_command_spans":{k:v for k,v in review["render_command_spans"].items() if k!="review_required"}},"native_recovery":provenance}
        except (ValueError,OSError,TypeError,KeyError,RuntimeError,AttributeError,sqlite3.Error):return primary
    def hold(reason):return {"status":"HOLD","reason":reason,"use":"SOURCE_REVIEW_ONLY"}
    if primary.get("reason")!="NO_EXACT_COMPLETE_MANIFEST":return primary
    try:
        from src.application.services.source_recovery import _source,_rows,assess,_current_plan_dispositions,_verify_budget_link,PDF_NATIVE_BUDGET,fact_stage
        from src.engine.extractors.pdfium_text_evidence import mode_evidence
        ident,_,_=_source(db,vid)
        pg=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(vid,page)).fetchone()
        meta=json.loads(pg[0] or "{}") if pg else {}
        old=meta.get("pdfium_raw_text_manifest") or {}
        if old.get("status")!="HOLD" or old.get("reason")!="NATIVE_TEXT_STORAGE_BUDGET" or meta.get("evidence_quality")!="NATIVE" or meta.get("composition")!="vector":return primary
        if not db.execute("""SELECT 1 FROM source_recovery_receipts WHERE file_version_id=? AND extraction_run_id=? AND page_no=? AND kind='DISPOSITION' AND status='RAW_RECOVERY_REVIEW_ONLY' LIMIT 1""",(vid,ident["extraction_run_id"],page)).fetchone():
            return hold("CURRENT_NATIVE_BUDGET_RECOVERY_REQUIRED")
        if fact_stage(db,vid).get("status")!="SOURCE_RECOVERY_DISPOSITION_RECORDED":return hold("CURRENT_SOURCE_DISPOSITION_NOT_TERMINAL")
        plan,_=assess(db,vid,page)
        rs=_rows(db,ident);current=_current_plan_dispositions(plan,rs).get(page)
        if not current or current["status"]!="RAW_RECOVERY_REVIEW_ONLY" or current["payload"]["body"].get("selected_skill")!=PDF_NATIVE_BUDGET:return hold("CURRENT_APPROVED_NATIVE_BUDGET_DISPOSITION_REQUIRED")
        _verify_budget_link(db,ident,current,rs)
        link=current["payload"]["body"]["result"]["raw_receipt_id"]
        r=next(x for x in rs if x["receipt_id"]==link)
        raw=validate_selected_native_page(r["payload"]["body"]["capture"],ident["source_sha256"],page)
        mode=mode_evidence(raw["manifest"],raw["characters"])
        if mode.get("status")!="RENDER_COMMAND_SCOPE_CAPTURED" or mode["review_required"]:return hold("RECOVERED_NATIVE_RENDER_COMMAND_REVIEW_REQUIRED")
        raw["native_recovery"]={"source_lane":"CURRENT_APPROVED_EXACT_NATIVE_BUDGET_RECOVERY","raw_receipt_id":link,
          "disposition_receipt_id":current["receipt_id"],"extraction_run_id":ident["extraction_run_id"],"source_sha256":ident["source_sha256"],
          "source_char_manifest_sha256":raw["manifest"]["chunk_set_sha256"],"render_command_manifest_sha256":mode["sha256"]}
        return raw
    except (ValueError,OSError,TypeError,KeyError,RuntimeError,StopIteration,AttributeError,sqlite3.Error):
        return hold("CURRENT_NATIVE_RECOVERY_RECEIPT_OR_SOURCE_HELD")
