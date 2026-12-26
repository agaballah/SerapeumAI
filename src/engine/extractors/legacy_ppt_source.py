"""Bounded authored text evidence from an original binary .ppt.

MS-PPT sections 2.1.2, 2.3.1–5, 2.4.14.3–7 and 2.9 text atoms.
No LibreOffice, macro execution, OLE activation, or rendering. Physical
historical atoms remain separate from current slide-list/shape text.
"""
import hashlib,io,struct
from pathlib import Path
from src.engine.extractors.base import ExtractionResult

MAX_SOURCE=32*1024*1024
MAX_RECORDS=100_000
MAX_DEPTH=64
MAX_TEXT=8*1024*1024
MAX_ATOM=64*1024
MAX_EDITS=1024
TEXT_TYPES={4000:"TextCharsAtom",4008:"TextBytesAtom"}
HOLD="NATIVE_PPT_TEXT_REVIEW_ONLY"

def sha(raw):return hashlib.sha256(raw).hexdigest()
def u32(raw,o):return struct.unpack_from("<I",raw,o)[0]
def header(raw,o,limit):
    if o<0 or o+8>limit or limit>len(raw):raise ValueError("PPT record header outside stream")
    ver,kind,count=struct.unpack_from("<HHI",raw,o);end=o+8+count
    if end>limit:raise ValueError("PPT record length outside container")
    return ver,kind,end

def children(raw,start,end):
    while start<end:
        v,t,e=header(raw,start,end)
        yield start,v,t,e
        start=e

def current_directory(raw,cur,roots):
    v,t,e=header(cur,0,len(cur))
    if v!=0 or t!=4086 or e<28 or u32(cur,8)!=20 or u32(cur,12)!=0xe391c05f:
        raise ValueError("Unsupported or encrypted PPT Current User stream")
    offset=u32(cur,16);edits=[];mapping={};docid=None
    while True:
        if len(edits)>=MAX_EDITS or offset not in roots:raise ValueError("PPT edit chain unavailable or over budget")
        v,t,e=header(raw,offset,len(raw))
        if v!=0 or t!=4085 or e-offset!=36:raise ValueError("Unsupported/encrypted PPT UserEditAtom")
        last,loc,doc,seed=struct.unpack_from("<IIII",raw,offset+16)
        if not 0<=last<offset or not last<loc<offset or loc not in roots or doc!=1 or seed>MAX_RECORDS:
            raise ValueError("PPT persist directory pointer invalid")
        if docid is None:docid=doc
        dv,dt,de=header(raw,loc,len(raw))
        if dv!=0 or dt!=6002 or de>offset:raise ValueError("PPT persist directory identity invalid")
        seen=set();i=loc+8
        while i<de:
            if i+4>de:raise ValueError("PPT persist entry truncated")
            x=u32(raw,i);i+=4;pid=x&0xfffff;n=x>>20
            if not pid or not n or i+4*n>de or pid+n-1>seed:raise ValueError("PPT persist ID/count invalid")
            for k in range(n):
                pos=u32(raw,i);i+=4;ident=pid+k
                if ident in seen or pos not in roots or not last<=pos<loc:raise ValueError("PPT persist object pointer invalid")
                seen.add(ident);mapping.setdefault(ident,pos)
        edits.append(offset)
        if last==0:break
        offset=last
    if docid not in mapping or roots[mapping[docid]][1]!=1000:raise ValueError("PPT current DocumentContainer missing")
    if len(set(mapping.values()))!=len(mapping):raise ValueError("PPT duplicate persist root")
    return mapping,edits,mapping[docid]

def slide_inventory(raw,doc,mapping,roots):
    ver,t,end=header(raw,doc,len(raw))
    if ver&15!=15:raise ValueError("PPT document container malformed")
    groups={0:[],1:[],2:[]};lists={};root_roles={}
    for off,v,kind,e in children(raw,doc+8,end):
        if kind!=4080:continue
        inst=v>>4
        if v&15!=15 or inst not in groups or inst in lists:raise ValueError("PPT ambiguous SlideListWithText")
        lists[inst]=off
        for item,iv,it,ie in children(raw,off+8,e):
            if it!=1011:continue
            if iv!=0 or ie-item!=28:raise ValueError("PPT slide persist atom malformed")
            pid=u32(raw,item+8);slide_id=u32(raw,item+20)
            if pid not in mapping:raise ValueError("PPT referenced slide persist object missing")
            pos=mapping[pid];typ=roots[pos][1]
            if typ not in ({1006} if inst==0 else {1016,1006} if inst==1 else {1008}):raise ValueError("PPT referenced slide object type differs")
            if pos in root_roles:raise ValueError("PPT duplicate active slide reference")
            ordinal=len(groups[inst])+1
            item_data={"persist_id":pid,"slide_id":slide_id,"root_offset":pos,"ordinal":ordinal,"list_offset":off,"reference_offset":item}
            groups[inst].append(item_data);root_roles[pos]=(inst,item_data)
    return groups,lists,root_roles

def read_ppt(path,expected_sha):
    from xlrd.compdoc import CompDoc
    p=Path(path)
    if not 0<p.stat().st_size<=MAX_SOURCE:raise ValueError("PPT source byte budget")
    file=p.read_bytes()
    if len(file)>MAX_SOURCE or sha(file)!=expected_sha:raise ValueError("PPT original source identity differs")
    c=CompDoc(file,logfile=io.StringIO())
    raw=c.get_named_stream("PowerPoint Document");cur=c.get_named_stream("Current User")
    if not raw or not cur or len(raw)>MAX_SOURCE or len(cur)>4096:raise ValueError("PPT required CFB streams unavailable")
    stream_sha=sha(raw)
    roots={o:(v,t,e) for o,v,t,e in children(raw,0,len(raw))}
    if len(roots)>MAX_RECORDS:raise ValueError("PPT top-level record budget")
    mapping,edits,doc=current_directory(raw,cur,roots)
    groups,lists,roles=slide_inventory(raw,doc,mapping,roots)
    list_offsets={off:inst for inst,off in lists.items()}
    mapped=set(mapping.values());atoms=[];count=0;payload_bytes=0
    def walk(start,end,root,depth,path_ids,slide=None):
        nonlocal count,payload_bytes
        if depth>MAX_DEPTH:raise ValueError("PPT container nesting budget")
        active_header=None
        list_inst=list_offsets.get(start-8) if root==doc else None
        for off,v,kind,e in children(raw,start,end):
            count+=1
            if count>MAX_RECORDS:raise ValueError("PPT record budget")
            if kind==1011 and list_inst is not None:
                active_header=None
                slide=next((x for x in groups[list_inst] if x["reference_offset"]==off),None)
            elif kind==3999:
                active_header=off if e-off==12 and v&15==0 and v>>4<=5 else None
            elif kind in TEXT_TYPES:
                length=e-off-8;payload_bytes+=length
                if length>MAX_ATOM or payload_bytes>MAX_TEXT:raise ValueError("PPT literal text exceeds budget")
                payload=raw[off+8:e];literal=None;status=HOLD
                try:
                    if v!=0:raise ValueError("PPT text atom header differs")
                    literal=payload.decode("utf-16le" if kind==4000 else "latin1","strict")
                    if "\x00" in literal:raise ValueError("PPT text contains NUL")
                except (UnicodeError,ValueError):literal=None;status="PPT_TEXT_ENCODING_HOLD"
                if root==doc:
                    role="CURRENT_DOCUMENT_SLIDE_LIST" if list_inst==0 and slide is not None else "CURRENT_DOCUMENT_OTHER"
                    binding=slide if role=="CURRENT_DOCUMENT_SLIDE_LIST" else None
                elif root in roles:
                    inst,binding=roles[root];role={0:"CURRENT_SLIDE",1:"CURRENT_MASTER",2:"CURRENT_NOTES"}[inst]
                elif root in mapped:role="OTHER_CURRENT_PERSIST";binding=None
                else:role="HISTORICAL_OR_UNREFERENCED";binding=None
                atoms.append({"source_sha256":expected_sha,"stream_sha256":stream_sha,"offset":off,"payload_offset":off+8,
                    "byte_count":length,"record_type":kind,"record_name":TEXT_TYPES[kind],"raw_hex":payload.hex(),"raw_sha256":sha(payload),
                    "literal":literal,"status":status,"root_offset":root,"root_type":roots[root][1],"container_offsets":path_ids,
                    "text_header_offset":active_header,"role":role,"slide_ordinal":binding["ordinal"] if binding and role in ("CURRENT_SLIDE","CURRENT_DOCUMENT_SLIDE_LIST") else None,
                    "persist_id":binding["persist_id"] if binding else None,"can_govern_project_fact":False})
            elif v&15==15 or kind==0xf00d:
                walk(off+8,e,root,depth+1,[*path_ids,off],slide)
    for root,(v,t,end) in roots.items():
        if v&15==15 or t==0xf00d:walk(root+8,end,root,1,[root])
    return {"source_sha256":expected_sha,"stream_sha256":stream_sha,"stream_bytes":len(raw),"edit_offsets":edits,"document_offset":doc,
            "current_persist_offsets":{str(k):v for k,v in sorted(mapping.items())},
            "slides":groups[0],"masters":groups[1],"notes":groups[2],"physical_text_atoms":atoms,"record_count":count}

def needs_native_ppt_backfill(info):
    """Only previously unavailable conversion holds, never current/converted results."""
    return (isinstance(info,dict) and info.get("legacy_conversion_pending") is True
            and not info.get("legacy_ppt_source") and not info.get("converted_sha256"))


def extract_legacy_ppt(path,context):
    try:
        receipt=read_ppt(path,context["source_sha256"])
        records=[];atoms=receipt.pop("physical_text_atoms")
        for i,row in enumerate(atoms):
            records.append({"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":i,
                "native_or_derivative_id":f"ppt:text:{row['offset']}","record_type":"legacy_ppt_text_atom","raw":row,"derivative_sha256":context["source_sha256"]}})
        for slide in receipt["slides"]:
            ordinal=slide["ordinal"];selected=[r for r in atoms if r["slide_ordinal"]==ordinal and r["literal"] is not None and r["text_header_offset"] is not None]
            # Keep each authored occurrence in source order, no inferred
            # reading order, layout, merged cells, master or notes duplication.
            text="\n".join(r["literal"].replace("\r","\n") for r in selected)
            records.append({"type":"pdf_page","data":{"page_no":ordinal,"text_content":text,
                "metadata":{"source_type":"legacy_office_unverified","location_kind":"native_ppt_slide_text","location":f"Original PPT slide {ordinal}, authored text atoms (not rendered order)",
                    "evidence_quality":HOLD,"source_sha256":context["source_sha256"],"native_slide":slide,"atom_offsets":[r["offset"] for r in selected],"can_govern_project_fact":False}}})
        receipt["atom_count"]=len(atoms);receipt["active_slide_count"]=len(receipt["slides"])
        receipt["encoding_holds"]=sum(r["literal"] is None for r in atoms)
        receipt["orphan_text_headers"]=sum(r["text_header_offset"] is None for r in atoms)
        return ExtractionResult(records=records,metadata={"partial":True,"legacy_conversion_pending":False,"legacy_conversion_status":"HOLD_NATIVE_ONLY",
            "legacy_ppt_source":receipt,"page_count":len(receipt["slides"]),"coverage_holds":["Original binary PPT literal text atoms retained; physical rendering, embedded objects, charts, tables, master/notes applicability and reading order not established. No converter or macro execution."]},
            diagnostics=["Native PPT text atom and slide persist inventory retained; review only"])
    except (ValueError,OSError,ImportError,struct.error,UnicodeError) as exc:
        return ExtractionResult(success=False,diagnostics=["Original binary PPT source held: "+str(exc)])
