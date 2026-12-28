"""Native OOXML picture references and archived media identities. No image rendering."""
from __future__ import annotations
import hashlib,json,posixpath,zipfile
from xml.etree import ElementTree as ET
from .office_chart_source import _owner_part,_tree
SCHEMA="serapeum.office-picture-source/v1"
RECORD_TYPE="office_picture_source"
MAX_RECORDS=2048
MAX_XML=4*1024*1024
MAX_RECORD_BYTES=512*1024
MAX_OUTPUT=12*1024*1024
MAX_MEDIA=32*1024*1024
REL="{http://schemas.openxmlformats.org/package/2006/relationships}"
RNS=("http://schemas.openxmlformats.org/officeDocument/2006/relationships","http://purl.oclc.org/ooxml/officeDocument/relationships")
A_NS=("http://schemas.openxmlformats.org/drawingml/2006/main","http://purl.oclc.org/ooxml/drawingml/main")
CT="{http://schemas.openxmlformats.org/package/2006/content-types}"
def sha(data):return hashlib.sha256(data).hexdigest()
def local(tag):return tag.rsplit("}",1)[-1]
def target_part(owner,target):
    if not target or any(c in target for c in ("\\",":","%","?","#","\x00")):return None
    dest=posixpath.normpath(target[1:] if target.startswith("/") else posixpath.join(posixpath.dirname(owner),target))
    return dest if dest and dest!="." and not dest.startswith(("../","/")) else None

def capture(path,source_sha):
    records=[];holds=[];total=0;media_total=0
    def hold(part,reason):holds.append({"part":part,"reason":reason})
    def record(id,kind,fields):
        nonlocal total
        item={"schema":SCHEMA,"source_sha256":source_sha,"id":id,"kind":kind,
              "can_govern_truth":False,**fields}
        n=len(json.dumps(item,ensure_ascii=False).encode())
        if n>MAX_RECORD_BYTES or len(records)>=MAX_RECORDS or total+n>MAX_OUTPUT:
            hold(id,"Native picture record budget exceeded");return False
        records.append(item);total+=n;return True
    with zipfile.ZipFile(path) as z:
        names=set(z.namelist());xml_cache={};xml_total=0
        def xml(part):
            nonlocal xml_total
            if part not in xml_cache:
                if part not in names or z.getinfo(part).file_size>MAX_XML:raise ValueError("Native XML missing or exceeds picture source budget")
                size=z.getinfo(part).file_size
                if xml_total+size>32*1024*1024:raise ValueError("Aggregate picture XML budget exceeded")
                b=z.read(part);xml_total+=size;xml_cache[part]=(ET.fromstring(b),sha(b))
            return xml_cache[part]
        ct,_=xml("[Content_Types].xml")
        defaults={x.get("Extension","").casefold():x.get("ContentType") for x in ct if x.tag==CT+"Default"}
        overrides={x.get("PartName","").lstrip("/"):x.get("ContentType") for x in ct if x.tag==CT+"Override"}
        relationships={};incoming={};owners=set();resolved_media=set()
        for rp in sorted(n for n in names if n.endswith(".rels")):
            owner=_owner_part(rp)
            if not owner:continue
            try:t,h=xml(rp)
            except (ValueError,ET.ParseError,KeyError) as e:hold(rp,str(e));continue
            for i,e in enumerate(t):
                if e.tag!=REL+"Relationship":continue
                a=dict(e.attrib);rid=a.get("Id","");typ=a.get("Type","").rsplit("/",1)[-1]
                if typ not in ("image","drawing","worksheet","slide","slideLayout","slideMaster","header","footer","notesSlide"):continue
                mode=a.get("TargetMode","Internal")
                dest=target_part(owner,a.get("Target","")) if mode.casefold()=="internal" else None
                entry={"owner_part":owner,"relationship_part":rp,"relationship_part_sha256":h,
                       "ordinal":i,"attributes":a,"resolved_part":dest}
                key=(owner,rid)
                if key in relationships:relationships[key]=None;hold(rp,"Ambiguous relationship ID")
                else:relationships[key]=entry
                if dest:incoming.setdefault(dest,[]).append(entry)
                if typ=="image":
                    owners.add(owner)
                    if dest:resolved_media.add(dest)
                    else:hold(rp,"External or unsupported image target retained but not followed")
        # Include declared media even if unreferenced. Hash exact archived bytes
        # once per member, not once per repeated picture occurrence.
        owners.update(n for n in names if n.endswith(".xml") and (n.startswith("xl/drawings/") or n.startswith("ppt/slides/") or n.startswith("ppt/slideLayouts/") or n.startswith("ppt/slideMasters/") or n=="word/document.xml" or n.startswith(("word/header","word/footer","word/footnotes","word/endnotes"))))
        media={}
        parts=sorted(resolved_media|{n for n in names if n.startswith(("xl/media/","word/media/","ppt/media/")) and not n.endswith("/")})
        for part in parts:
            try:
                if part not in names:raise ValueError("Referenced image member missing")
                n=z.getinfo(part).file_size
                if n>MAX_MEDIA-media_total:raise ValueError("Aggregate media byte budget exceeded")
                kind=overrides.get(part,defaults.get(posixpath.splitext(part)[1].lstrip(".").casefold()))
                if not isinstance(kind,str) or not kind.lower().startswith("image/"):raise ValueError("Missing/non-image content type")
                h=hashlib.sha256()
                with z.open(part) as f:
                    while b:=f.read(65536):h.update(b)
                media_total+=n
                fields={"part":part,"size":n,"sha256":h.hexdigest(),"content_type":kind,"representation":"ARCHIVED_BYTES_ONLY"}
                if record("media:"+part,"MEDIA",fields):media[part]=fields
            except (ValueError,KeyError,OSError,zipfile.BadZipFile) as e:hold(part,str(e))
        sheets={}
        if "xl/workbook.xml" in names:
            try:
                w,wh=xml("xl/workbook.xml")
                for e in w.iter():
                    if local(e.tag)!="sheet":continue
                    rid=next((e.get("{"+ns+"}id") for ns in RNS if e.get("{"+ns+"}id")),None)
                    rel=relationships.get(("xl/workbook.xml",rid))
                    if rel and rel["resolved_part"]:sheets[rel["resolved_part"]]={"sheet_attributes":dict(e.attrib),"workbook_part_sha256":wh,"relationship":rel}
            except (ValueError,ET.ParseError):hold("xl/workbook.xml","Native workbook identity held")
        observed=set()
        for owner in sorted(owners):
            try:
                tree,owner_hash=xml(owner)
                if not owner.endswith(".xml"):raise ValueError("Non-XML or legacy picture owner requires separate review")
                def visit(e,path,anc):
                    if e.tag in {"{"+ns+"}blip" for ns in A_NS}:
                        refs=[(k,v) for k,v in e.attrib.items() if k in {"{"+ns+"}"+q for ns in RNS for q in ("embed","link")}]
                        for attr,rid in refs:
                            observed.add((owner,rid))
                            rel=relationships.get((owner,rid));dest=rel.get("resolved_part") if rel else None
                            pic=next(((a,p) for a,p in reversed(anc) if local(a.tag)=="pic"),None)
                            anchor=next(((a,p) for a,p in reversed(anc) if local(a.tag) in ("oneCellAnchor","twoCellAnchor","absoluteAnchor","anchor","inline")),None)
                            branch=[{"path":p,"tag":a.tag,"attributes":dict(a.attrib)} for a,p in anc]
                            parent_links=[]
                            for item in incoming.get(owner,[]):
                                parent_links.append({"relationship":item,"worksheet":sheets.get(item["owner_part"])})
                            state="ARCHIVED_LITERAL_REFERENCE" if rel and dest in media and local(attr)=="embed" else "HOLD_UNRESOLVED_OR_LINKED_REFERENCE"
                            if any(local(a.tag) in ("AlternateContent","Choice","Fallback") for a,_ in anc):state="HOLD_ALTERNATE_BRANCH_SELECTION"
                            if local(attr)=="link" or not rel or dest not in media:hold(owner,"Unresolved or linked picture occurrence")
                            if state=="HOLD_ALTERNATE_BRANCH_SELECTION":hold(owner,"Alternate branch selection not interpreted")
                            fields={"part":owner,"part_sha256":owner_hash,"path":path,"reference_attribute":attr,"rid":rid,
                                "reference_attributes":dict(e.attrib),"relationship":rel,"media_part":dest,"status":state,
                                "ancestors":branch,"owner_links":parent_links,
                                "picture_nodes":_tree(pic[0]) if pic else None,
                                "anchor":{"path":anchor[1],"tag":anchor[0].tag,"attributes":dict(anchor[0].attrib),"coordinate_nodes":[_tree(x) for x in anchor[0] if local(x.tag) in ("from","to","pos","ext","extent")]} if anchor else None}
                            record("picture:"+owner+":"+".".join(map(str,path))+":"+attr,"PICTURE",fields)
                    for i,x in enumerate(e):visit(x,path+[i],anc+[(e,path)])
                visit(tree,[],[])
            except (ValueError,ET.ParseError,KeyError) as e:hold(owner,str(e))
        for (owner,rid),entry in sorted(relationships.items()):
            if entry and entry["attributes"].get("Type","").endswith("/image") and (owner,rid) not in observed:
                record("image-relationship:"+owner+":"+rid,"UNMAPPED_RELATIONSHIP",{"relationship":entry,"status":"HOLD_NO_DRAWINGML_BLIP"})
                hold(owner,"Image relationship without qualified DrawingML occurrence")
        counts={k:sum(r["kind"]==k for r in records) for k in ("MEDIA","PICTURE","UNMAPPED_RELATIONSHIP")}
        receipt={"schema":SCHEMA,"source_sha256":source_sha,"declared_media":len(parts),"media_bytes_hashed":media_total,
            "counts":counts,"held_parts":holds[:MAX_RECORDS],"hold_count":len(holds),"status":"HOLD_PARTIAL" if holds else "NATIVE_PICTURE_CUSTODY_RETAINED" if records else "NO_PICTURE_MEDIA"}
        return receipt,records

def append_picture_source(result,path,context):
    if not result.success:return
    try:receipt,records=capture(path,context["source_sha256"])
    except (ValueError,ET.ParseError,KeyError,OSError,zipfile.BadZipFile) as e:
        receipt={"schema":SCHEMA,"source_sha256":context["source_sha256"],"status":"HOLD_PARTIAL","counts":{},"hold_count":1,"held_parts":[{"reason":str(e)}]}
        records=[]
    result.metadata["office_picture_source"]=receipt
    if records or receipt["hold_count"]:
        result.metadata["partial"]=True
        result.metadata.setdefault("coverage_holds",[]).append("Original picture/media custody only; visual content, transforms, alternate branches and rendering not interpreted")
    start=max((r["data"]["ordinal"] for r in result.records if r["type"]=="native_reader_record"),default=-1)+1
    result.records.extend({"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":start+i,
        "native_or_derivative_id":r["id"],"record_type":RECORD_TYPE,"raw":r,"derivative_sha256":context["source_sha256"]}} for i,r in enumerate(records))


def validate_capture(receipt,records,source_sha):
    """Validate bounded protected packet, not interpreted image content."""
    import re
    from collections import Counter
    def safe(part):return isinstance(part,str) and 0<len(part)<=4096 and not part.startswith("/") and all(x not in ("",".","..") for x in part.split("/")) and not any(c in part for c in ("\\",":","\x00"))
    def is_sha(v):return isinstance(v,str) and re.fullmatch("[0-9a-f]{64}",v) is not None
    if not isinstance(receipt,dict) or receipt.get("schema")!=SCHEMA or receipt.get("source_sha256")!=source_sha or receipt.get("status") not in ("HOLD_PARTIAL","NATIVE_PICTURE_CUSTODY_RETAINED","NO_PICTURE_MEDIA"):
        raise ValueError("Native picture source identity invalid")
    if not isinstance(records,list) or len(records)>MAX_RECORDS or len(json.dumps(records,ensure_ascii=False).encode())>MAX_OUTPUT+MAX_RECORDS*2:raise ValueError("Native picture packet exceeds budget")
    holds=receipt.get("held_parts");hc=receipt.get("hold_count")
    if type(hc) is not int or hc<0 or not isinstance(holds,list) or len(holds)!=min(hc,MAX_RECORDS) or any(not isinstance(h,dict) or not isinstance(h.get("reason"),str) for h in holds):raise ValueError("Native picture hold count invalid")
    if (hc>0)!=(receipt["status"]=="HOLD_PARTIAL"):raise ValueError("Native picture disposition invalid")
    ids=set();media={};counts=Counter()
    for row in records:
        if not isinstance(row,dict) or row.get("schema")!=SCHEMA or row.get("source_sha256")!=source_sha or row.get("can_govern_truth") is not False or not isinstance(row.get("id"),str) or row["id"] in ids or len(json.dumps(row,ensure_ascii=False).encode())>MAX_RECORD_BYTES:raise ValueError("Native picture record invalid")
        ids.add(row["id"]);kind=row.get("kind");counts[kind]+=1
        if kind=="MEDIA":
            part=row.get("part")
            if not safe(part) or row["id"]!="media:"+part or part in media or type(row.get("size")) is not int or row["size"]<0 or not is_sha(row.get("sha256")) or not str(row.get("content_type")).startswith("image/") or row.get("representation")!="ARCHIVED_BYTES_ONLY":raise ValueError("Native medium identity invalid")
            media[part]=row
        elif kind=="PICTURE":
            if not safe(row.get("part")) or not is_sha(row.get("part_sha256")) or not isinstance(row.get("path"),list) or any(type(i) is not int or i<0 for i in row["path"]) or not isinstance(row.get("rid"),str) or row.get("status") not in ("ARCHIVED_LITERAL_REFERENCE","HOLD_UNRESOLVED_OR_LINKED_REFERENCE","HOLD_ALTERNATE_BRANCH_SELECTION"):raise ValueError("Native picture occurrence invalid")
        elif kind!="UNMAPPED_RELATIONSHIP" or row.get("status")!="HOLD_NO_DRAWINGML_BLIP":raise ValueError("Unknown native picture record")
    if receipt.get("counts")!={k:counts[k] for k in ("MEDIA","PICTURE","UNMAPPED_RELATIONSHIP")} or type(receipt.get("declared_media")) is not int or receipt["declared_media"]<len(media) or type(receipt.get("media_bytes_hashed")) is not int or not sum(x["size"] for x in media.values())<=receipt["media_bytes_hashed"]<=MAX_MEDIA:raise ValueError("Native picture inventory mismatch")
    for row in records:
        if row["kind"]=="PICTURE" and row["status"]=="ARCHIVED_LITERAL_REFERENCE":
            rel=row.get("relationship")
            if row.get("media_part") not in media or not isinstance(rel,dict) or rel.get("resolved_part")!=row["media_part"] or rel.get("owner_part")!=row["part"] or (rel.get("attributes") or {}).get("Id")!=row["rid"]:raise ValueError("Native picture relationship mismatch")
    return receipt
