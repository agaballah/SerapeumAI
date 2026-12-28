"""Version-bound authored PDF source operands, with chunk integrity verification."""
import json,sqlite3
from src.engine.extractors.pdf_source_text_operands import (SCHEMA,RECORD_TYPE,MAX_PAGE_ROWS,
    MAX_PAGE_BYTES,MAX_CHUNK_BYTES,MAX_CHUNK_ROWS)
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
        m=json.loads(pg[0]).get("pdf_authored_text_operand_manifest") if pg else None
        if not isinstance(m,dict) or m.get("schema")!=SCHEMA or m.get("status") not in ("AUTHORED_TEXT_SOURCE_CAPTURED","PARTIAL_SOURCE_HOLD") or m.get("run_id")!=run["run_id"] or m.get("source_sha256")!=row["sha256"] or m.get("page_no")!=page:
            return hold("NO_EXACT_SOURCE_OPERAND_MANIFEST")
        if not row["archive_relpath"] or sha256_file(resolve_archive(db.root_dir,row["sha256"],row["archive_relpath"]))!=row["sha256"]:
            return hold("ARCHIVE_MISSING_OR_CHANGED")
        n,start=m["chunks"],m["first_ordinal"]
        if type(n) is not int or not 0<=n<=MAX_PAGE_ROWS or type(start) is not int or start<0:return hold("INVALID_MANIFEST")
        rows=db.execute("SELECT ordinal,native_or_derivative_id,record_type,raw_json,derivative_sha256 FROM native_reader_records WHERE run_id=? AND file_version_id=? AND ordinal>=? AND ordinal<? ORDER BY ordinal",(run["run_id"],vid,start,start+n)).fetchall()
        if len(rows)!=n:return hold("OPERAND_CHUNK_MISSING")
        items=[];hashes=[];size=0
        for j,r in enumerate(rows):
            raw=json.loads(r["raw_json"]);chunk_bytes=len(canonical(raw).encode("utf-8"))
            if (r["ordinal"]!=start+j or r["native_or_derivative_id"]!=f"pdf-authored-text:{page}:{j}" or r["record_type"]!=RECORD_TYPE or raw.get("schema")!=SCHEMA or raw.get("page_no")!=page or raw.get("chunk")!=j or raw.get("source_sha256")!=row["sha256"] or digest(raw)!=r["derivative_sha256"] or chunk_bytes>MAX_CHUNK_BYTES or not isinstance(raw.get("records"),list) or len(raw["records"])>MAX_CHUNK_ROWS):
                return hold("OPERAND_CHUNK_INTEGRITY_FAILED")
            size+=chunk_bytes;hashes.append(r["derivative_sha256"])
            for item in raw["records"]:
                if item.get("record_index")!=len(items):return hold("OPERAND_RECORD_SEQUENCE_MISMATCH")
                items.append(item)
            if size>MAX_PAGE_BYTES or len(items)>MAX_PAGE_ROWS:return hold("OPERAND_STORAGE_BUDGET")
        if len(items)!=m["records"] or sum(v.get("kind")=="text_show" for v in items)!=m["text_show_operations"] or size!=m["encoded_bytes"] or digest(hashes)!=m["chunk_set_sha256"]:
            return hold("OPERAND_MANIFEST_INTEGRITY_FAILED")
        if "authored_clip_status" in m:
            if (sum(v.get("kind")=="authored_clip" for v in items)!=m.get("authored_clip_count") or
                sum(v.get("kind")=="authored_form_bbox" for v in items)!=m.get("authored_form_bbox_count")):
                return hold("AUTHORED_CLIP_MANIFEST_INTEGRITY_FAILED")
        if "authored_table_mark_status" in m:
            marks=[v for v in items if v.get("kind")=="authored_table_mark"]
            text_ids={(tuple(v["scope"]),v["operation_index"],v["operator"]) for v in items if v.get("kind")=="text_show"}
            if (len(marks)!=m.get("authored_table_mark_count") or
                any((tuple(loc["scope"]),loc["operation_index"],loc["operator"]) not in text_ids for mark in marks for loc in mark["text_show_locations"])):
                return hold("AUTHORED_TABLE_MARK_MANIFEST_INTEGRITY_FAILED")
        return {"status":m["status"],"use":"SOURCE_REVIEW_ONLY","manifest":m,"records":items}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,sqlite3.Error):
        return hold("OPERAND_SOURCE_UNAVAILABLE")

def declared_identity_h_text(review):
    """Resolve only authored two-byte Identity-H ToUnicode maps from verified records.

    This is literal PDF map data, not display text, a logical word sequence,
    OCR, proof of visible glyphs or engineering facts. Unmapped codes remain
    explicit; no substitution from fonts, Unicode normalization or model.
    """
    if review.get("status") not in ("AUTHORED_TEXT_SOURCE_CAPTURED","PARTIAL_SOURCE_HOLD"):
        return {"status":"HOLD","reason":"VERIFIED_OPERANDS_REQUIRED","use":"SOURCE_REVIEW_ONLY"}
    from hashlib import sha256
    from src.engine.extractors.pdf_font_mapping_evidence import _declared_unicode
    fonts={};segments={};maps={};holds=[];rows=[]
    try:
        items=review["records"]
        for row in items:
            if row["kind"]=="font":
                fid=row["font_id"]
                if fid in fonts:raise ValueError("Duplicate source font identity")
                fonts[fid]=row;segments[fid]=bytearray()
            elif row["kind"]=="to_unicode_bytes":
                fid=row["font_id"];data=segments[fid];raw=bytes.fromhex(row["hex"])
                if row["offset"]!=len(data) or len(data)+len(raw)>2*1024*1024:
                    raise ValueError("Declared map chunk layout/budget")
                data.extend(raw)
        for fid,font in fonts.items():
            if font.get("encoding_name")!="/Identity-H":continue
            receipt=font.get("to_unicode_stream")
            if receipt is None:
                holds.append({"font_id":fid,"reason":"NO_QUALIFIED_TOUNICODE_STREAM"});continue
            data=bytes(segments[fid])
            if len(data)!=receipt["decoded_bytes"] or sha256(data).hexdigest()!=receipt["decoded_sha256"]:
                raise ValueError("Declared source map digest")
            try:maps[fid]=_declared_unicode(data)
            except (ValueError,UnicodeError,KeyError,IndexError,OverflowError) as exc:
                holds.append({"font_id":fid,"reason":str(exc)[:120]})
        observed=mapped=0;unsupported=0;char_budget=0
        for row in items:
            if row["kind"]!="text_show":continue
            font=row.get("font") or {};fid=font.get("font_id")
            mapping=maps.get(fid)
            if mapping is None:
                unsupported+=1;continue
            for j,a in enumerate(row["operands"]):
                seq=a["value"] if a["kind"]=="array" else [a]
                for k,t in enumerate(seq):
                    if t["kind"]!="encoded_string":continue
                    raw=bytes.fromhex(t["hex"])
                    if len(raw)%2:
                        holds.append({"record_index":row["record_index"],"reason":"ODD_IDENTITY_H_STRING"});continue
                    codes=[int.from_bytes(raw[i:i+2],"big") for i in range(0,len(raw),2)]
                    values=[mapping.get(code) for code in codes]
                    observed+=len(codes);mapped+=sum(v is not None for v in values)
                    char_budget+=sum(len(v) for v in values if v is not None)
                    if observed>150000 or char_budget>300000:raise ValueError("Declared map result budget")
                    rows.append({"record_index":row["record_index"],"scope":row["scope"],
                                 "operation_index":row["operation_index"],"operator":row["operator"],
                                 "font_id":fid,"operand_path":[j,k],"declared_unicode_values":values})
        return {"status":"DECLARED_SOURCE_MAP_REVIEW_ONLY","use":"SOURCE_REVIEW_ONLY",
                "identity_h_codes":observed,"mapped_codes":mapped,"unsupported_text_show_count":unsupported,
                "holds":holds,"rows":rows}
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return {"status":"HOLD","reason":"DECLARED_SOURCE_MAP_UNAVAILABLE","use":"SOURCE_REVIEW_ONLY"}


def embedded_cmap_candidates(review):
    """Expose missing-ToUnicode font candidates without changing source text.
    Unmapped/ambiguous codes stay explicit, and a missing CIDToGIDMap never
    establishes identity. The original encoded operand and font digest survive.
    """
    if review.get("status") not in ("AUTHORED_TEXT_SOURCE_CAPTURED","PARTIAL_SOURCE_HOLD"):
        return {"status":"HOLD","reason":"VERIFIED_OPERANDS_REQUIRED","use":"SOURCE_REVIEW_ONLY"}
    fonts={};holds=[];rows=[];count=unique=ambiguous=unmapped=0
    try:
        for r in review["records"]:
            if r["kind"]!="font" or not r.get("missing_unicode_map"):continue
            f=r.get("embedded_cmap_candidate")
            if f is None:
                holds.append({"font_id":r["font_id"],"reason":r.get("embedded_cmap_candidate_hold","NO_EMBEDDED_CMAP")});continue
            if r["font_id"] in fonts or f["basis"] not in ("EXPLICIT_IDENTITY_CID_TO_GID","MISSING_CID_TO_GID_MAP_CANDIDATE_IDENTITY_ONLY") or f["normalization"]!="NONE" or f["authority"]!="SOURCE_REVIEW_ONLY":raise ValueError("Invalid candidate font receipt")
            options={}
            for gid,opts in f["glyph_unicode_options"]:
                if type(gid) is not int or not 0<gid<65536 or gid in options or not isinstance(opts,list) or not opts or any(not isinstance(t,str) or len(t)!=1 for t in opts) or opts!=sorted(set(opts)):raise ValueError("Invalid candidate glyph map")
                options[gid]=opts
            fonts[r["font_id"]]=(f,options)
        for r in review["records"]:
            if r["kind"]!="text_show":continue
            fid=(r.get("font") or {}).get("font_id")
            if fid not in fonts:continue
            f,options=fonts[fid]
            for j,a in enumerate(r["operands"]):
                seq=a["value"] if a["kind"]=="array" else [a]
                for k,t in enumerate(seq):
                    if t["kind"]!="encoded_string":continue
                    raw=bytes.fromhex(t["hex"])
                    if len(raw)%2:
                        holds.append({"record_index":r["record_index"],"reason":"ODD_IDENTITY_H_STRING"});continue
                    codes=[int.from_bytes(raw[i:i+2],"big") for i in range(0,len(raw),2)]
                    choices=[options.get(code,[]) for code in codes]
                    count+=len(codes);unique+=sum(len(q)==1 for q in choices);ambiguous+=sum(len(q)>1 for q in choices);unmapped+=sum(not q for q in choices)
                    if count>150000 or len(rows)>=4000:raise ValueError("Candidate result budget")
                    rows.append({"record_index":r["record_index"],"scope":r["scope"],"operation_index":r["operation_index"],"operator":r["operator"],"font_id":fid,"operand_path":[j,k],"operand_hex":raw.hex(),"font_sha256":f["font_file"]["decoded_sha256"],"mapping_basis":f["basis"],"glyph_unicode_options":choices})
        return {"status":"EMBEDDED_FONT_CANDIDATE_REVIEW_ONLY","use":"SOURCE_REVIEW_ONLY","codes":count,"unique_candidate_codes":unique,"ambiguous_codes":ambiguous,"unmapped_codes":unmapped,"holds":holds,"rows":rows,"can_govern_truth":False}
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return {"status":"HOLD","reason":"EMBEDDED_FONT_CANDIDATE_UNAVAILABLE","use":"SOURCE_REVIEW_ONLY"}
