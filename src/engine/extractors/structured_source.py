"""Bounded literal source records for text, delimited data, JSON, YAML and XML.

Raw decoded pages remain independently searchable. Records retain logical source
locations and literal values, not engineering facts, schemas or inferred headers.
"""
import codecs
import csv
import hashlib
import io
import json
import os
import re
import xml.etree.ElementTree as ET

from src.engine.extractors.base import ExtractionResult
from src.engine.extractors.document_preflight import validate_decoded_xml_text

MAX_BYTES = 16 * 1024 * 1024
MAX_ITEMS = 200_000
MAX_ENCODED = 64 * 1024 * 1024
MAX_DEPTH = 128
CHUNK_ITEMS = 250
RECORD_TYPE = "structured_literal_source_chunk"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


_XML_DECLARATION_ENCODING=re.compile(r"""^<\?xml(?=\s)[^?]*\bencoding\s*=\s*['"]([A-Za-z][A-Za-z0-9._-]*)['"]""",re.I)
_XML_BOMS=((codecs.BOM_UTF32_LE,"utf-32-le"),(codecs.BOM_UTF32_BE,"utf-32-be"),
           (codecs.BOM_UTF8,"utf-8"),(codecs.BOM_UTF16_LE,"utf-16-le"),(codecs.BOM_UTF16_BE,"utf-16-be"))
_XML_ASCII_COMPATIBLE=frozenset({"utf-8","ascii","shift_jis","cp932","euc_jp",
    "euc_kr","cp949","gb2312","gbk","gb18030","big5","cp950","koi8-r","koi8-u","mac-roman"}
    | {f"iso8859-{i}" for i in range(1,17) if i!=12}
    | {f"cp{i}" for i in range(1250,1259)})


def _xml_declared_encoding(text):
    prefix=text[:4096]
    if prefix.startswith("<?xml") and len(prefix)>5 and prefix[5].isspace() and "?>" not in prefix:
        raise ValueError("XML declaration exceeds local reader budget or is incomplete")
    match=_XML_DECLARATION_ENCODING.match(prefix)
    if not match:return None
    try:return codecs.lookup(match.group(1)).name
    except LookupError as exc:raise ValueError("Unsupported declared source encoding") from exc


def decode_xml_source(raw):
    encoding=None;bom_bytes=0
    for bom,enc in _XML_BOMS:
        if raw.startswith(bom):encoding=enc;bom_bytes=len(bom);break
    if encoding is None:
        signatures=((b"\x00\x00\x00<","utf-32-be"),(b"<\x00\x00\x00","utf-32-le"),(b"\x00<\x00?","utf-16-be"),(b"<\x00?\x00","utf-16-le"))
        for prefix,enc in signatures:
            if raw.startswith(prefix):encoding=enc;break
    if encoding is not None:
        text=raw[bom_bytes:].decode(encoding)
        declared=_xml_declared_encoding(text);accepted={encoding}
        if encoding.startswith("utf-16-"):accepted.add("utf-16")
        elif encoding.startswith("utf-32-"):accepted.add("utf-32")
        if declared is not None and declared not in accepted:raise ValueError("XML encoding declaration conflicts with byte-order evidence")
        return text,encoding,bom_bytes,None
    declared=_xml_declared_encoding(raw[:4096].decode("latin-1"))
    encoding=declared or "utf-8"
    if encoding not in _XML_ASCII_COMPATIBLE:raise ValueError("Unsupported declared source encoding or missing XML byte-order signature")
    return raw.decode(encoding),encoding,0,None


TEXT_EXTENSIONS=frozenset({".txt",".md",".log"})

def decode_source(raw, ext):
    if ext==".xml":return decode_xml_source(raw)
    if ext in TEXT_EXTENSIONS:
        # Only explicit BOM or strict UTF-8 without NUL is qualified.
        encoding="utf-8";size=0
        for bom,enc in _XML_BOMS:
            if raw.startswith(bom):encoding=enc;size=len(bom);break
        if not size and b"\x00" in raw:raise ValueError("Source encoding held: NUL-bearing bytes without explicit byte-order evidence")
        try:text=raw[size:].decode(encoding,errors="strict")
        except UnicodeError as exc:raise ValueError("Source encoding held: invalid or undeclared charset; original bytes retained") from exc
        if "\x00" in text:raise ValueError("Source encoding held: decoded NUL content is not qualified plain text")
        if text.encode(encoding)!=raw[size:]:raise ValueError("Source encoding held: non-round-tripping decoded evidence")
        return text,encoding,size,None
    for bom,enc in _XML_BOMS:
        if raw.startswith(bom):return raw[len(bom):].decode(enc),enc,len(bom),None
    try:return raw.decode("utf-8"),"utf-8",0,None
    except UnicodeDecodeError:
        if ext not in (".csv",".tsv"):raise
        return raw.decode("latin-1"),"latin-1",0,"Source charset not declared; byte-equivalent Latin-1 observation only"


def needs_text_encoding_backfill(db,file_version_id):
    prior=db.execute("SELECT status,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(file_version_id,)).fetchone()
    if not prior or prior[0] not in ("SUCCESS","PARTIAL"):return False
    try:info=json.loads(prior[1] or '{}')
    except (ValueError,TypeError):return False
    if (info.get("structured_literal_source") or {}).get("encoding")=="latin-1":return True
    return bool(db.execute("SELECT 1 FROM pdf_pages WHERE file_version_id=? AND instr(text_content,char(0))>0 LIMIT 1",(file_version_id,)).fetchone())


def needs_xml_encoding_backfill(db,file_version_id):
    prior=db.execute("SELECT status,extractor_id,extractor_version,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(file_version_id,)).fetchone()
    if not prior or prior[1]!="xml-extractor-v1" or prior[2] not in ("1.0.0","1.0.1"):return False
    if prior[0]=="FAILED":
        try:error=str(json.loads(prior[3] or "{}").get("error","")).casefold()
        except (ValueError,TypeError,AttributeError):return False
        return any(token in error for token in ("can't decode byte","unsupported declared source encoding","not well-formed (invalid token): line 1, column 1","multi-byte encodings are not supported","unknown encoding"))
    if prior[0] in ("SUCCESS","PARTIAL"):
        return bool(db.execute("SELECT 1 FROM pdf_pages WHERE file_version_id=? AND instr(text_content,char(0))>0 LIMIT 1",(file_version_id,)).fetchone())
    return False


class ObjectPairs(list):
    pass


class NumberToken(str):
    pass


def _bad_constant(v):
    raise ValueError("Non-JSON numeric constant")


DELIMITED_POLICY_VERSION=2
CSV_DELIMITERS=(",", ";", "\t", "|")


def _delimiter_profile(text,delimiter):
    """Bounded whole-source shape evidence, ignoring only truly blank rows."""
    widths={}
    nonempty=0
    rows=0
    try:
        for values in csv.reader(io.StringIO(text,newline=""),delimiter=delimiter,strict=True):
            rows+=1
            if rows>MAX_ITEMS:raise ValueError("Structured source record budget exceeded")
            if values:
                nonempty+=1
                width=len(values);widths[width]=widths.get(width,0)+1
    except csv.Error as exc:
        return {"valid":False,"reason":str(exc)[:160],"rows":rows,"multi_columns":False,"consistent":False}
    return {"valid":True,"rows":rows,"nonempty_rows":nonempty,
            "multi_columns":any(n>1 for n in widths),
            "consistent":nonempty>=2 and len(widths)==1 and next(iter(widths),0)>1,
            "width_counts":sorted(widths.items(),key=lambda x:(-x[1],x[0]))[:10],
            "distinct_widths":len(widths)}


def select_delimited_source(text,ext):
    """Use explicit separator evidence or a unique consistent source shape.

    Never silently reinterpret a plausible competing dialect or a ragged
    non-standard file. Raw text remains available when literal cells are held.
    No numeric conversion, guessed headers or engineering semantics.
    """
    if ext not in (".csv",".tsv"):raise ValueError("Unsupported delimited route")
    meta={"delimiter_policy_version":DELIMITED_POLICY_VERSION,"source_data_start_line":1}
    if ext==".tsv":
        return text,"\t",dict(meta,delimiter_disposition="EXTENSION_TAB"),[]
    directive=re.match(r"(?i)^sep=([,;\t|])(?:\r\n|\n|\r|$)",text)
    if directive:
        return text[directive.end():],directive.group(1),dict(meta,delimiter_disposition="EXPLICIT_SOURCE_SEPARATOR",
                separator_directive=directive.group(0),source_data_start_line=2),[]
    profiles={d:_delimiter_profile(text,d) for d in CSV_DELIMITERS}
    # Make profiles auditable. JSON keys are the literal delimiter characters.
    meta["delimiter_candidate_profiles"]=profiles
    consistent=[d for d,p in profiles.items() if p["valid"] and p["consistent"]]
    multi=[d for d,p in profiles.items() if p["valid"] and p["multi_columns"]]
    comma=profiles[","]
    if len(consistent)==1:
        return text,consistent[0],dict(meta,delimiter_disposition="UNIQUE_CONSISTENT_MULTICOLUMN"),[]
    if not consistent and comma["valid"] and (not multi or multi==[","]):
        # A valid standard ragged or single-column CSV must preserve empty
        # versus missing cells exactly, not be forced into rectangular shape.
        return text,",",dict(meta,delimiter_disposition="STANDARD_COMMA_ONLY"),[]
    if not any(p["valid"] for p in profiles.values()):
        raise csv.Error(comma.get("reason","Delimited source malformed"))
    return text,None,dict(meta,delimiter_disposition="HOLD_AMBIGUOUS_OR_RAGGED_NONSTANDARD"),[
        "Delimited source separator is ambiguous or non-standard ragged; raw text retained, literal cells held"]


def needs_delimited_backfill(db,file_version_id):
    """One-time re-read only earlier CSVs exposed to the fixed separator defect."""
    prior=db.execute("SELECT status,extractor_version FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",
                     (file_version_id,)).fetchone()
    if not prior or prior[1]!="1.0.0":return False
    if prior[0]=="FAILED":return True
    if prior[0] not in ("SUCCESS","PARTIAL"):return False
    return bool(db.execute("""SELECT 1 FROM pdf_pages WHERE file_version_id=? AND
                (instr(text_content,';')>0 OR instr(text_content,char(9))>0 OR instr(text_content,'|')>0) LIMIT 1""",
                           (file_version_id,)).fetchone())


STRUCTURED_LOCATION_VERSION=1
LOCATION_EXTENSIONS=frozenset((".json",".yaml",".yml"))

def needs_location_backfill(db,file_version_id):
    old=db.execute("SELECT status,extractor_id,extractor_version,diagnostics_json FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(file_version_id,)).fetchone()
    if not old or old[0] not in ("SUCCESS","PARTIAL") or old[1] not in ("json-extractor-v1","yaml-extractor-v1") or old[2]!="1.0.0":return False
    try:return (json.loads(old[3] or "{}").get("structured_literal_source") or {}).get("location_version")!=STRUCTURED_LOCATION_VERSION
    except (ValueError,TypeError,AttributeError):return False

def _location_bytes(items,text,encoding,bom):
    fields=("char_span","key_char_span","container_char_span")
    positions=set()
    for r in items:
        for field in fields:
            if field in r:
                x=r[field]
                if not isinstance(x,list) or len(x)!=2 or any(type(v) is not int for v in x) or not 0<=x[0]<=x[1]<=len(text):raise ValueError("Invalid authored structured source character span")
                positions.update(x)
    offsets={};last=0;value=bom
    for at in sorted(positions):
        value+=len(text[last:at].encode(encoding));offsets[at]=value;last=at
    for r in items:
        for field in fields:
            if field in r:r[field.replace("char","byte")]=[offsets[x] for x in r[field]]

def literal_items(text, ext, encoding, bom):
    holds = []
    metadata = {}
    items = []

    def add(item):
        if len(items) >= MAX_ITEMS:
            raise ValueError("Structured source record budget exceeded")
        items.append(item)

    if ext in (".txt",".md",".log"):
        char = 0
        byte = bom
        for i, line in enumerate(text.splitlines(keepends=True)):
            n = len(line.encode(encoding))
            add({"line":i+1,"char_span":[char,char+len(line)],"byte_span":[byte,byte+n],"text":line})
            char += len(line)
            byte += n
        metadata["line_count"] = len(items)
    elif ext in (".csv",".tsv"):
        body,delimiter,disposition,delimited_holds=select_delimited_source(text,ext)
        metadata.update(disposition)
        holds.extend(delimited_holds)
        if delimiter is not None:
            # newline='' preserves native CR/LF inside quoted cells.
            reader = csv.reader(io.StringIO(body,newline=""),delimiter=delimiter,strict=True)
            offset=disposition["source_data_start_line"]-1
            prev=0
            for row in reader:
                add({"row":len(items)+1,"line_start":prev+1+offset,"line_end":reader.line_num+offset,"cells":row})
                prev=reader.line_num
        headers=items[0]["cells"] if items else []
        metadata.update(row_count=len(items),col_count=len(headers),headers=headers[:20],delimiter=delimiter)
    elif ext == ".json":
        root = json.loads(text, object_pairs_hook=ObjectPairs, parse_int=NumberToken,
                          parse_float=NumberToken, parse_constant=_bad_constant)
        # Keep the existing JSON logical parser and independently walk its
        # exact source token positions. No alternate semantic parser or
        # normalized/reconstructed JSON source is introduced.
        pos=0;decoder=json.JSONDecoder(parse_int=NumberToken,parse_float=NumberToken,parse_constant=_bad_constant)
        def whitespace():
            nonlocal pos
            while pos<len(text) and text[pos] in " \t\r\n":pos+=1
        def take(token):
            nonlocal pos
            whitespace()
            if not text.startswith(token,pos):raise ValueError("JSON source token position differs")
            pos+=len(token)
        def visit(value,path,depth,key_span=None):
            nonlocal pos
            if depth>MAX_DEPTH:raise ValueError("JSON source nesting budget exceeded")
            whitespace();start=pos
            row={"path":path}
            if key_span is not None:row["key_char_span"]=key_span
            if isinstance(value,ObjectPairs):
                row.update(kind="object",member_count=len(value));add(row);take("{")
                keys=set()
                for i,(key,child) in enumerate(value):
                    if i:take(",")
                    whitespace();kstart=pos
                    if pos>=len(text) or text[pos]!='"':raise ValueError("JSON member key source unavailable")
                    actual,pos=json.decoder.scanstring(text,pos+1,True)
                    if actual!=key:raise ValueError("JSON member key source differs")
                    kspan=[kstart,pos];take(":")
                    if key in keys and "Duplicate JSON keys retained; mapping meaning unresolved" not in holds:holds.append("Duplicate JSON keys retained; mapping meaning unresolved")
                    keys.add(key);visit(child,path+[{"member":i,"key":key}],depth+1,kspan)
                take("}")
            elif isinstance(value,list):
                row.update(kind="array",member_count=len(value));add(row);take("[")
                for i,child in enumerate(value):
                    if i:take(",")
                    visit(child,path+[{"index":i}],depth+1)
                take("]")
            else:
                kind="number" if isinstance(value,NumberToken) else "null" if value is None else "boolean" if isinstance(value,bool) else "string"
                actual,pos=decoder.raw_decode(text,pos)
                if type(actual) is not type(value) or actual!=value:raise ValueError("JSON literal token value/source position differs")
                row.update(kind=kind,value=str(value) if kind=="number" else value);add(row)
            row["char_span"]=[start,pos]
        visit(root,[],0);whitespace()
        if pos!=len(text):raise ValueError("JSON source token sequence incomplete")
        _location_bytes(items,text,encoding,bom)
        metadata["structured_location_version"]=STRUCTURED_LOCATION_VERSION
        metadata.update(structure_type=items[0]["kind"],key_count=items[0].get("member_count",1),
                        sample_key=root[0][0] if isinstance(root,ObjectPairs) and root else "")
    elif ext in (".yaml",".yml"):
        # Events preserve scalar text, literal lexical locations, anchor/alias
        # occurrences including cycles and multiple documents. Never construct
        # or recursively expand aliases, and never execute application tags.
        import yaml
        from yaml.events import ScalarEvent, AliasEvent, MappingStartEvent, MappingEndEvent, SequenceStartEvent, SequenceEndEvent
        from yaml.nodes import ScalarNode
        resolver=yaml.resolver.Resolver()
        stack=[];doc=-1;active_doc=None;declared_version=None;anchors={}
        for event in yaml.parse(text,Loader=yaml.SafeLoader):
            kind=type(event).__name__
            if kind=="DocumentStartEvent":
                doc+=1;active_doc=doc;declared_version=event.version;anchors={}
            row={"event":kind,"document_index":active_doc,"path":[],
                 "char_span":[event.start_mark.index,event.end_mark.index],
                 "line_span":[event.start_mark.line+1,event.end_mark.line+1]}
            for key in ("anchor","tag","implicit","style","flow_style","explicit","version","tags","value"):
                if hasattr(event,key):row[key]=getattr(event,key)
            if isinstance(event,ScalarEvent):
                tag=event.tag or resolver.resolve(ScalarNode,event.value,event.implicit)
                row["scalar_tag"]=tag
                # Implicit tags are a resolver observation, not an authored
                # scalar declaration or a guarantee of the consumer schema.
                row["scalar_tag_basis"]="EXPLICIT_SOURCE_TAG" if event.tag is not None else "YAML_1_1_SAFE_RESOLVER_REVIEW_ONLY"
                row["declared_yaml_version"]=list(declared_version) if declared_version else None
                if not event.tag and declared_version and tuple(declared_version)!=(1,1) and "Declared YAML version differs from implicit 1.1 resolver; scalar interpretation held" not in holds:holds.append("Declared YAML version differs from implicit 1.1 resolver; scalar interpretation held")
                if tag not in {"tag:yaml.org,2002:"+t for t in ("str","null","bool","int","float","timestamp","binary","merge","value")} and "Custom YAML tag retained, unconstructed" not in holds:holds.append("Custom YAML tag retained, unconstructed")
            if isinstance(event,(MappingStartEvent,SequenceStartEvent)) and event.tag not in (None,"!","tag:yaml.org,2002:map","tag:yaml.org,2002:seq","tag:yaml.org,2002:set","tag:yaml.org,2002:omap","tag:yaml.org,2002:pairs") and "Custom YAML tag retained, unconstructed" not in holds:holds.append("Custom YAML tag retained, unconstructed")
            is_node=isinstance(event,(ScalarEvent,AliasEvent,MappingStartEvent,SequenceStartEvent))
            if stack and is_node:
                frame=stack[-1];idx=frame["children"];frame["children"]+=1
                if frame["mapping"]:
                    role="key" if idx%2==0 else "value"
                    row["path"]=frame["path"]+[{"member":idx//2,"role":role}]
                    if role=="key":
                        frame["current_key"]=row
                        if isinstance(event,ScalarEvent):
                            k=(row["scalar_tag"],event.value)
                            if k in frame["keys"] and "Duplicate YAML keys retained; mapping meaning unresolved" not in holds:holds.append("Duplicate YAML keys retained; mapping meaning unresolved")
                            frame["keys"].add(k)
                        elif "Complex YAML key retained; mapping meaning unresolved" not in holds:holds.append("Complex YAML key retained; mapping meaning unresolved")
                    else:
                        k=frame["current_key"]
                        if k["event"]=="ScalarEvent":row["mapping_key"]=k["value"];row["key_char_span"]=k["char_span"]
                        else:row["mapping_key_kind"]="COMPLEX_SOURCE_KEY"
                else:row["path"]=frame["path"]+[{"index":idx}]
            if isinstance(event,AliasEvent):
                if "YAML aliases retained as source references; not expanded" not in holds:holds.append("YAML aliases retained as source references; not expanded")
                seen=anchors.get(event.anchor,[])
                row["alias_reference_state"]="AUTHORED_REFERENCE_NOT_EXPANDED" if len(seen)==1 else "UNDEFINED_REFERENCE_HOLD" if not seen else "REDECLARED_REFERENCE_HOLD"
                if not seen and "Undefined YAML alias retained; reference unresolved" not in holds:holds.append("Undefined YAML alias retained; reference unresolved")
            elif is_node and getattr(event,"anchor",None) is not None:
                previous=anchors.setdefault(event.anchor,[])
                if previous and "Redeclared YAML anchor retained; reference interpretation held" not in holds:holds.append("Redeclared YAML anchor retained; reference interpretation held")
                previous.append({"path":row["path"],"char_span":row["char_span"]})
            if isinstance(event,(MappingStartEvent,SequenceStartEvent)):
                stack.append({"mapping":isinstance(event,MappingStartEvent),"children":0,"keys":set(),"path":row["path"],"start":row,"current_key":None})
                if len(stack)>MAX_DEPTH:raise ValueError("YAML source nesting budget exceeded")
            elif isinstance(event,(MappingEndEvent,SequenceEndEvent)):
                frame=stack.pop();row["path"]=frame["path"]
                frame["start"]["container_char_span"]=[frame["start"]["char_span"][0],row["char_span"][1]]
            add(row)
            if kind=="DocumentEndEvent":active_doc=None
        if stack:raise ValueError("Incomplete YAML source event container")
        _location_bytes(items,text,encoding,bom)
        metadata["structured_location_version"]=STRUCTURED_LOCATION_VERSION
        metadata.update(structure_type="event_stream",key_count=sum(r["event"]=="ScalarEvent" for r in items))
    elif ext == ".xml":
        # The preflight rejects DTD/entities and over-deep sources before ET.
        # Parse once with namespace declaration events; retain original expanded
        # names, ordered attributes, exact XML text/tail and child ordinals.
        declarations=[]
        namespace_by_node={}
        root=None
        for ev,obj in ET.iterparse(io.StringIO(text),events=("start","end","start-ns")):
            if ev=="start-ns":
                declarations.append(list(obj))
            elif ev=="start":
                namespace_by_node[id(obj)]=declarations
                declarations=[]
                if root is None:root=obj
                if len(namespace_by_node)>MAX_ITEMS:raise ValueError("XML source record budget exceeded")
        if root is None:raise ValueError("Missing XML root")
        def visit(node,path,depth):
            if depth>MAX_DEPTH:raise ValueError("XML source nesting budget exceeded")
            add({"path":path,"tag":node.tag,"attributes":list(node.attrib.items()),"text":node.text,
                 "tail":node.tail,"namespaces":namespace_by_node[id(node)]})
            for i,child in enumerate(node):visit(child,path+[i],depth+1)
        visit(root,[],0)
        metadata.update(root_tag=root.tag,child_count=len(root))
    else:
        raise ValueError("Unsupported literal route")
    return items,metadata,holds


def extract_literal(extractor,file_path,context=None):
    context=context or {}
    source_path=os.path.abspath(file_path or "")
    file_name=os.path.basename(source_path)
    ext=os.path.splitext(source_path)[1].lower()
    try:
        if os.path.getsize(source_path)>MAX_BYTES:
            raise ValueError("Literal source exceeds local reader budget")
        with open(source_path,"rb") as stream:raw=stream.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise ValueError("Literal source exceeds local reader budget")
        digest=hashlib.sha256(raw).hexdigest()
        if context.get("source_sha256") and context["source_sha256"]!=digest:
            raise ValueError("Literal source identity mismatch")
        text,encoding,bom,hold=decode_source(raw,ext)
        if ext==".xml":validate_decoded_xml_text(text,len(raw))
        items,meta,holds=literal_items(text,ext,encoding,bom)
        if hold:holds.append(hold)
        src_type="text" if ext in (".txt",".md",".log") else "yaml" if ext in (".yaml",".yml") else ext[1:]
        meta.update(encoding=encoding,bom_bytes=bom,byte_count=len(raw),char_count=len(text),source_type=src_type,extractor=extractor.id)
        records=[{"type":"pdf_page","data":{"page_no":1,"text_content":text,"metadata":dict(meta)},
                  "provenance":{"source":extractor.id,"encoding":encoding}}]
        total=0
        for i in range(0,len(items),CHUNK_ITEMS):
            chunk=i//CHUNK_ITEMS
            payload={"schema":1,"source_sha256":digest,"extension":ext,"encoding":encoding,
                     "chunk":chunk,"first_item":i,"items":items[i:i+CHUNK_ITEMS]}
            encoded=canonical(payload).encode("utf-8")
            total+=len(encoded)
            if total>MAX_ENCODED:raise ValueError("Literal source encoded record budget exceeded")
            records.append({"type":"native_reader_record","data":{"run_id":context.get("run_id","direct"),
                "ordinal":chunk,"native_or_derivative_id":f"literal-source:{chunk}","record_type":RECORD_TYPE,
                "raw":payload,"derivative_sha256":hashlib.sha256(encoded).hexdigest()},
                "provenance":{"source":extractor.id,"source_sha256":digest}})
        manifest={"status":"SOURCE_RECORDS_RETAINED","source_sha256":digest,"items":len(items),
                  "chunks":len(records)-1,"encoded_bytes":total,"encoding":encoding,"bom_bytes":bom}
        if ext in LOCATION_EXTENSIONS:manifest["location_version"]=STRUCTURED_LOCATION_VERSION
        metadata={**meta,"page_count":1,"file_size":len(raw),"doc_id":context.get("doc_id","unknown"),
                  "source_path":source_path,"file_name":file_name,"structured_literal_source":manifest}
        if holds:metadata.update(partial=True,coverage_holds=holds)
        return ExtractionResult(records=records,metadata=metadata,success=True)
    except (OSError,ValueError,TypeError,RecursionError,ET.ParseError,csv.Error) as exc:
        return ExtractionResult(success=False,diagnostics=[str(exc)],metadata={"page_count":0,
            "source_path":source_path,"file_name":file_name,"structured_literal_source":{"status":"HOLD","reason":str(exc)[:200]}})
    except Exception as exc:
        # PyYAML syntax errors and any unexpected source parse failure are
        # explicit holds; the original input archive remains available.
        return ExtractionResult(success=False,diagnostics=[str(exc)],metadata={"page_count":0,
            "source_path":source_path,"file_name":file_name,"structured_literal_source":{"status":"HOLD","reason":str(exc)[:200]}})


def validate_chunks(records, manifest, source_sha):
    if manifest.get("status")!="SOURCE_RECORDS_RETAINED" or manifest.get("source_sha256")!=source_sha:
        raise ValueError("Literal source manifest identity mismatch")
    count=total=chunks=0
    located=[]
    for rec in records:
        if rec["type"]!="native_reader_record" or rec["data"]["record_type"]!=RECORD_TYPE:
            continue
        data=rec["data"]
        payload=data["raw"]
        encoded=canonical(payload).encode("utf-8")
        if (data["ordinal"]!=chunks or payload["chunk"]!=chunks or payload["first_item"]!=count
            or payload["source_sha256"]!=source_sha or
            hashlib.sha256(encoded).hexdigest()!=data["derivative_sha256"]):
            raise ValueError("Literal source chunk identity or digest mismatch")
        if payload.get("extension") in LOCATION_EXTENSIONS:
            if manifest.get("location_version")!=STRUCTURED_LOCATION_VERSION:raise ValueError("Structured source location version missing")
            for item in payload["items"]:
                if not isinstance(item.get("path"),list) or "char_span" not in item or "byte_span" not in item:raise ValueError("Exact structured source locations missing")
                fields={k:item[k] for k in ("char_span","key_char_span","container_char_span") if k in item}
                located.append((fields,{k:item.get(k) for k in ("byte_span","key_byte_span","container_byte_span") if k in item}))
        count+=len(payload["items"])
        total+=len(encoded)
        chunks+=1
    if (count,chunks,total)!=tuple(manifest[k] for k in ("items","chunks","encoded_bytes")):
        raise ValueError("Literal source manifest completeness mismatch")
    if located:
        pages=[r["data"]["text_content"] for r in records if r["type"]=="pdf_page"]
        if len(pages)!=1:raise ValueError("Structured source location raw text unavailable")
        text=pages[0];enc=manifest["encoding"];bom=manifest["bom_bytes"]
        prefixes={0:b"",3:codecs.BOM_UTF8}
        prefix=(codecs.BOM_UTF16_LE if enc=="utf-16-le" else codecs.BOM_UTF16_BE) if bom==2 else (codecs.BOM_UTF32_LE if enc=="utf-32-le" else codecs.BOM_UTF32_BE) if bom==4 else prefixes[bom]
        if hashlib.sha256(prefix+text.encode(enc)).hexdigest()!=source_sha:raise ValueError("Structured source location raw text bytes differ")
        _location_bytes([a for a,_ in located],text,enc,bom)
        for fields,observed in located:
            calculated={k:v for k,v in fields.items() if "byte_span" in k}
            if calculated!=observed:raise ValueError("Structured source byte location differs")

