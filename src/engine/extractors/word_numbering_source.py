"""Original Word numbering definitions and literal paragraph source links.
No displayed numbering, style inheritance, revision selection or engineering facts.
"""
from __future__ import annotations
import json,hashlib,zipfile,posixpath
from xml.etree import ElementTree as ET
from .office_chart_source import _tree
from .office_picture_source import target_part
SCHEMA="serapeum.word-numbering-source/v1"
RECORD_TYPE="word_numbering_source"
MAX_PART=4*1024*1024
MAX_INPUT=24*1024*1024
MAX_RECORD=1024*1024
MAX_TOTAL=8*1024*1024
MAX_RECORDS=4096
WNS=("http://schemas.openxmlformats.org/wordprocessingml/2006/main","http://purl.oclc.org/ooxml/wordprocessingml/main")
R="{http://schemas.openxmlformats.org/package/2006/relationships}"
def w(e,name):return e.tag in {"{"+ns+"}"+name for ns in WNS}
def attr(e,name):
    values=[e.get("{"+ns+"}"+name) for ns in WNS if e.get("{"+ns+"}"+name) is not None]
    return values[0] if len(values)==1 else None
def children(e,name):return [(i,x) for i,x in enumerate(e) if w(x,name)]
def one(seq):return seq[0] if len(seq)==1 else None
def sha(b):return hashlib.sha256(b).hexdigest()
def capture(path,source_sha):
    rows=[];holds=[];used=0;inputs=0
    def hold(part,why):holds.append({"part":part,"reason":why})
    def record(id,kind,fields):
        nonlocal used
        r={"schema":SCHEMA,"source_sha256":source_sha,"id":id,"kind":kind,"can_govern_truth":False,**fields}
        n=len(json.dumps(r,ensure_ascii=False).encode())
        if n>MAX_RECORD or len(rows)>=MAX_RECORDS or used+n>MAX_TOTAL:hold(id,"Native numbering record budget exceeded");return False
        rows.append(r);used+=n;return True
    with zipfile.ZipFile(path) as z:
        names=set(z.namelist());cache={}
        def read(n):
            nonlocal inputs
            if n not in cache:
                if n not in names or z.getinfo(n).file_size>MAX_PART or inputs+z.getinfo(n).file_size>MAX_INPUT:raise ValueError("Word numbering part missing or over byte budget")
                b=z.read(n);inputs+=len(b);cache[n]=(ET.fromstring(b),sha(b))
            return cache[n]
        def rels(owner,rp):
            root,h=read(rp);out=[];ids=set()
            for i,x in enumerate(root):
                if x.tag!=R+"Relationship":continue
                a=dict(x.attrib);role=a.get("Type","").rsplit("/",1)[-1];rid=a.get("Id")
                if rid in ids:hold(rp,"Duplicate relationship ID")
                ids.add(rid)
                dest=target_part(owner,a.get("Target","")) if a.get("TargetMode","Internal").casefold()=="internal" else None
                out.append({"role":role,"attributes":a,"part":dest,"ordinal":i,"relationship_part":rp,"relationship_part_sha256":h,"owner":owner})
            return out
        root_edges=rels("","_rels/.rels")
        root=one([r for r in root_edges if r["role"]=="officeDocument" and r["part"]])
        if not root:raise ValueError("Primary Word document relationship ambiguous or missing")
        main=root["part"];folder,leaf=posixpath.split(main);rp=posixpath.join(folder,"_rels",leaf+".rels")
        related=[r for r in rels(main,rp) if r["role"] in ("numbering","styles","header","footer","comments","footnotes","endnotes")] if rp in names else []
        for r in related:
            if r["part"] not in names:hold(rp,"External/unsafe/missing Word source relationship")
        record("numbering-relationships:"+main,"RELATIONSHIPS",{"main_part":main,"root_relationship":root,"related":related})
        defs={};defpaths={}
        for role in ("numbering","styles"):
            lst=[r for r in related if r["role"]==role]
            r=one(lst)
            if lst and not r:hold(main,"Ambiguous "+role+" relationship");continue
            if not r or not r["part"]:continue
            n=r["part"]
            try:
                t,h=read(n)
                if not w(t,role):raise ValueError("Unexpected Word "+role+" root")
                nodes=_tree(t)
                fields={"part":n,"part_sha256":h,"role":role,"nodes":nodes}
                # Standard styles expand substantially when represented as a
                # path-indexed JSON tree. Preserve existing byte limits by
                # bounded top-level chunks, not a larger per-record limit.
                small=len(json.dumps(fields,ensure_ascii=False).encode()) < MAX_RECORD-1024
                if small:
                    ok=record("numbering-definition:"+n,"DEFINITIONS",fields)
                else:
                    ok=record("numbering-definition:"+n,"DEFINITIONS",{"part":n,"part_sha256":h,"role":role,"root_tag":t.tag,"root_attributes":dict(t.attrib),"root_text":t.text,"root_tail":t.tail,"child_count":len(t),"chunked":True})
                    for i,x in enumerate(t):
                        ok=record("numbering-definition:"+n+":"+str(i),"DEFINITIONS",{"part":n,"part_sha256":h,"role":role,"path":[i],"nodes":_tree(x),"chunked":True}) and ok
                if ok:defs[role]=t;defpaths[role]=n
            except (ValueError,ET.ParseError,KeyError) as e:hold(n,str(e))
        num=defs.get("numbering");styles=defs.get("styles")
        def exact(entries,k,v):return one([(i,e) for i,e in entries if attr(e,k)==v]) if v is not None else None
        def link(numpr):
            if numpr is None:return {"status":"NO_DIRECT_NUMBERING_CONTROL"}
            ids=children(numpr,"numId");lvls=children(numpr,"ilvl")
            idnode=one(ids);lvlnode=one(lvls);nid=attr(idnode[1],"val") if idnode else None;lvl=attr(lvlnode[1],"val") if lvlnode else None
            out={"numId":nid,"ilvl":lvl,"status":"HOLD_NUMBERING_REFERENCE"}
            if nid=="0" and len(ids)==1:out["status"]="AUTHORED_NUMBERING_SUPPRESSION";return out
            if num is None or nid is None or lvl is None:return out
            instance=exact(children(num,"num"),"numId",nid)
            if not instance:return out
            ai=one(children(instance[1],"abstractNumId"));aid=attr(ai[1],"val") if ai else None
            abstract=exact(children(num,"abstractNum"),"abstractNumId",aid)
            if not abstract:return out
            level=exact(children(abstract[1],"lvl"),"ilvl",lvl)
            overrides=[(i,e) for i,e in children(instance[1],"lvlOverride") if attr(e,"ilvl")==lvl]
            out.update({"abstractNumId":aid,"definition_part":defpaths["numbering"],"instance_path":[instance[0]],"abstract_path":[abstract[0]],"level_path":[abstract[0],level[0]] if level else None,"override_paths":[[instance[0],i] for i,_ in overrides]})
            if level and len(overrides)<=1:
                out["status"]="AUTHORED_DIRECT_DEFINITION_LINK"
                if children(abstract[1],"numStyleLink") or children(abstract[1],"styleLink"):out["status"]="HOLD_STYLE_LINK_RESOLUTION"
                if overrides:out["status"]="AUTHORED_OVERRIDE_LINK_DISPLAY_HELD"
            return out
        hosts={main:root}
        for r in related:
            if r["role"] in ("header","footer","comments","footnotes","endnotes") and r["part"] in names:hosts[r["part"]]=r
        for n,r in sorted(hosts.items()):
            try:
                t,h=read(n)
                def visit(e,path):
                    if w(e,"p"):
                        pp=children(e,"pPr")
                        controls=[x for _,p in pp for x in p if w(x,"numPr") or w(x,"pStyle")]
                        if controls:
                            np=[x for x in controls if w(x,"numPr")];sp=[x for x in controls if w(x,"pStyle")]
                            sid=attr(sp[0],"val") if len(sp)==1 else None
                            sty=exact(children(styles,"style"),"styleId",sid) if styles is not None else None
                            # Source chain only. No effective style or numbering
                            # precedence is assumed. Unused default list styles
                            # must not block normal unnumbered written assertions.
                            chain=[];seen=set();entry=sty;numbered=False;chain_hold=False
                            while entry:
                                i,x=entry
                                if i in seen or len(chain)>=64:chain_hold=True;break
                                seen.add(i);controls_in_style=[p for _,pp in children(x,"pPr") for _,p in children(pp,"numPr")]
                                chain.append({"path":[i],"styleId":attr(x,"styleId"),"numPr_present":bool(controls_in_style)})
                                numbered=numbered or bool(controls_in_style)
                                parents=children(x,"basedOn")
                                if not parents:break
                                parent=one(parents)
                                entry=exact(children(styles,"style"),"styleId",attr(parent[1],"val")) if parent else None
                                if entry is None:chain_hold=True;break
                            style={"styleId":sid,"definition_part":defpaths.get("styles"),"definition_path":[sty[0]] if sty else None,"status":"AUTHORED_STYLE_LINK" if sty else "HOLD_STYLE_REFERENCE" if sp else "NO_STYLE_CONTROL"}
                            if numbered or chain_hold:style.update({"authored_based_on_chain":chain,"chain_hold":chain_hold,"numbering_in_referenced_chain":numbered})
                            l=link(np[0]) if len(np)==1 else {"status":"HOLD_DUPLICATE_NUMBERING_CONTROL" if np else "NO_DIRECT_NUMBERING_CONTROL"}
                            if l["status"].startswith("HOLD"):hold(n,"Unresolved direct numbering control")
                            if sp and not sty:hold(n,"Unresolved paragraph style control")
                            if chain_hold:hold(n,"Unresolved authored basedOn chain")
                            literal="".join(x.text or "" for _,run in children(e,"r") for _,x in children(run,"t"))
                            record("numbered-paragraph:"+n+":"+".".join(map(str,path)),"PARAGRAPH_CONTROL",{"part":n,"part_sha256":h,"path":path,"source_relationship":r,"controls":[_tree(x) for x in controls],"literal":literal,"direct_link":l,"style_link":style,"displayed_numbering":"NOT_RESOLVED","style_inheritance":"NOT_RESOLVED"})
                    for i,x in enumerate(e):visit(x,path+[i])
                visit(t,[])
            except (ValueError,ET.ParseError,KeyError) as e:hold(n,str(e))
        counts={k:sum(x["kind"]==k for x in rows) for k in ("RELATIONSHIPS","DEFINITIONS","PARAGRAPH_CONTROL")}
        receipt={"schema":SCHEMA,"source_sha256":source_sha,"counts":counts,"direct_controls":sum(x["kind"]=="PARAGRAPH_CONTROL" and x["direct_link"]["status"]!="NO_DIRECT_NUMBERING_CONTROL" for x in rows),"style_numbering_controls":sum(w(x,"numPr") for x in styles.iter()) if styles is not None else 0,"status":"HOLD_PARTIAL" if holds else "NATIVE_NUMBERING_SOURCE_RETAINED","hold_count":len(holds),"held_parts":holds[:MAX_RECORDS],"displayed_numbering":"NOT_RESOLVED","can_govern_truth":False}
        used_styles=sum(x["kind"]=="PARAGRAPH_CONTROL" and x["style_link"].get("numbering_in_referenced_chain",False) for x in rows)
        if used_styles:receipt["referenced_style_numbering"]=used_styles
        return receipt,rows

def append_numbering(result,path,context):
    if not result.success:return
    try:r,rows=capture(path,context["source_sha256"])
    except (ValueError,ET.ParseError,KeyError,OSError,zipfile.BadZipFile) as e:
        r={"schema":SCHEMA,"source_sha256":context["source_sha256"],"counts":{},"status":"HOLD_PARTIAL","hold_count":1,"held_parts":[{"reason":str(e)}],"displayed_numbering":"NOT_RESOLVED","can_govern_truth":False};rows=[]
    result.metadata["word_numbering_source"]=r
    if r.get("direct_controls") or r.get("referenced_style_numbering") or r["hold_count"]:
        result.metadata["partial"]=True
        result.metadata.setdefault("coverage_holds",[]).append("Original numbering definitions and direct paragraph controls retained; displayed numbering, style inheritance and active revisions not verified")
    start=max((x["data"]["ordinal"] for x in result.records if x["type"]=="native_reader_record"),default=-1)+1
    result.records.extend({"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":start+i,"native_or_derivative_id":x["id"],"record_type":RECORD_TYPE,"raw":x,"derivative_sha256":context["source_sha256"]}} for i,x in enumerate(rows))
