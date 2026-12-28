"""Bounded original PDF text-show operands: authored bytes, not decoded meaning.

Keep the original strings, font/resource receipts and text/graphics state
separate from PDFium's normalized positioned Unicode. Never execute content,
resolve a hyperlink, or pretend a malformed/unsupported stream is complete.
"""
from __future__ import annotations
import hashlib
import json
import base64
import re
import zlib
import math
from pypdf.errors import PdfReadError
from pypdf.generic import (ArrayObject, ByteStringObject, ContentStream,
    DecodedStreamObject, DictionaryObject, FloatObject, IndirectObject,
    NameObject, NullObject, NumberObject, StreamObject, TextStringObject)
from src.engine.extractors.pdfium_vector_evidence import canonical,digest

SCHEMA="pdf-authored-text-operands/v1"
RECORD_TYPE="pdf_authored_text_operand_chunk"
MAX_STREAM_ENCODED=1024*1024
MAX_STREAM_DECODED=2*1024*1024
MAX_PAGE_DECODED=4*1024*1024
MAX_COMBINED_STREAM=1024*1024
MAX_PAGE_OPS=100000
MAX_PAGE_ROWS=60000
MAX_DEPTH=12
MAX_PAGE_BYTES=8*1024*1024
MAX_DOCUMENT_BYTES=32*1024*1024
MAX_CHUNK_BYTES=65536
MAX_CHUNK_ROWS=128
MAX_STRING_BYTES=16000
CLIP_PATH_OPS={b"m",b"l",b"c",b"v",b"y",b"h",b"re"}
PATH_END_OPS={b"S",b"s",b"f",b"F",b"f*",b"B",b"B*",b"b",b"b*",b"n"}
MAX_CLIP_PATH_OPS=2048
MAX_CLIP_EVIDENCE_ROWS=2048
MAX_CLIP_EVIDENCE_BYTES=512*1024
MAX_TABLE_MARK_ROWS=4096
MAX_TABLE_SHOW_LOCATIONS=16000
MAX_TABLE_MARK_BYTES=1024*1024
MAX_OCG_MARK_ROWS=8192
MAX_OCG_PAINT_LOCATIONS=30000
MAX_OCG_EVIDENCE_BYTES=2*1024*1024
OCG_PAINT_OPS={b"S",b"s",b"f",b"F",b"f*",b"B",b"B*",b"b",b"b*",b"Tj",b"TJ",b"'",b'"',b"Do",b"sh",b"INLINE IMAGE"}
TEXT_SHOW={b"Tj",b"TJ",b"'",b'"'}
STATE_OPS={b"q",b"Q",b"cm",b"BT",b"ET",b"Tf",b"Tm",b"Td",b"TD",b"T*",b"Tc",b"Tw",b"Tz",b"TL",b"Tr",b"Ts"}

class SourceHold(ValueError):
    pass

def _sha(data):return hashlib.sha256(data).hexdigest()

def _ref(obj):
    r=obj if isinstance(obj,IndirectObject) else getattr(obj,"indirect_reference",None)
    return [int(r.idnum),int(r.generation)] if r is not None else None

def _obj(obj):return obj.get_object() if isinstance(obj,IndirectObject) else obj

def _raw(d,key):
    return d.raw_get(key) if key in d else None

def _decode_stream(source):
    """Only plain or single Flate stream, bounded before inflate/parse."""
    stream=_obj(source)
    if not isinstance(stream,StreamObject):raise SourceHold("SOURCE_NOT_STREAM")
    raw=getattr(stream,"_data",None)
    if not isinstance(raw,bytes) or len(raw)>MAX_STREAM_ENCODED:raise SourceHold("SOURCE_ENCODED_STREAM_BUDGET")
    f=_obj(_raw(stream,"/Filter"));params=_obj(_raw(stream,"/DecodeParms"))
    filters=list(f) if isinstance(f,ArrayObject) else ([] if f is None or isinstance(f,NullObject) else [f])
    if len(filters)>2:raise SourceHold("SOURCE_FILTER_CHAIN_UNSUPPORTED")
    parameters=list(params) if isinstance(params,ArrayObject) else [params]*len(filters)
    if len(parameters)!=len(filters):raise SourceHold("SOURCE_DECODE_PARAMS_UNSUPPORTED")
    data=raw;kinds=[]
    for f,params in zip(filters,parameters):
        f=_obj(f);params=_obj(params)
        if params is not None and not isinstance(params,NullObject):
            if not isinstance(params,DictionaryObject) or any(k!="/Predictor" for k in params) or int(params.get("/Predictor",1))!=1:
                raise SourceHold("SOURCE_DECODE_PARAMS_UNSUPPORTED")
        if str(f) in ("/FlateDecode","/Fl"):
            dec=zlib.decompressobj()
            data=dec.decompress(data,MAX_STREAM_DECODED+1)
            if len(data)>MAX_STREAM_DECODED or not dec.eof or dec.unused_data or dec.unconsumed_tail:
                raise SourceHold("SOURCE_FLATE_BUDGET_OR_INTEGRITY")
            kinds.append("FlateDecode")
        elif str(f) in ("/ASCII85Decode","/A85"):
            clean=re.sub(rb"[\x00\x09\x0a\x0c\x0d\x20]",b"",data)
            if not clean.endswith(b"~>"):raise SourceHold("SOURCE_ASCII85_TERMINATOR")
            if not clean.startswith(b"<~"):clean=b"<~"+clean
            if clean.count(b"z")*4+(len(clean)-clean.count(b"z"))*4//5>MAX_STREAM_DECODED:
                raise SourceHold("SOURCE_ASCII85_BUDGET")
            data=base64.a85decode(clean,adobe=True);kinds.append("ASCII85Decode")
        elif str(f) in ("/ASCIIHexDecode","/AHx"):
            clean=re.sub(rb"[\x00\x09\x0a\x0c\x0d\x20]",b"",data)
            if not clean.endswith(b">"):raise SourceHold("SOURCE_ASCIIHEX_TERMINATOR")
            clean=clean[:-1]
            if len(clean)%2:clean+=b"0"
            data=bytes.fromhex(clean.decode("ascii"));kinds.append("ASCIIHexDecode")
        else:raise SourceHold("SOURCE_FILTER_UNSUPPORTED:"+str(f)[:60])
        if len(data)>MAX_STREAM_DECODED:raise SourceHold("SOURCE_DECODED_STREAM_BUDGET")
    kind="+".join(kinds) if kinds else "NONE"
    return data,{"object":_ref(source),"filter":kind,"encoded_sha256":_sha(raw),"encoded_bytes":len(raw),"decoded_sha256":_sha(data),"decoded_bytes":len(data)}

def _arg(v):
    v=_obj(v)
    if isinstance(v,NameObject):return {"kind":"name","value":str(v)}
    if isinstance(v,(TextStringObject,ByteStringObject)):
        b=v.original_bytes if isinstance(v,TextStringObject) else bytes(v)
        if len(b)>MAX_STRING_BYTES:raise SourceHold("SOURCE_TEXT_OPERAND_BUDGET")
        return {"kind":"encoded_string","hex":b.hex()}
    if isinstance(v,(NumberObject,FloatObject)):
        val=float(v) if isinstance(v,FloatObject) else int(v)
        if not math.isfinite(val):raise SourceHold("SOURCE_NONFINITE_NUMBER")
        return {"kind":"number","value":val}
    if isinstance(v,ArrayObject):
        if len(v)>MAX_CHUNK_ROWS*8:raise SourceHold("SOURCE_OPERAND_ARRAY_BUDGET")
        if any(isinstance(_obj(a),ArrayObject) for a in v):raise SourceHold("SOURCE_NESTED_OPERAND_ARRAY")
        return {"kind":"array","value":[_arg(a) for a in v]}
    raise SourceHold("SOURCE_OPERAND_TYPE_UNSUPPORTED")

def capture_page_operands(page,source_sha256,page_no,run_id,first_ordinal,remaining_bytes,table_marks=None,ocg_groups=None):
    manifest={"schema":SCHEMA,"source_sha256":source_sha256,"page_no":page_no,"run_id":run_id,
              "status":"HOLD","use":"SOURCE_REVIEW_ONLY","first_ordinal":first_ordinal,
              "scope":"Original encoded strings and operators, not Unicode rendering or inferred positions"}
    records=[];packet=[];used=0;packet_bytes=0;ordinal=0;op_count=0;decoded_total=0;show_count=0
    font_cache={};holds=[];candidate_font_bytes=0
    clip_rows=[];clip_holds=[];clip_bytes=0
    table_marks=table_marks or set();mark_rows=[];mark_holds=[];mark_bytes=0;mark_locations=0
    ocg_rows=[];ocg_holds=[];ocg_locations=0;ocg_bytes=0
    def add_ocg(row):
        nonlocal ocg_bytes
        size=len(canonical(row).encode("utf-8"))
        if len(ocg_rows)>=MAX_OCG_MARK_ROWS or ocg_bytes+size>MAX_OCG_EVIDENCE_BYTES:
            ocg_holds.append("OCG_MEMBERSHIP_STORAGE_BUDGET");return
        ocg_rows.append(row);ocg_bytes+=size
    budget=min(remaining_bytes,MAX_PAGE_BYTES)
    def flush():
        nonlocal packet,packet_bytes,used
        if not packet:return
        i=len(records);raw={"schema":SCHEMA,"source_sha256":source_sha256,"page_no":page_no,"chunk":i,"records":packet}
        size=len(canonical(raw).encode("utf-8"))
        if size>MAX_CHUNK_BYTES or used+size>budget:raise SourceHold("SOURCE_OPERAND_STORAGE_BUDGET")
        used+=size
        records.append({"type":"native_reader_record","data":{"run_id":run_id,"ordinal":first_ordinal+i,
            "native_or_derivative_id":f"pdf-authored-text:{page_no}:{i}","record_type":RECORD_TYPE,
            "raw":raw,"derivative_sha256":digest(raw)}})
        packet=[];packet_bytes=0
    def emit(kind,**kw):
        nonlocal ordinal,packet_bytes
        entry={"record_index":ordinal,"kind":kind,**kw}
        size=len(canonical(entry).encode("utf-8"))
        if ordinal>=MAX_PAGE_ROWS or size+512>MAX_CHUNK_BYTES:raise SourceHold("SOURCE_OPERAND_ROW_BUDGET")
        if packet and (len(packet)>=MAX_CHUNK_ROWS or packet_bytes+size+512>MAX_CHUNK_BYTES):flush()
        packet.append(entry);packet_bytes+=size+1;ordinal+=1
    def add_clip(kind,**kw):
        nonlocal clip_bytes
        entry={"kind":kind,**kw}
        size=len(canonical(entry).encode("utf-8"))
        if len(clip_rows)>=MAX_CLIP_EVIDENCE_ROWS or size+512>MAX_CHUNK_BYTES or clip_bytes+size>MAX_CLIP_EVIDENCE_BYTES:
            clip_holds.append("AUTHORED_CLIP_EVIDENCE_BUDGET")
            return
        clip_rows.append(entry);clip_bytes+=size
    def numeric(args,expected):
        if len(args)!=expected:raise SourceHold("AUTHORED_CLIP_OPERAND_COUNT")
        values=[_arg(v) for v in args]
        if any(v["kind"]!="number" for v in values):raise SourceHold("AUTHORED_CLIP_OPERAND_TYPE")
        return [float(v["value"]) for v in values]
    def decode(src):
        nonlocal decoded_total
        data,receipt=_decode_stream(src);decoded_total+=len(data)
        if decoded_total>MAX_PAGE_DECODED:raise SourceHold("SOURCE_PAGE_DECODE_BUDGET")
        return data,receipt
    def record_font(resources,name,scope):
        nonlocal candidate_font_bytes
        fonts=_obj(_raw(resources,"/Font")) if resources is not None else None
        if not isinstance(fonts,DictionaryObject) or name not in fonts:
            holds.append("FONT_RESOURCE_NOT_RESOLVED")
            return None
        original=_raw(fonts,name);f=_obj(original)
        if not isinstance(f,DictionaryObject):raise SourceHold("FONT_RESOURCE_NOT_DICTIONARY")
        ref=_ref(original);key=tuple(ref) if ref else ("direct",id(f))
        if key in font_cache:return font_cache[key]
        fid=len(font_cache);font_cache[key]=fid
        encoding=_raw(f,"/Encoding");ename=str(_obj(encoding)) if isinstance(_obj(encoding),NameObject) else None
        cmap=_raw(f,"/ToUnicode");receipt={"font_id":fid,"scope":scope,"resource":name,"object":ref,
            "subtype":str(f.get("/Subtype","")),"encoding_name":ename,"encoding_object":_ref(encoding),
            "to_unicode_object":_ref(cmap),"mapping_status":"NOT_INTERPRETED"}
        enc=_obj(encoding)
        if isinstance(enc,DictionaryObject) and not isinstance(enc,StreamObject):
            receipt["encoding_status"]="AUTHORED_DICTIONARY"
            enc_fields={}
            try:
                for k in ("/BaseEncoding","/Differences","/Type"):
                    if k in enc:enc_fields[k]=_arg(enc[k])
                if any(k not in ("/BaseEncoding","/Differences","/Type") for k in enc):
                    holds.append("FONT_ENCODING_DICTIONARY_FIELDS_HELD")
            except SourceHold:
                holds.append("FONT_ENCODING_DICTIONARY_FIELDS_HELD")
            receipt["encoding_fields"]=enc_fields
        elif ename:receipt["encoding_status"]="AUTHORED_NAME"
        elif enc is None or isinstance(enc,NullObject):receipt["encoding_status"]="NOT_DECLARED"
        else:
            receipt["encoding_status"]="SOURCE_ENCODING_HELD";holds.append("FONT_ENCODING_TYPE_HELD")
        cmap_bytes=None
        if cmap is not None:
            try:
                cmap_bytes,meta=decode(cmap);receipt["to_unicode_stream"]=meta
            except (SourceHold,zlib.error):holds.append("TOUNICODE_STREAM_HELD");receipt["mapping_status"]="SOURCE_STREAM_HELD"
        # A missing ToUnicode table is not a license to silently decode.
        # Capture the exact embedded font's Unicode cmap alternatives as
        # separate review-only metadata; never copy font bytes to output.
        if receipt["subtype"]=="/Type0" and ename=="/Identity-H" and cmap is None:
            receipt["missing_unicode_map"] = True
            holds.append("MISSING_TOUNICODE_REVIEW_REQUIRED")
            try:
                descendants=f.get("/DescendantFonts")
                if descendants is None or len(descendants)!=1:raise SourceHold("CID_DESCENDANT_UNSUPPORTED")
                cid=_obj(descendants[0])
                if cid.get("/Subtype")!="/CIDFontType2":raise SourceHold("CID_FONT_TYPE_UNSUPPORTED")
                cid_map=_raw(cid,"/CIDToGIDMap")
                if cid_map is None:
                    basis="MISSING_CID_TO_GID_MAP_CANDIDATE_IDENTITY_ONLY"
                elif isinstance(_obj(cid_map),NameObject) and str(_obj(cid_map))=="/Identity":
                    basis="EXPLICIT_IDENTITY_CID_TO_GID"
                else:raise SourceHold("CID_TO_GID_MAP_NOT_IDENTITY")
                fontdesc=_obj(_raw(cid,"/FontDescriptor"))
                if not isinstance(fontdesc,DictionaryObject):raise SourceHold("CID_FONT_DESCRIPTOR_MISSING")
                embedded=_raw(fontdesc,"/FontFile2")
                if embedded is None:raise SourceHold("EMBEDDED_TRUETYPE_MISSING")
                if candidate_font_bytes>=2*1024*1024:raise SourceHold("EMBEDDED_CMAP_PAGE_BUDGET")
                font_bytes,font_file=_decode_stream(embedded);candidate_font_bytes+=len(font_bytes)
                if candidate_font_bytes>2*1024*1024:raise SourceHold("EMBEDDED_CMAP_PAGE_BUDGET")
                from src.engine.extractors.pdf_font_mapping_evidence import _unicode_reverse_cmap
                options=_unicode_reverse_cmap(font_bytes,normalize=False,include_ambiguous=True)
                table=[[gid,chars] for gid,chars in sorted(options.items())]
                if len(table)>4096 or len(canonical(table).encode("utf-8"))>40000:raise SourceHold("EMBEDDED_CMAP_CANDIDATE_BUDGET")
                receipt["embedded_cmap_candidate"]={"basis":basis,"font_file":font_file,"glyph_unicode_options":table,"authority":"SOURCE_REVIEW_ONLY","normalization":"NONE"}
            except (SourceHold,ValueError,TypeError,KeyError,IndexError,AttributeError,OverflowError,zlib.error) as exc:
                receipt["embedded_cmap_candidate_hold"]=str(exc)[:150]
            except Exception as exc:
                # Invalid font directories may raise struct.error; a
                # candidate failure must not drop the source operand bytes.
                receipt["embedded_cmap_candidate_hold"]=type(exc).__name__
        emit("font",**receipt)
        if cmap_bytes is not None:
            for start in range(0,len(cmap_bytes),16000):
                emit("to_unicode_bytes",font_id=fid,offset=start,hex=cmap_bytes[start:start+16000].hex())
        return fid
    def walk(srcs,resources,scope,ancestors,initial_font=None,depth=0,marked_parents=(),ocg_parents=()):
        nonlocal op_count,show_count,mark_bytes,mark_locations,ocg_locations
        if depth>MAX_DEPTH:raise SourceHold("SOURCE_FORM_DEPTH")
        data=[];receipts=[]
        for src in srcs:
            b,r=decode(src);data.append(b);receipts.append(r)
        combined=b"\n".join(data)
        if len(combined)>MAX_COMBINED_STREAM:raise SourceHold("SOURCE_COMBINED_STREAM_BUDGET")
        emit("content_scope",scope=scope,streams=receipts,combined_sha256=_sha(combined))
        content=DecodedStreamObject();content.set_data(combined)
        operations=ContentStream(content,None,forced_encoding="bytes").operations
        op_count+=len(operations)
        if op_count>MAX_PAGE_OPS:raise SourceHold("SOURCE_OPERATION_BUDGET")
        font=initial_font;stack=[];path=[];clip=None;path_invalid=False
        mark_stack=[];ocg_stack=[];ocg_active=[];stream_ref=tuple(_ref(srcs[0]) or []) if scope and srcs else None
        for index,(args,op) in enumerate(operations):
            # Preserve only paths that actually establish a clipping rule.
            # Other paint occurrences remain independently captured by PDFium.
            if op in CLIP_PATH_OPS:
                if len(path)>=MAX_CLIP_PATH_OPS:
                    path_invalid=True
                elif not path_invalid:
                    expected={b"m":2,b"l":2,b"c":6,b"v":4,b"y":4,b"h":0,b"re":4}[op]
                    try:path.append({"operation_index":index,"operator":op.decode("ascii"),"values":numeric(args,expected)})
                    except (SourceHold,ValueError,TypeError,OverflowError):path_invalid=True
            elif op in (b"W",b"W*"):
                if clip is not None or args or not path or path_invalid:
                    clip_holds.append("AUTHORED_CLIP_PATH_INCOMPLETE");path_invalid=True
                clip=(index,op.decode("ascii"))
            elif op in PATH_END_OPS:
                if clip is not None:
                    if path_invalid or args:
                        clip_holds.append("AUTHORED_CLIP_PATH_INCOMPLETE")
                    else:add_clip("authored_clip",scope=scope,operation_index=clip[0],rule=clip[1],
                                  end_operation_index=index,end_operator=op.decode("ascii"),path=path.copy())
                path=[];path_invalid=False;clip=None
            # Explicit marked-content IDs bind authored cell tags to source
            # text-show occurrences, without deriving display text or a grid.
            if table_marks:
                if op in (b"BMC",b"BDC"):
                    mark=None
                    try:
                        if op==b"BDC" and len(args)==2:
                            prop=_obj(args[1])
                            if isinstance(prop,NameObject):
                                props=_obj(_raw(resources,"/Properties")) if resources is not None else None
                                prop=_obj(_raw(props,str(prop))) if isinstance(props,DictionaryObject) else None
                            if isinstance(prop,DictionaryObject) and "/MCID" in prop:
                                mcid=_obj(_raw(prop,"/MCID"))
                                if not isinstance(mcid,NumberObject) or int(mcid)<0:
                                    raise SourceHold("TABLE_MARK_MCID_INVALID")
                                if (stream_ref,int(mcid)) in table_marks:
                                    mark={"kind":"authored_table_mark","scope":scope,"operation_index":index,
                                          "mcid":int(mcid),"stream":list(stream_ref) if stream_ref else None,
                                          "tag":str(args[0]),"text_show_locations":[]}
                    except (SourceHold,ValueError,TypeError,KeyError,AttributeError,OverflowError):
                        mark_holds.append("TABLE_MARK_PROPERTY_UNAVAILABLE")
                    if len(mark_stack)>=MAX_DEPTH*8:
                        # Source text and clip observations keep their own
                        # budgets, even for malformed marked content.
                        mark_holds.append("TABLE_MARK_NESTING_BUDGET")
                        mark=None
                    mark_stack.append(mark)
                elif op==b"EMC":
                    if not mark_stack:mark_holds.append("TABLE_MARK_STACK_UNBALANCED")
                    else:
                        mark=mark_stack.pop()
                        if mark is not None:
                            mark["end_operation_index"]=index
                            size=len(canonical(mark).encode("utf-8"))
                            if (len(mark_rows)>=MAX_TABLE_MARK_ROWS or size+512>MAX_CHUNK_BYTES or
                                    mark_bytes+size>MAX_TABLE_MARK_BYTES):
                                mark_holds.append("TABLE_MARK_STORAGE_BUDGET")
                            else:mark_rows.append(mark);mark_bytes+=size
                elif op in TEXT_SHOW:
                    for mark in (*marked_parents,*mark_stack):
                        if mark is not None:
                            if mark_locations>=MAX_TABLE_SHOW_LOCATIONS:
                                mark_holds.append("TABLE_MARK_TEXT_LOCATION_BUDGET");break
                            mark["text_show_locations"].append({"scope":scope,"operation_index":index,"operator":op.decode("ascii")})
                            mark_locations+=1
            if ocg_groups is not None:
                if op in (b"BMC",b"BDC"):
                    layer=None
                    if op==b"BDC" and args and str(args[0])=="/OC":
                        try:
                            if len(args)!=2:raise SourceHold("OCG_MARK_OPERAND_INVALID")
                            from src.engine.extractors.pdf_optional_content_source import resolve_membership
                            prop=args[1];name=str(prop) if isinstance(prop,NameObject) else None
                            if name is not None:
                                props=_obj(_raw(resources,"/Properties")) if resources is not None else None
                                prop=_raw(props,name) if isinstance(props,DictionaryObject) else None
                            group=resolve_membership(prop,ocg_groups)
                            if len(ocg_stack)>=MAX_DEPTH*8:raise SourceHold("OCG_MARK_NESTING_BUDGET")
                            layer={"kind":"authored_ocg_mark","scope":scope,"operation_index":index,
                                   "property":name,"group":group,"paint_locations":[]}
                        except (SourceHold,ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
                            ocg_holds.append(str(exc)[:120])
                    ocg_stack.append(layer)
                    if layer is not None:ocg_active.append(layer)
                elif op==b"EMC":
                    if not ocg_stack:ocg_holds.append("OCG_MARK_STACK_UNBALANCED")
                    else:
                        layer=ocg_stack.pop()
                        if layer is not None:
                            ocg_active.pop()
                            layer["end_operation_index"]=index
                            # Exact source operation links, chunked independently
                            # of large native path/clip/text records.
                            locations=layer.pop("paint_locations")
                            layer["paint_count"]=len(locations)
                            add_ocg(layer)
                            for off in range(0,len(locations),128):
                                add_ocg({"kind":"authored_ocg_paint_chunk","scope":scope,"operation_index":layer["operation_index"],
                                         "offset":off,"locations":locations[off:off+128]})
                elif op in OCG_PAINT_OPS:
                    for layer in (*ocg_parents,*ocg_active):
                        if ocg_locations>=MAX_OCG_PAINT_LOCATIONS:
                            ocg_holds.append("OCG_PAINT_LOCATION_BUDGET");break
                        layer["paint_locations"].append({"scope":scope,"operation_index":index,"operator":op.decode("ascii")})
                        ocg_locations+=1
            if op==b"q":stack.append(font)
            elif op==b"Q":
                if not stack:raise SourceHold("SOURCE_GRAPHICS_STACK_UNBALANCED")
                font=stack.pop()
            elif op==b"Tf":
                if len(args)!=2 or not isinstance(args[0],NameObject):raise SourceHold("SOURCE_FONT_OPERATOR_INVALID")
                name=str(args[0]);font={"resource":name,"font_id":record_font(resources,name,scope)}
            if op in STATE_OPS or op in TEXT_SHOW:
                decoded=[_arg(v) for v in args]
                if op in TEXT_SHOW:
                    if font is None or font.get("font_id") is None:holds.append("TEXT_SHOW_FONT_NOT_RESOLVED")
                    show_count+=1
                    emit("text_show",scope=scope,operation_index=index,operator=op.decode("ascii"),font=font,operands=decoded)
                else:emit("state",scope=scope,operation_index=index,operator=op.decode("ascii"),operands=decoded)
            elif op==b"Do":
                if len(args)!=1 or not isinstance(args[0],NameObject):raise SourceHold("SOURCE_XOBJECT_OPERATOR_INVALID")
                name=str(args[0]);xs=_obj(_raw(resources,"/XObject")) if resources is not None else None
                if not isinstance(xs,DictionaryObject) or name not in xs:
                    holds.append("SOURCE_XOBJECT_RESOURCE_UNRESOLVED");continue
                xref=_raw(xs,name);x=_obj(xref);sub=str(x.get("/Subtype",""))
                if ocg_groups is not None and isinstance(x,DictionaryObject) and "/OC" in x:
                    try:
                        from src.engine.extractors.pdf_optional_content_source import resolve_membership
                        add_ocg({"kind":"authored_ocg_xobject","scope":scope,"operation_index":index,
                                 "resource":name,"object":_ref(xref),"group":resolve_membership(_raw(x,"/OC"),ocg_groups)})
                    except (SourceHold,ValueError,TypeError,KeyError,AttributeError,OverflowError) as exc:
                        ocg_holds.append(str(exc)[:120])
                if sub!="/Form":continue
                identity=tuple(_ref(xref) or ("direct",id(x)))
                if identity in ancestors:raise SourceHold("SOURCE_FORM_CYCLE")
                child=scope+[index]
                rsrc=_obj(_raw(x,"/Resources")) if "/Resources" in x else resources
                emit("form_invocation",scope=scope,operation_index=index,resource=name,object=_ref(xref),
                     matrix=[_arg(v) for v in x.get("/Matrix",[])],child_scope=child)
                try:
                    bbox=numeric(x.get("/BBox",[]),4)
                    matrix=numeric(x.get("/Matrix",[NumberObject(i) for i in (1,0,0,1,0,0)]),6)
                    add_clip("authored_form_bbox",scope=scope,operation_index=index,resource=name,bbox=bbox,matrix=matrix)
                except (SourceHold,TypeError,ValueError,OverflowError):
                    clip_holds.append("FORM_BBOX_OR_MATRIX_UNAVAILABLE")
                walk([xref],rsrc,child,ancestors|{identity},font,depth+1,(*marked_parents,*mark_stack),(*ocg_parents,*ocg_active))
        if clip is not None:clip_holds.append("AUTHORED_CLIP_NOT_TERMINATED")
        if table_marks and mark_stack:mark_holds.append("TABLE_MARK_STACK_UNBALANCED")
        if ocg_groups is not None and ocg_stack:ocg_holds.append("OCG_MARK_STACK_UNBALANCED")
        if stack:raise SourceHold("SOURCE_GRAPHICS_STACK_UNBALANCED")
    try:
        if budget<=0:raise SourceHold("SOURCE_OPERAND_STORAGE_BUDGET")
        src=_raw(page,"/Contents");body=_obj(src)
        resources=_obj(_raw(page,"/Resources"))
        if body is None or isinstance(body,NullObject):srcs=[]
        elif isinstance(body,ArrayObject):srcs=list(body)
        else:srcs=[src]
        if len(srcs)>64:raise SourceHold("SOURCE_PAGE_STREAM_COUNT_BUDGET")
        if srcs:walk(srcs,resources,[],set())
        flush()
        # Append the bounded clip evidence only after all text has been
        # retained. A vector budget hold must never erase accepted text.
        saved=(len(records),used,ordinal)
        try:
            for item in clip_rows:emit(item["kind"],**{k:v for k,v in item.items() if k!="kind"})
            flush()
        except SourceHold:
            del records[saved[0]:];used,ordinal=saved[1:];packet=[];packet_bytes=0
            clip_rows=[];clip_holds.append("AUTHORED_CLIP_STORAGE_BUDGET")
        manifest.update(authored_clip_status="CAPTURED" if not clip_holds else "PARTIAL_SOURCE_HOLD",
                        authored_clip_count=sum(x["kind"]=="authored_clip" for x in clip_rows),
                        authored_form_bbox_count=sum(x["kind"]=="authored_form_bbox" for x in clip_rows),
                        authored_clip_holds=sorted(set(clip_holds)))
        # Keep table mark evidence separate from prior accepted text/clip
        # records. An optional mark budget hold never erases them.
        if table_marks:
            saved=(len(records),used,ordinal)
            try:
                for item in mark_rows:emit(item["kind"],**{k:v for k,v in item.items() if k!="kind"})
                flush()
            except SourceHold:
                del records[saved[0]:];used,ordinal=saved[1:];packet=[];packet_bytes=0
                mark_rows=[];mark_holds.append("TABLE_MARK_STORAGE_BUDGET")
            found={(tuple(x["stream"]) if x["stream"] is not None else None,x["mcid"]) for x in mark_rows}
            if found!=table_marks:mark_holds.append("TABLE_REFERENCED_MCID_MISSING")
            manifest.update(authored_table_mark_status="PARTIAL_SOURCE_HOLD" if mark_holds else "CAPTURED",
                            authored_table_reference_count=len(table_marks),authored_table_mark_count=len(mark_rows),
                            authored_table_mark_holds=sorted(set(mark_holds)))
        if ocg_groups is not None:
            saved=(len(records),used,ordinal)
            # Capture optional source memberships as an all-or-hold lane.
            # An incomplete linkage must not erase prior text/clip/table data.
            if ocg_holds:ocg_rows=[]
            try:
                for item in ocg_rows:emit(item["kind"],**{k:v for k,v in item.items() if k!="kind"})
                flush()
            except SourceHold:
                del records[saved[0]:];used,ordinal=saved[1:];packet=[];packet_bytes=0
                ocg_rows=[];ocg_holds.append("OCG_MEMBERSHIP_STORAGE_BUDGET")
            manifest.update(authored_ocg_status="PARTIAL_SOURCE_HOLD" if ocg_holds else "CAPTURED",
                            authored_ocg_mark_count=sum(x["kind"]=="authored_ocg_mark" for x in ocg_rows),
                            authored_ocg_xobject_count=sum(x["kind"]=="authored_ocg_xobject" for x in ocg_rows),
                            authored_ocg_paint_locations=sum(len(x["locations"]) for x in ocg_rows if x["kind"]=="authored_ocg_paint_chunk"),
                            authored_ocg_holds=sorted(set(ocg_holds)))
        manifest.update(status="AUTHORED_TEXT_SOURCE_CAPTURED" if not holds else "PARTIAL_SOURCE_HOLD",
                        records=ordinal,text_show_operations=show_count,operations_scanned=op_count,decoded_bytes=decoded_total,
                        chunks=len(records),encoded_bytes=used,chunk_set_sha256=digest([r["data"]["derivative_sha256"] for r in records]),
                        holds=sorted(set(holds)))
        return manifest,records,used
    except (SourceHold,ValueError,TypeError,KeyError,RuntimeError,AttributeError,OverflowError,zlib.error,PdfReadError,EOFError,OSError) as exc:
        manifest.update(reason=str(exc)[:160],text_show_operations_observed=show_count,chunks=0)
        return manifest,[],0


def needs_pdf_clip_backfill(db,file_version_id):
    """One-time targeted retry for earlier PDFium records with clip/form evidence."""
    prior=db.execute("SELECT status,extractor_id,extractor_version FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(file_version_id,)).fetchone()
    if not prior or prior[0] not in ("SUCCESS","PARTIAL") or prior[1]!="universal-pdf-extractor-v1" or prior[2]!="1.1.0":return False
    for row in db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=?",(file_version_id,)).fetchall():
        try:
            m=json.loads(row[0]);native=m.get("pdfium_raw_vector_manifest",{});counts=native.get("counts",{})
            if "authored_clip_status" not in m.get("pdf_authored_text_operand_manifest",{}) and (counts.get("clip_segments",0)>0 or counts.get("forms",0)>0):
                return True
        except (ValueError,TypeError,AttributeError):continue
    return False
