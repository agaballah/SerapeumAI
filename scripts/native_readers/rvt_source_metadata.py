"""Source-only RVT/RFA inventory and family catalogue; never geometry authority."""
import zlib
import hashlib
import struct
import re
import xml.etree.ElementTree as ET

ATOM="{http://www.w3.org/2005/Atom}"
PART="{urn:schemas-autodesk-com:partatom}"
MAX_TABLE_ROWS=100000
MAX_XML=4*1024*1024

def capture_family_catalogue(raw):
    if len(raw)>MAX_XML:raise ValueError("PartAtom source exceeds family metadata budget")
    literal=raw.decode("utf-8")
    try:root=ET.fromstring(literal)
    except ET.ParseError as exc:raise ValueError("Malformed native family catalogue XML") from exc
    variants=[]
    def property_record(node):
        return {"tag":node.tag,"attributes":dict(node.attrib),"literal":node.text}
    for p in root.findall(".//"+PART+"family/"+PART+"part"):
        variants.append({"title":p.findtext(ATOM+"title"),"attributes":dict(p.attrib),
                         "parameters":[property_record(n) for n in p if n.tag!=ATOM+"title"]})
    groups=[]
    for g in root.findall(".//"+PART+"features/"+PART+"feature/"+PART+"group"):
        groups.append({"title":g.findtext(PART+"title"),
                       "parameters":[property_record(n) for n in g if n.tag!=PART+"title"]})
    return {"use":"NATIVE_FAMILY_CATALOGUE_REVIEW_ONLY","stream_name":"PartAtom",
            "stream_sha256":hashlib.sha256(raw).hexdigest(),"stream_bytes":len(raw),"raw_xml":literal,
            "family_title":root.findtext(ATOM+"title"),
            "declared_variation_count":root.findtext(".//"+PART+"family/"+PART+"variationCount"),
            "categories":[{"term":n.findtext(ATOM+"term"),"scheme":n.findtext(ATOM+"scheme")} for n in root.findall(ATOM+"category")],
            "variants":variants,"family_parameter_groups":groups}

def capture_element_inventory(raw,header,rows,declared_ids,year):
    if len(rows)>MAX_TABLE_ROWS or len(declared_ids)>MAX_TABLE_ROWS:
        raise ValueError("Native element table review budget exceeded")
    status="DECODER_TABLE_REVIEW_ONLY"
    directly_matched=0
    trailing_bytes=None
    # Verified public Revit 2020 family records use a six-byte header and
    # 28-byte little-endian slots. Do not extrapolate this format to 2024+
    # or treat these internal IDs as physical model entities.
    if year==2020:
        try:
            if raw[8:10]!=b"\x1f\x8b":raise ValueError("Unexpected source stream wrapper")
            decoder=zlib.decompressobj(31)
            data=decoder.decompress(raw[8:],4*1024*1024+1)
            if len(data)>4*1024*1024 or not decoder.eof:raise ValueError("Element stream expansion or GZIP integrity hold")
            trailing_bytes=len(decoder.unused_data)
            if (len(data)!=header.get("decompressed_bytes") or len(rows)!=header.get("record_count")
                    or len(data)<6+28*len(rows) or struct.unpack_from("<H",data,2)[0]!=len(rows)
                    or declared_ids!=[r["id_primary"] for r in rows]):
                raise ValueError("Element table header/row count mismatch")
            for i,r in enumerate(rows):
                if r["offset"]!=6+i*28:raise ValueError("Unexpected 2020 internal table slot")
                fields=struct.unpack_from("<7i",data,r["offset"])
                owner=None if fields[6] in (-1,0) else fields[6]
                if (fields[0],fields[1],owner)==(r["id_primary"],r["id_secondary"],r["owner_id"]):
                    directly_matched+=1
            status="SOURCE_2020_FIELDS_MATCH" if directly_matched==len(rows) else "DECODER_SOURCE_FIELD_CONFLICT"
        except (ValueError,TypeError,KeyError,OSError,EOFError,struct.error,zlib.error):
            status="DECODER_TABLE_REVIEW_ONLY"
    # 2024 public Nordic model: independently check the actual stored table,
    # including gzip CRC and size. Periodic layout documented by rvt-rs
    # 0.31.0 stream_layout.rs (Apache-2.0); no dependency on a derived IFC.
    elif year==2024:
        try:
            framed=b"".join(raw[i:i+64896] for i in range(0,len(raw),65249))
            if framed[8:10]!=b"\x1f\x8b":raise ValueError("Unexpected source stream wrapper")
            decoder=zlib.decompressobj(31)
            data=decoder.decompress(framed[8:],4*1024*1024+1)
            if len(data)>4*1024*1024 or not decoder.eof:raise ValueError("Element stream expansion or GZIP integrity hold")
            trailing_bytes=len(decoder.unused_data)
            if (len(data)!=header.get("decompressed_bytes") or len(rows)!=header.get("record_count")
                    or not 0<=len(data)-6-40*len(rows)<40
                    or declared_ids!=[r["id_primary"] for r in rows]):
                raise ValueError("Element table header/row count mismatch")
            for i,r in enumerate(rows):
                if r["offset"]!=6+i*40:raise ValueError("Unexpected 2024 internal table slot")
                fields=struct.unpack_from("<10i",data,r["offset"])
                owner=None if fields[7] in (-1,0) else fields[7]
                if (fields[0],fields[5],owner)==(r["id_primary"],r["id_secondary"],r["owner_id"]):
                    directly_matched+=1
            status="SOURCE_2024_FIELDS_MATCH" if directly_matched==len(rows) else "DECODER_SOURCE_FIELD_CONFLICT"
        except (ValueError,TypeError,KeyError,OSError,EOFError,struct.error,zlib.error):
            status="DECODER_TABLE_REVIEW_ONLY"
    return {"use":"NATIVE_ELEMENT_TABLE_INVENTORY_REVIEW_ONLY","stream_name":"Global/ElemTable",
            "stream_sha256":hashlib.sha256(raw).hexdigest(),"stream_bytes":len(raw),
            "header":header,"declared_id_count":len(declared_ids),"declared_ids":declared_ids,
            "row_count":len(rows),"source_field_status":status,"source_field_matches":directly_matched,"source_trailing_bytes_uninterpreted":trailing_bytes,
            "record_rows":rows,"physical_entity_count_verified":False}


def capture_saved_element_inventory(saved,declared_ids):
    """Native reader's explicit saved objects, not physical IFC element authority.

    Keep the complete source reader inventory separate from the decoded
    graphics/phase subset. Declared table parity is same-reader structural
    evidence, not an independent physical or source-offset certification.
    """
    if not isinstance(saved,list) or len(saved)>200000 or not isinstance(declared_ids,list) or len(declared_ids)>200000:
        raise ValueError("Saved native element inventory budget exceeded")
    keys={"id","unique_id","class_name","level_id","owner_view_id","family_id","owner_id","created_phase_id","demolished_phase_id","design_option_id"}
    ids=set();unique=set();valid=0
    for row in saved:
        if not isinstance(row,dict) or not set(row).issubset(keys) or type(row.get("id")) is not int or not isinstance(row.get("class_name"),str) or not row["class_name"] or row["id"] in ids:
            raise ValueError("Saved native element identity invalid/duplicate")
        ids.add(row["id"])
        u=row.get("unique_id")
        if not isinstance(u,str) or u in unique:
            raise ValueError("Saved native UniqueId invalid/duplicate")
        unique.add(u)
        if re.fullmatch(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}-[0-9A-Fa-f]{8,16}",u) and int(u.rsplit("-",1)[1],16)==row["id"]:
            valid+=1
        if any(type(row[k]) is not int for k in keys-{"id","unique_id","class_name"} if k in row):
            raise ValueError("Saved native relationship ID invalid")
    if any(type(i) is not int for i in declared_ids) or len(set(declared_ids))!=len(declared_ids):
        raise ValueError("Native declared ID inventory invalid/duplicate")
    declared=set(declared_ids)
    return {"use":"NATIVE_SAVED_ELEMENT_REVIEW_ONLY","source_reader":"rvt-rs.saved_elements",
            "source_byte_range_status":"NOT_EXPOSED_BY_READER","row_count":len(saved),
            "declared_id_count":len(declared),"declared_id_matches":len(ids&declared),
            "saved_only_count":len(ids-declared),"declared_only_count":len(declared-ids),
            "unique_id_suffix_matches":valid,"physical_entity_count_verified":False,
            "record_rows":saved}

def capture_basic_file_info(raw,reader_properties=None):
    """Literal saved-file metadata with original stream byte offsets.

    Binary header is not interpreted. Narrow cloud Boolean and odd alignment
    are preserved explicitly, not guessed from a whole-stream UTF-16 decode.
    """
    if len(raw)>1024*1024:raise ValueError("BasicFileInfo source budget exceeded")
    marker="Worksharing:".encode("utf-16le")
    start=raw.find(marker)
    if start<0 or raw.find(marker,start+len(marker))>=0:
        raise ValueError("BasicFileInfo property block missing or ambiguous")
    rows=[];cursor=start;separator=b"\r\x00\n\x00"
    while cursor<len(raw):
        if len(rows)>=1024:raise ValueError("BasicFileInfo property count budget exceeded")
        stop=raw.find(separator,cursor)
        if stop<0:
            stop=len(raw)
            # Actual saved files also end in an ASCII CRLF, independent of
            # the preceding UTF-16 text. Keep its separate original span.
            if raw.endswith(b"\r\n"):stop-=2
        line=raw[cursor:stop]
        if not line:break
        colon=line.find(b":\x00")
        if colon<=0 or colon%2:raise ValueError("BasicFileInfo property framing invalid")
        key=line[:colon].decode("utf-16le","strict")
        if not key.isprintable():raise ValueError("BasicFileInfo property key invalid")
        value_start=colon+2
        if line[value_start:value_start+2]==b" \x00":value_start+=2
        payload=line[value_start:]
        encoding="utf-16le"
        if key=="IsSingleUserCloudModel" and payload in (b"True\x00",b"False\x00"):
            literal=payload[:-1].decode("ascii")
            encoding="ascii-nul"
        else:
            literal=payload.decode("utf-16le","strict")
        rows.append({"key":key,"value":literal,"encoding":encoding,"line_span":[cursor,stop],
                     "value_span":[cursor+value_start,stop],"raw_value_hex":payload.hex()})
        if raw[stop:stop+4]!=separator:break
        cursor=stop+4
    if not rows or len({r["key"] for r in rows})!=len(rows):raise ValueError("BasicFileInfo duplicate or empty properties")
    comparison="NOT_AVAILABLE"
    if isinstance(reader_properties,list):
        comparison="EXACT_READER_MATCH" if [{"key":r["key"],"value":r["value"]} for r in rows]==reader_properties else "READER_DIVERGENCE_HELD"
    return {"use":"NATIVE_FILE_METADATA_REVIEW_ONLY","stream_name":"BasicFileInfo",
            "stream_sha256":hashlib.sha256(raw).hexdigest(),"stream_bytes":len(raw),
            "property_block_start":start,"property_count":len(rows),"properties":rows,
            "reader_comparison":comparison,"binary_header_interpretation":"NOT_DECODED"}

def capture_project_information(raw):
    """Original embedded ProjectInformation ZIP/XML; never extract temp paths."""
    import io
    import zipfile
    from xml.parsers import expat
    if len(raw)>MAX_XML:raise ValueError("ProjectInformation source budget exceeded")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members=archive.infolist()
        if len(members)!=1:raise ValueError("ProjectInformation expected one embedded source entry")
        member=members[0]
        if member.is_dir() or not member.filename.lower().endswith(".project.xml") or member.flag_bits&1 or member.file_size>MAX_XML:
            raise ValueError("ProjectInformation embedded entry invalid or oversized")
        with archive.open(member) as stream:
            body=stream.read(MAX_XML+1)
        if len(body)!=member.file_size or len(body)>MAX_XML:raise ValueError("ProjectInformation expansion mismatch")
    parser=expat.ParserCreate()
    depth=count=0
    def refuse(*args):raise ValueError("ProjectInformation external/DTD entity refused")
    def start(*args):
        nonlocal depth,count
        depth+=1;count+=1
        if depth>64 or count>20000:raise ValueError("ProjectInformation XML structure budget")
    def end(*args):
        nonlocal depth
        depth-=1
    parser.StartDoctypeDeclHandler=refuse;parser.EntityDeclHandler=refuse;parser.ExternalEntityRefHandler=refuse
    parser.StartElementHandler=start;parser.EndElementHandler=end
    parser.Parse(body,True)
    root=ET.fromstring(body)
    if root.tag!=ATOM+"entry":raise ValueError("ProjectInformation Atom root not recognized")
    nodes=[]
    def visit(node,parent,ordinal):
        i=len(nodes)
        nodes.append({"index":i,"parent":parent,"child_ordinal":ordinal,"tag":node.tag,
                      "attributes":dict(node.attrib),"text":node.text,"tail":node.tail})
        for j,child in enumerate(node):visit(child,i,j)
    visit(root,None,0)
    groups=[]
    for group in root.findall(".//"+PART+"features/"+PART+"feature/"+PART+"group"):
        groups.append({"title":group.findtext(PART+"title"),
                       "parameters":[{"tag":node.tag,"attributes":dict(node.attrib),"literal":node.text}
                                     for node in group if node.tag!=PART+"title"]})
    return {"use":"NATIVE_PROJECT_INFORMATION_REVIEW_ONLY","stream_name":"ProjectInformation",
            "stream_sha256":hashlib.sha256(raw).hexdigest(),"stream_bytes":len(raw),
            "entry_ordinal":0,"xml_sha256":hashlib.sha256(body).hexdigest(),"xml_bytes":len(body),
            "node_count":len(nodes),"nodes":nodes,"project_title":root.findtext(ATOM+"title"),
            "updated":root.findtext(ATOM+"updated"),"parameter_groups":groups,
            "embedded_entry_filename":"NOT_SURFACED"}
