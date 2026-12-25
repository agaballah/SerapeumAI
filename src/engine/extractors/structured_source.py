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
from src.engine.extractors.document_preflight import validate_xml_source

MAX_BYTES = 16 * 1024 * 1024
MAX_ITEMS = 200_000
MAX_ENCODED = 64 * 1024 * 1024
MAX_DEPTH = 128
CHUNK_ITEMS = 250
RECORD_TYPE = "structured_literal_source_chunk"


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def decode_source(raw, ext):
    # BOM identifies encoding without guessing. Preserve undecidable legacy
    # text as byte-equivalent observations, never claim a correct charset.
    for bom, enc in ((codecs.BOM_UTF32_LE, "utf-32-le"), (codecs.BOM_UTF32_BE, "utf-32-be"),
                     (codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"),
                     (codecs.BOM_UTF16_BE, "utf-16-be")):
        if raw.startswith(bom):
            return raw[len(bom):].decode(enc), enc, len(bom), None
    if ext == ".xml":
        m = re.match(rb"\s*<\?xml[^>]*\bencoding\s*=\s*['\"]([A-Za-z0-9_-]+)['\"]", raw[:512], re.I)
        if m:
            enc = codecs.lookup(m[1].decode("ascii")).name
            if enc not in ("utf-8","ascii","iso8859-1","cp1250","cp1251","cp1252","cp1253","cp1254","cp1255","cp1256","cp1257","cp1258"):
                raise ValueError("Unsupported declared source encoding")
            return raw.decode(enc), enc, 0, None
    try:
        return raw.decode("utf-8"), "utf-8", 0, None
    except UnicodeDecodeError:
        if ext not in (".txt",".md",".log",".csv",".tsv"):
            raise
        return raw.decode("latin-1"), "latin-1", 0, "Source charset not declared; byte-equivalent Latin-1 observation only"


class ObjectPairs(list):
    pass


class NumberToken(str):
    pass


def _bad_constant(v):
    raise ValueError("Non-JSON numeric constant")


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
        delimiter = "\t" if ext == ".tsv" else ","
        # newline='' preserves native CR/LF inside quoted cells.
        reader = csv.reader(io.StringIO(text,newline=""),delimiter=delimiter,strict=True)
        prev = 0
        for row in reader:
            add({"row":len(items)+1,"line_start":prev+1,"line_end":reader.line_num,"cells":row})
            prev = reader.line_num
        headers = items[0]["cells"] if items else []
        metadata.update(row_count=len(items),col_count=len(headers),headers=headers[:20],delimiter=delimiter)
    elif ext == ".json":
        root = json.loads(text, object_pairs_hook=ObjectPairs, parse_int=NumberToken,
                          parse_float=NumberToken, parse_constant=_bad_constant)
        def visit(value,path,depth):
            if depth>MAX_DEPTH:
                raise ValueError("JSON source nesting budget exceeded")
            if isinstance(value,ObjectPairs):
                add({"path":path,"kind":"object","member_count":len(value)})
                keys=set()
                for i,(key,child) in enumerate(value):
                    if key in keys and "Duplicate JSON keys retained; mapping meaning unresolved" not in holds:
                        holds.append("Duplicate JSON keys retained; mapping meaning unresolved")
                    keys.add(key)
                    visit(child,path+[{"member":i,"key":key}],depth+1)
            elif isinstance(value,list):
                add({"path":path,"kind":"array","member_count":len(value)})
                for i,child in enumerate(value):visit(child,path+[{"index":i}],depth+1)
            else:
                kind="number" if isinstance(value,NumberToken) else "null" if value is None else "boolean" if isinstance(value,bool) else "string"
                add({"path":path,"kind":kind,"value":str(value) if kind=="number" else value})
        visit(root,[],0)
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
        stack=[]
        for event in yaml.parse(text,Loader=yaml.SafeLoader):
            kind=type(event).__name__
            row={"event":kind,"char_span":[event.start_mark.index,event.end_mark.index],
                 "line_span":[event.start_mark.line+1,event.end_mark.line+1]}
            for key in ("anchor","tag","implicit","style","flow_style","explicit","version","tags","value"):
                if hasattr(event,key):row[key]=getattr(event,key)
            if isinstance(event,ScalarEvent):
                tag=event.tag or resolver.resolve(ScalarNode,event.value,event.implicit)
                row["scalar_tag"]=tag
                if tag not in {"tag:yaml.org,2002:"+t for t in ("str","null","bool","int","float","timestamp","binary","merge","value")} and "Custom YAML tag retained, unconstructed" not in holds:
                    holds.append("Custom YAML tag retained, unconstructed")
            if isinstance(event,(MappingStartEvent,SequenceStartEvent)) and event.tag not in (None,"!","tag:yaml.org,2002:map","tag:yaml.org,2002:seq","tag:yaml.org,2002:set","tag:yaml.org,2002:omap","tag:yaml.org,2002:pairs") and "Custom YAML tag retained, unconstructed" not in holds:
                holds.append("Custom YAML tag retained, unconstructed")
            if isinstance(event,AliasEvent) and "YAML aliases retained as source references; not expanded" not in holds:
                holds.append("YAML aliases retained as source references; not expanded")
            if stack and isinstance(event,(ScalarEvent,AliasEvent,MappingStartEvent,SequenceStartEvent)):
                frame=stack[-1]
                if frame["mapping"] and frame["children"]%2==0:
                    if isinstance(event,ScalarEvent):
                        key=(row["scalar_tag"],event.value)
                        if key in frame["keys"] and "Duplicate YAML keys retained; mapping meaning unresolved" not in holds:
                            holds.append("Duplicate YAML keys retained; mapping meaning unresolved")
                        frame["keys"].add(key)
                    elif "Complex YAML key retained; mapping meaning unresolved" not in holds:
                        holds.append("Complex YAML key retained; mapping meaning unresolved")
                frame["children"]+=1
            if isinstance(event,(MappingStartEvent,SequenceStartEvent)):
                stack.append({"mapping":isinstance(event,MappingStartEvent),"children":0,"keys":set()})
                if len(stack)>MAX_DEPTH:raise ValueError("YAML source nesting budget exceeded")
            elif isinstance(event,(MappingEndEvent,SequenceEndEvent)):
                stack.pop()
            add(row)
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
        if ext==".xml":validate_xml_source(source_path)
        with open(source_path,"rb") as stream:raw=stream.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise ValueError("Literal source exceeds local reader budget")
        digest=hashlib.sha256(raw).hexdigest()
        if context.get("source_sha256") and context["source_sha256"]!=digest:
            raise ValueError("Literal source identity mismatch")
        text,encoding,bom,hold=decode_source(raw,ext)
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
        count+=len(payload["items"])
        total+=len(encoded)
        chunks+=1
    if (count,chunks,total)!=tuple(manifest[k] for k in ("items","chunks","encoded_bytes")):
        raise ValueError("Literal source manifest completeness mismatch")
