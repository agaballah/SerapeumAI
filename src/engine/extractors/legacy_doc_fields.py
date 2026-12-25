"""Bounded MS-DOC date/time field cache evidence from the ORIGINAL CFB streams.

Uses the existing xlrd CFB reader, no field execution or Office conversion.
MS-DOC FIB, Clx/PlcPcd, Plcfld and Fld: source character positions and byte
ranges. A cached field result is historical display, not a current date or
certified project requirement.
"""
import hashlib
import io
import re
import struct
from pathlib import Path

MAX_SOURCE=32*1024*1024
MAX_CP=2_000_000
MAX_PIECES=20_000
MAX_FIELD_MARKERS=100_000
MAX_DATE_FIELDS=2_000
MAX_FIELD_CP=4096
MAX_HEADER_STORIES=6000
MAX_HEADER_CP=250_000
FIELD_NAMES={21:"CREATEDATE",22:"SAVEDATE",23:"PRINTDATE",31:"DATE",32:"TIME"}
STORIES=(("main",3,16),("footnote",4,18),("header",5,17),
         ("comment",7,19),("endnote",8,48),("textbox",9,57),("header_textbox",10,59))
ODT_TYPES={"DATE":"date","TIME":"time","CREATEDATE":"creation-date",
           "SAVEDATE":"modification-date","PRINTDATE":"print-date"}
def sha(b):return hashlib.sha256(b).hexdigest()
def u16(b,o):return struct.unpack_from("<H",b,o)[0]
def u32(b,o):return struct.unpack_from("<I",b,o)[0]
def part(b,start,size):
    if start<0 or size<0 or start+size>len(b):raise ValueError("MS-DOC stream range outside bounds")
    return b[start:start+size]
def _compressed(raw):
    # MS-DOC FcCompressed maps special 0x80..0x9f values; all other
    # byte values preserve their corresponding Unicode code unit.
    return "".join(bytes((x,)).decode("cp1252",errors="replace") if 0x80<=x<=0x9f and x not in (0x81,0x8d,0x8f,0x90,0x9d) else chr(x) for x in raw)
def _units(text):
    raw=text.encode("utf-16le",errors="surrogatepass")
    return "".join(chr(v[0]) for v in struct.iter_unpack("<H",raw))
def _display(units):
    return "".join(units).encode("utf-16le",errors="surrogatepass").decode("utf-16le",errors="strict")

# MS-DOC sections 2.3.3 and 2.8.22. PlcfHdd is indexed by story,
# not physical page. Its final CP is undefined and is never dereferenced.
HEADER_SLOTS=("even_header","odd_header","even_footer","odd_footer","first_header","first_footer")
SEPARATOR_SLOTS=("footnote_separator","footnote_continuation_separator","footnote_continuation_notice",
                 "endnote_separator","endnote_continuation_separator","endnote_continuation_notice")

def _header_stories(text,base,count,fc,plc,spans):
    if not count and not plc:
        return []
    if not count or count>MAX_HEADER_CP or len(plc)<32 or len(plc)%4:
        raise ValueError("MS-DOC header story inventory unavailable or over budget")
    pos=struct.unpack("<"+str(len(plc)//4)+"I",plc)[:-1]
    if len(pos)-1>MAX_HEADER_STORIES or (len(pos)-1-6)%6 or pos[0]!=0 or pos[-1]!=count-1 or any(b<a for a,b in zip(pos,pos[1:])):
        raise ValueError("MS-DOC invalid PlcfHdd story boundaries")
    result=[]
    for i,(a,b) in enumerate(zip(pos,pos[1:])):
        raw=text[base+a:base+b]
        if raw and raw[-1]!="\r":
            raise ValueError("MS-DOC header story guard missing")
        content=raw[:-1] if raw else ""
        slot=SEPARATOR_SLOTS[i] if i<6 else HEADER_SLOTS[(i-6)%6]
        # Keep raw field/control sequences as original evidence. Never expose
        # field instructions, dynamic caches, table marks, or embedded objects
        # as ordinary text. Simple literal paragraphs remain review-only.
        plain=not any(ord(ch)<32 and ch not in "\r\n\t" for ch in content)
        display=_display(content)
        result.append({"status":"NATIVE_DOC_HEADER_STORY_REVIEW_ONLY","slot":slot,
                       "section_ordinal":None if i<6 else (i-6)//6+1,"story_index":i,
                       "story_cp_start":a,"story_cp_end":b,"global_cp_start":base+a,
                       "global_cp_end":base+b,"plcfhdd_table_offset":fc+4*i,
                       "plcfhdd_boundary_bytes_hex":plc[4*i:4*i+8].hex(),
                       "source_spans":spans(base+a,base+b),"raw_content":display,
                       "guard_paragraph_present":bool(raw),"simple_literal":plain,
                       "text_review":display.replace("\r","\n") if plain else None,
                       "physical_page_assignment":"NOT_INFERRED","can_govern_project_fact":False})
    return result


def source_fields(path,expected_sha):
    """Return source receipts or raise an explicit hold. No converter required."""
    from xlrd.compdoc import CompDoc
    p=Path(path)
    if not 0<p.stat().st_size<=MAX_SOURCE:raise ValueError("MS-DOC source byte budget")
    raw=p.read_bytes()
    if len(raw)>MAX_SOURCE or sha(raw)!=expected_sha:raise ValueError("MS-DOC original identity mismatch")
    c=CompDoc(raw,logfile=io.StringIO())
    w=c.get_named_stream("WordDocument")
    if w is None or len(w)<32 or u16(w,0)!=0xa5ec:raise ValueError("MS-DOC WordDocument FIB not found")
    fib=u16(w,2);flags=u16(w,10)
    if fib not in (0xc1,0xd9,0x101,0x10c,0x112) or flags&(0x100|0x8000):
        raise ValueError("Unsupported/encrypted MS-DOC FIB")
    table_name="1Table" if flags&0x200 else "0Table"
    t=c.get_named_stream(table_name)
    if not t:raise ValueError("MS-DOC selected Table stream missing")
    csw=u16(w,32);cw=34+2*csw;cslw=u16(w,cw);lw=cw+2
    if csw!=14 or cslw!=22:raise ValueError("Unsupported MS-DOC variable FIB layout")
    cbmac=u32(w,lw)
    if not 0<cbmac<=len(w):raise ValueError("MS-DOC meaningful WordDocument bound")
    fcbase=lw+4*cslw;nf=u16(w,fcbase);fcbase+=2
    if nf<93 or fcbase+nf*8>len(w):raise ValueError("Truncated MS-DOC FIB offsets")
    def fib_range(idx):
        fc,n=struct.unpack_from("<II",w,fcbase+8*idx)
        return fc,part(t,fc,n) if n else b""
    fcclx,clx=fib_range(33);i=0
    while i<len(clx) and clx[i]==1:
        n=u16(clx,i+1);i+=3+n
    if i+5>len(clx) or clx[i]!=2:raise ValueError("MS-DOC Clx piece table missing")
    n=u32(clx,i+1);pcd=part(clx,i+5,n)
    if i+5+n!=len(clx) or n<16 or (n-4)%12:raise ValueError("Malformed MS-DOC PlcPcd size")
    np=(n-4)//12
    if np>MAX_PIECES:raise ValueError("MS-DOC piece budget")
    cps=struct.unpack_from("<"+str(np+1)+"I",pcd)
    if cps[0]!=0 or cps[-1]>MAX_CP or any(b<=a for a,b in zip(cps,cps[1:])):raise ValueError("MS-DOC CP bounds")
    stories=[];base=0
    for story,lidx,fidx in STORIES:
        count=u32(w,lw+4*lidx)
        if count>MAX_CP:raise ValueError("MS-DOC story budget")
        stories.append((story,base,count,fidx));base+=count
    if base>MAX_CP or cps[-1] not in (base,base+1):raise ValueError("MS-DOC story/piece length mismatch")
    pieces=[];chunks=[]
    for j,(a,b) in enumerate(zip(cps,cps[1:])):
        pcd_at=4*(np+1)+8*j
        fc=u32(pcd,pcd_at+2);compressed=bool(fc&0x40000000)
        if fc&0x80000000:raise ValueError("MS-DOC invalid FcCompressed reserved bit")
        offset=fc&0x3fffffff
        if compressed:
            if offset%2:raise ValueError("MS-DOC compressed Fc alignment")
            offset//=2
        width=1 if compressed else 2
        if offset+(b-a)*width>cbmac:raise ValueError("MS-DOC text outside meaningful stream")
        data=part(w,offset,(b-a)*width)
        literal=_compressed(data) if compressed else "".join(chr(x[0]) for x in struct.iter_unpack("<H",data))
        if len(literal)!=b-a:raise ValueError("MS-DOC CP/text unit mismatch")
        chunks.append(literal);pieces.append((a,b,offset,width,fcclx+i+5+pcd_at))
    text="".join(chunks)
    def spans(a,b):
        out=[]
        for x,y,fc,width,pcd_at in pieces:
            lo,hi=max(a,x),min(b,y)
            if lo<hi:
                off=fc+(lo-x)*width;data=part(w,off,(hi-lo)*width)
                out.append({"stream":"WordDocument","cp_start":lo,"cp_end":hi,"byte_offset":off,
                            "byte_count":len(data),"bytes_hex":data.hex(),"encoding":"fc_compressed" if width==1 else "utf-16le",
                            "pcd_table_offset":pcd_at})
        if sum(z["cp_end"]-z["cp_start"] for z in out)!=b-a:raise ValueError("MS-DOC source span gap")
        return out
    results=[];holds=[];markers=0
    header_status="NATIVE_DOC_HEADER_STORY_REVIEW_ONLY";header_rows=[]
    try:
        _,hbase,hcount,_=next(story for story in stories if story[0]=="header")
        hfc,hplc=fib_range(11)
        header_rows=_header_stories(text,hbase,hcount,hfc,hplc,spans)
    except (ValueError,UnicodeError,struct.error) as exc:
        header_status="HOLD"
        holds.append({"story":"header","reason":str(exc)})
    for story,base,count,idx in stories:
        pfc,plc=fib_range(idx)
        if not plc:continue
        if len(plc)<4 or (len(plc)-4)%6:raise ValueError("Malformed MS-DOC Plcfld")
        m=(len(plc)-4)//6;markers+=m
        if markers>MAX_FIELD_MARKERS:raise ValueError("MS-DOC field marker budget")
        pos=struct.unpack_from("<"+str(m+1)+"I",plc)
        if any(b<=a for a,b in zip(pos,pos[1:])) or any(x>=count for x in pos[:-1]):
            raise ValueError("MS-DOC field CP outside story")
        stack=[];fld_at=4*(m+1)
        for j,x in enumerate(pos[:-1]):
            mark=plc[fld_at+2*j]&31;flag=plc[fld_at+2*j+1];cp=base+x
            if mark not in (19,20,21) or ord(text[cp])!=mark:raise ValueError("MS-DOC field marker/text mismatch")
            loc={"story_cp":x,"global_cp":cp,"plcfld_table_offset":pfc+fld_at+2*j,"fld_bytes_hex":plc[fld_at+2*j:fld_at+2*j+2].hex()}
            if mark==19:
                if stack:stack[-1]["nested"]=True
                stack.append({"begin":loc,"type":flag,"separator":None,"nested":False})
                if len(stack)>128:raise ValueError("MS-DOC field nesting budget")
            elif mark==20:
                if not stack or stack[-1]["separator"] is not None:raise ValueError("MS-DOC field separator mismatch")
                stack[-1]["separator"]=loc
            else:
                if not stack:raise ValueError("MS-DOC field end mismatch")
                f=stack.pop();typ=FIELD_NAMES.get(f["type"])
                if not typ:continue
                a=f["begin"]["global_cp"];sep=f["separator"]["global_cp"] if f["separator"] else None
                if cp-a>MAX_FIELD_CP:
                    holds.append({"story":story,"begin_cp":a,"reason":"Date/time field exceeds per-field source budget"});continue
                instruction=_display(text[a+1:sep if sep is not None else cp])
                cmd=re.match(r"\s*([A-Za-z]+)\b",instruction);consistent=bool(cmd and cmd.group(1).upper()==typ)
                cached=_display(text[sep+1:cp]) if sep is not None else None
                previous=text.rfind("\r",base,a)
                prefix_start=previous+1 if previous>=base else base
                end_para=text.find("\r",cp+1,base+count);end_para=end_para if end_para!=-1 else base+count
                bounded_context=(a-prefix_start)+(end_para-cp-1)<=1024
                prefix=text[prefix_start:a] if bounded_context else "";suffix=text[cp+1:end_para] if bounded_context else ""
                simple=bounded_context and not f["nested"] and not stack and consistent and cached is not None and not any(ord(ch)<32 and ch not in "\t" for ch in prefix+suffix+cached)
                results.append({"use":"NATIVE_DOC_FIELD_CACHE_REVIEW_ONLY","story":story,"field_type":typ,
                    "field_type_code":f["type"],"instruction":instruction,"cached_display":cached,
                    "instruction_consistent":consistent,"nested":f["nested"] or bool(stack),
                    "begin":f["begin"],"separator":f["separator"],"end":loc,
                    "instruction_spans":spans(a+1,sep if sep is not None else cp),
                    "cached_spans":spans(sep+1,cp) if sep is not None else [],
                    "simple_paragraph_without_field":_display(prefix+suffix) if simple else None,
                    "can_govern_date":False})
                if len(results)>MAX_DATE_FIELDS:raise ValueError("MS-DOC date/time field budget")
        if stack:raise ValueError("Unclosed MS-DOC field stack")
    return {"status":"NATIVE_DOC_FIELD_CACHE_REVIEW_ONLY","source_sha256":expected_sha,"fib_version":fib,
            "table_stream":table_name,"table_sha256":sha(t),"word_document_sha256":sha(w),
            "field_marker_count":markers,"piece_count":np,"holds":holds,"fields":results,
            "header_story_status":header_status,"header_stories":header_rows}

def append_source_fields(result,original_path,context,*,isolated=False):
    """Persist historical cache separately, and recover omitted main text only
    where one quarantined converted field matches one simple source paragraph."""
    try:
        if isolated:
            from src.infra.services.document_reader_process import execute_document_review
            receipt,_,_=execute_document_review(original_path,context["source_sha256"],{"kind":"doc_fields"},suffix=".doc")
            result.metadata["native_doc_source_boundary"]="SHARED_DOCUMENT_WORKER"
        else:
            receipt=source_fields(original_path,context["source_sha256"])
    except (ValueError,TypeError,KeyError,IndexError,struct.error,UnicodeError,ImportError,OSError,AssertionError) as exc:
        result.metadata["native_doc_field_status"]="HOLD"
        result.metadata.setdefault("coverage_holds",[]).append("Original DOC field cache unavailable: "+str(exc)[:160])
        return
    except Exception as exc:
        result.metadata["native_doc_field_status"]="HOLD"
        result.metadata.setdefault("coverage_holds",[]).append("Original DOC field cache unavailable: "+type(exc).__name__)
        return
    norm=lambda s:" ".join(s.split())
    summary={k:v for k,v in receipt.items() if k not in ("fields","header_stories")}
    substituted=0;used=set()
    for i,row in enumerate(receipt["fields"]):
        cache=row["cached_display"]
        identity=row["story"]+":"+str(row["begin"]["story_cp"])
        row.update({**{k:summary[k] for k in ("source_sha256","table_stream","table_sha256","word_document_sha256")},
                    "native_identity":identity,"recovered_in_text_view":False})
        if row["story"]=="main" and row["simple_paragraph_without_field"] is not None and cache and norm(cache):
            matches=[]
            for j,rec in enumerate(result.records):
                if rec["type"]!="pdf_page" or j in used:continue
                data=rec["data"];meta=data.get("metadata") or {}
                fields=meta.get("converted_dynamic_field_observations",[])
                if len(fields)==1 and fields[0]["field"]==ODT_TYPES.get(row["field_type"]) and norm(data["text_content"])==norm(row["simple_paragraph_without_field"]):
                    matches.append(j)
            # Strong uniqueness in both original and derivative, no order-based guessing.
            source_candidates=[r for r in receipt["fields"] if r["story"]=="main" and r["field_type"]==row["field_type"] and r["simple_paragraph_without_field"] is not None and norm(r["simple_paragraph_without_field"])==norm(row["simple_paragraph_without_field"])]
            if len(matches)==1 and len(source_candidates)==1:
                j=matches[0];used.add(j);row["recovered_in_text_view"]=True;substituted+=1
                # Separate native-source record; never replace the derivative observation.
                page_no=1+max((r["data"]["page_no"] for r in result.records if r["type"]=="pdf_page"),default=0)
                result.records.append({"type":"pdf_page","data":{"page_no":page_no,"text_content":cache,
                    "metadata":{"source_type":"legacy_office_unverified","location_kind":"native_field_cache",
                        "location":f"Original DOC {identity}, saved field result (not current date)",
                        "evidence_quality":"NATIVE_DOC_FIELD_CACHE_REVIEW_ONLY","source_sha256":receipt["source_sha256"],
                        "native_field_identity":identity,"can_govern_date":False}},
                    "provenance":{"source":"ms-doc-native-field-cache","location":identity}})
        result.records.append({"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":i,
            "native_or_derivative_id":identity,"record_type":"legacy_doc_field_cache","raw":row,
            "derivative_sha256":receipt["source_sha256"]}})
    # Append literal source headers and footers even if the optional
    # converter is unavailable. Preserve converter output and date caches.
    header_rows=receipt.get("header_stories",[])
    header_text_count=0
    page_no=max((r["data"]["page_no"] for r in result.records if r["type"]=="pdf_page"),default=0)
    for j,row in enumerate(header_rows):
        identity="header_story:"+str(row["story_index"])
        payload={**row,**{k:summary[k] for k in ("source_sha256","table_stream","table_sha256","word_document_sha256")},
                 "native_identity":identity}
        result.records.append({"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":len(receipt["fields"])+j,
            "native_or_derivative_id":identity,"record_type":"legacy_doc_header_story","raw":payload,
            "derivative_sha256":receipt["source_sha256"]}})
        value=row["text_review"]
        if row["section_ordinal"] is not None and value and value.strip():
            page_no+=1;header_text_count+=1
            label=f"Original DOC section {row['section_ordinal']} {row['slot']} (source story {row['story_index']})"
            result.records.append({"type":"pdf_page","data":{"page_no":page_no,"text_content":value,
                "metadata":{"source_type":"legacy_office_unverified","location_kind":"native_doc_header_story",
                    "location":label,"evidence_quality":"NATIVE_DOC_HEADER_STORY_REVIEW_ONLY",
                    "source_sha256":receipt["source_sha256"],"native_header_story_identity":identity,
                    "physical_page_assignment":"NOT_INFERRED","can_govern_project_fact":False}},
                "provenance":{"source":"ms-doc-native-header-story","location":identity}})
    result.metadata.update({"native_doc_header_story_status":receipt.get("header_story_status","NOT_MEASURED"),
                            "native_doc_header_story_count":len(header_rows),"native_doc_header_text_count":header_text_count})
    if receipt.get("header_story_status")=="HOLD" or any(not row["simple_literal"] for row in header_rows if row["section_ordinal"] is not None):
        result.metadata.setdefault("coverage_holds",[]).append("Original DOC header/footer contains unresolved structure or control fields; raw story preserved where available.")
    if substituted or header_text_count:
        result.metadata["logical_record_count"]=sum(r["type"]=="pdf_page" for r in result.records)
        result.metadata["char_count"]=sum(len(r["data"]["text_content"]) for r in result.records if r["type"]=="pdf_page")
    result.metadata.update({"native_doc_field_status":receipt["status"],"native_doc_field_count":len(receipt["fields"]),
        "native_doc_field_text_recovered_count":substituted,"native_doc_field_summary":summary})
    result.metadata.setdefault("coverage_holds",[]).append("Original DOC date/time field caches are historical saved display; regenerated values and surrounding conversion remain unverified.")
