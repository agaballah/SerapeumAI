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
