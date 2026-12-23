"""Source-only RVT/RFA inventory and family catalogue; never geometry authority."""
import zlib
import hashlib
import struct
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
    return {"use":"NATIVE_ELEMENT_TABLE_INVENTORY_REVIEW_ONLY","stream_name":"Global/ElemTable",
            "stream_sha256":hashlib.sha256(raw).hexdigest(),"stream_bytes":len(raw),
            "header":header,"declared_id_count":len(declared_ids),"declared_ids":declared_ids,
            "row_count":len(rows),"source_field_status":status,"source_field_matches":directly_matched,"source_trailing_bytes_uninterpreted":trailing_bytes,
            "record_rows":rows,"physical_entity_count_verified":False}
