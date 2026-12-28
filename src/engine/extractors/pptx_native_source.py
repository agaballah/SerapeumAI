"""Exact authored PPTX component source trees and relationship/order custody.
No rendering, inherited styles, field recalculation or slide meaning inferred.
"""
from __future__ import annotations
import hashlib,json,posixpath,zipfile
from xml.etree import ElementTree as ET
from collections import Counter
from .office_chart_source import _tree,_owner_part
from .office_picture_source import target_part
SCHEMA="serapeum.pptx-native-source/v1"
RECORD_TYPE="pptx_native_source"
MAX_PART=4*1024*1024
MAX_INPUT=32*1024*1024
MAX_RECORD=1024*1024
MAX_TOTAL=16*1024*1024
MAX_RECORDS=4096
CT="{http://schemas.openxmlformats.org/package/2006/content-types}"
REL="{http://schemas.openxmlformats.org/package/2006/relationships}"
PNS=("http://schemas.openxmlformats.org/presentationml/2006/main","http://purl.oclc.org/ooxml/presentationml/main")
ANS=("http://schemas.openxmlformats.org/drawingml/2006/main","http://purl.oclc.org/ooxml/drawingml/main")
RNS=("http://schemas.openxmlformats.org/officeDocument/2006/relationships","http://purl.oclc.org/ooxml/officeDocument/relationships")
ROLES={"presentationml.presentation.main+xml":"PRESENTATION","presentationml.slide+xml":"SLIDE","presentationml.slideLayout+xml":"LAYOUT","presentationml.slideMaster+xml":"MASTER","presentationml.notesSlide+xml":"NOTES","presentationml.notesMaster+xml":"NOTES_MASTER","presentationml.handoutMaster+xml":"HANDOUT_MASTER"}
SHAPES=("sp","pic","grpSp","graphicFrame","cxnSp","contentPart")
def sha(b):return hashlib.sha256(b).hexdigest()
def local(tag):return tag.rsplit("}",1)[-1]
def tagin(e,ns,names):return e.tag in {"{"+s+"}"+n for s in ns for n in names}
def shape_index(root):
    out=[]
    def walk(e,path,par):
        if par is not None and tagin(par,PNS,("spTree","grpSp")) and tagin(e,PNS,SHAPES):
            identities=[];transforms=[]
            for i,x in enumerate(e):
                if tagin(x,PNS,("xfrm",)):transforms.append({"path":path+[i],"nodes":_tree(x)})
                for j,y in enumerate(x):
                    if tagin(y,PNS,("cNvPr",)):identities.append(dict(y.attrib))
                    if tagin(y,ANS,("xfrm",)):transforms.append({"path":path+[i,j],"nodes":_tree(y)})
            out.append({"path":path,"tag":e.tag,"identity":identities,"transforms":transforms})
        for i,x in enumerate(e):walk(x,path+[i],e)
    walk(root,[],None);return out

def capture(path,source_sha):
    rows=[];holds=[];used=0;inputs=0
    def hold(part,why):holds.append({"part":part,"reason":why})
    def record(id,kind,fields):
        nonlocal used
        r={"schema":SCHEMA,"source_sha256":source_sha,"id":id,"kind":kind,"can_govern_truth":False,**fields}
        n=len(json.dumps(r,ensure_ascii=False).encode())
        if n>MAX_RECORD or len(rows)>=MAX_RECORDS or used+n>MAX_TOTAL:hold(id,"Native presentation record budget exceeded");return False
        rows.append(r);used+=n;return True
    with zipfile.ZipFile(path) as z:
        names=set(z.namelist());cache={}
        def xml(n):
            nonlocal inputs
            if n not in cache:
                if n not in names or z.getinfo(n).file_size>MAX_PART or inputs+z.getinfo(n).file_size>MAX_INPUT:raise ValueError("Presentation XML missing or over byte budget")
                b=z.read(n);inputs+=len(b);cache[n]=(ET.fromstring(b),sha(b))
            return cache[n]
        ct,ch=xml("[Content_Types].xml")
        declared={}
        for e in ct:
            if e.tag!=CT+"Override":continue
            n=e.get("PartName","").lstrip("/");kind=next((v for k,v in ROLES.items() if e.get("ContentType","").endswith(k)),None)
            if kind:
                if n in declared:hold(n,"Duplicate native presentation component declaration")
                declared[n]={"role":kind,"content_type":e.get("ContentType"),"content_types_sha256":ch}
        def relationships(owner,rp):
            r,h=xml(rp);rel=[];ids=set()
            for i,e in enumerate(r):
                if e.tag!=REL+"Relationship":continue
                a=dict(e.attrib);rid=a.get("Id")
                if rid in ids:hold(rp,"Duplicate relationship ID")
                ids.add(rid)
                mode=a.get("TargetMode","Internal")
                dest=target_part(owner,a.get("Target","")) if mode.casefold()=="internal" else None
                status="EXTERNAL_NOT_FOLLOWED" if mode.casefold()=="external" else "NATIVE_TARGET_PRESENT" if dest in names else "HOLD_UNSAFE_OR_MISSING_TARGET"
                if status.startswith("HOLD"):hold(rp,"Native target missing or unsafe")
                rel.append({"owner":owner,"relationship_part":rp,"sha256":h,"ordinal":i,"attributes":a,"target_part":dest,"status":status})
            record("pptx-rel:"+rp,"RELATIONSHIPS",{"part":rp,"owner":owner,"part_sha256":h,"relationships":rel})
            return rel
        relation_by_owner={}
        try:relation_by_owner[""]=relationships("","_rels/.rels")
        except (ValueError,ET.ParseError,KeyError) as e:hold("_rels/.rels",str(e))
        for owner in sorted(declared):
            folder,leaf=posixpath.split(owner);rp=posixpath.join(folder,"_rels",leaf+".rels")
            if rp in names:
                try:relation_by_owner[owner]=relationships(owner,rp)
                except (ValueError,ET.ParseError,KeyError) as e:hold(rp,str(e))
        main=[e for e in relation_by_owner.get("",[]) if e["attributes"].get("Type","").endswith("/officeDocument") and e["target_part"] in declared and declared[e["target_part"]]["role"]=="PRESENTATION"]
        root_part=main[0]["target_part"] if len(main)==1 else None
        if root_part is None:hold("_rels/.rels","Missing/ambiguous primary presentation relationship")
        components={};node_count=0;shape_count=0;role_counts=Counter()
        for n,fields in sorted(declared.items()):
            try:
                t,h=xml(n)
                expected={"PRESENTATION":"presentation","SLIDE":"sld","LAYOUT":"sldLayout","MASTER":"sldMaster","NOTES":"notes","NOTES_MASTER":"notesMaster","HANDOUT_MASTER":"handoutMaster"}[fields["role"]]
                if not tagin(t,PNS,(expected,)):raise ValueError("Unexpected native component root")
                nodes=_tree(t);shapes=shape_index(t)
                f={"part":n,"part_sha256":h,**fields,"nodes":nodes,"shapes":shapes}
                if len(json.dumps(f,ensure_ascii=False).encode())>MAX_RECORD-1024:
                    # Preserve source tree structure across bounded top-level
                    # chunks without changing the global worker byte limits.
                    ok=record("pptx-component:"+n,"COMPONENT",{"part":n,"part_sha256":h,**fields,"root_tag":t.tag,"root_attributes":dict(t.attrib),"root_text":t.text,"root_tail":t.tail,"child_count":len(t),"node_count":len(nodes),"chunked":True})
                    for i,x in enumerate(t):
                        ok=record("pptx-component:"+n+":"+str(i),"COMPONENT_CHUNK",{"part":n,"part_sha256":h,"path":[i],"nodes":_tree(x),"shapes":[s for s in shapes if s["path"][:1]==[i]]}) and ok
                else:ok=record("pptx-component:"+n,"COMPONENT",f)
                if ok:components[n]=t;node_count+=len(nodes);shape_count+=len(shapes);role_counts[fields["role"]]+=1
            except (ValueError,ET.ParseError,KeyError) as e:hold(n,str(e))
        slide_order=[];seen=set()
        if root_part in components:
            lists=[(i,x) for i,x in enumerate(components[root_part]) if tagin(x,PNS,("sldIdLst",))]
            if len(lists)>1:hold(root_part,"Ambiguous native slide order list")
            if len(lists)==1:
                li,l=lists[0]
                for i,x in enumerate(l):
                    if not tagin(x,PNS,("sldId",)):continue
                    rids=[x.get("{"+ns+"}id") for ns in RNS if x.get("{"+ns+"}id")]
                    rid=rids[0] if len(rids)==1 else None
                    match=[r for r in relation_by_owner.get(root_part,[]) if r["attributes"].get("Id")==rid and r["attributes"].get("Type","").endswith("/slide")]
                    dest=match[0]["target_part"] if len(match)==1 else None
                    valid=dest in components and declared[dest]["role"]=="SLIDE" and x.get("id") not in seen
                    seen.add(x.get("id"))
                    if not valid:hold(root_part,"Native slide order relationship missing/ambiguous")
                    slide_order.append({"ordinal":i,"path":[li,i],"attributes":dict(x.attrib),"relationship_id":rid,"target_part":dest,"status":"AUTHORED_SLIDE_REFERENCE" if valid else "HOLD_SLIDE_REFERENCE"})
        record("pptx-slide-order:"+str(root_part),"SLIDE_ORDER",{"main_part":root_part,"slides":slide_order,"rendered_order_not_inferred":True})
        counts=dict(Counter(x["kind"] for x in rows))
        receipt={"schema":SCHEMA,"source_sha256":source_sha,"counts":counts,"declared_components":len(declared),"component_counts":dict(role_counts),"component_nodes":node_count,"shape_occurrences":shape_count,"relationship_count":sum(len(v) for v in relation_by_owner.values()),"slide_order_count":len(slide_order),"status":"HOLD_PARTIAL" if holds else "NATIVE_PRESENTATION_SOURCE_RETAINED","hold_count":len(holds),"held_parts":holds[:MAX_RECORDS],"rendered_layout":"NOT_RESOLVED","can_govern_truth":False}
    return receipt,rows

def append_pptx_source(result,path,context):
    if not result.success:return
    try:r,rows=capture(path,context["source_sha256"])
    except (ValueError,ET.ParseError,KeyError,OSError,zipfile.BadZipFile) as e:
        r={"schema":SCHEMA,"source_sha256":context["source_sha256"],"counts":{},"status":"HOLD_PARTIAL","hold_count":1,"held_parts":[{"reason":str(e)}],"rendered_layout":"NOT_RESOLVED","can_govern_truth":False};rows=[]
    result.metadata["pptx_native_source"]=r
    # Native physical source captures layout and placeholder markup, not
    # effective graphics, selected master inheritance, or displayed values.
    if r["hold_count"] or r.get("component_counts",{}).get("LAYOUT") or r.get("shape_occurrences"):
        result.metadata["partial"]=True
        result.metadata.setdefault("coverage_holds",[]).append("Native presentation components retained; displayed graphics, layout inheritance and field calculation not verified")
    start=max((x["data"]["ordinal"] for x in result.records if x["type"]=="native_reader_record"),default=-1)+1
    result.records.extend({"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":start+i,"native_or_derivative_id":x["id"],"record_type":RECORD_TYPE,"raw":x,"derivative_sha256":context["source_sha256"]}} for i,x in enumerate(rows))
