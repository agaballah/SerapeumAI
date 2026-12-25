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
    return {**base,"status":"EXACT_NATIVE_QUOTE","char_start":a,"char_end_exclusive":b,"regions_user_points":boxes}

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
