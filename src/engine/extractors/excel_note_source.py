"""Original OOXML authored cell notes, separate from saved cell values.
Never load external targets, run macros, treat notes as governing facts, or
conflate classic note fallback content with genuine threaded conversations.
"""
from __future__ import annotations
import hashlib,json,posixpath,re,zipfile
from xml.etree import ElementTree as E
from collections import Counter
S="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
P="{http://schemas.openxmlformats.org/package/2006/relationships}"
T="{http://schemas.openxmlformats.org/package/2006/content-types}"
NOTE_TYPE="application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml"
RECORD_TYPE="excel_authored_cell_note"
SCHEMA="serapeum.excel-note-source/v1"
MAX_PART=4*1024*1024
MAX_NOTES=20000
MAX_RECEIPT=16*1024*1024
def sha(b):return hashlib.sha256(b).hexdigest()
def _target(owner,value):
    if not value or "\\" in value or "\0" in value or ":" in value or "%" in value or "?" in value or "#" in value:
        raise ValueError("Unsupported package target syntax")
    dest=posixpath.normpath(value.lstrip("/") if value.startswith("/") else posixpath.join(posixpath.dirname(owner),value))
    if dest in (".","..") or dest.startswith("../") or dest.startswith("/"):
        raise ValueError("Package target escapes archive")
    return dest
def _relpart(owner):
    folder,fn=posixpath.split(owner)
    return posixpath.join(folder,"_rels",fn+".rels")
def _cell(ref):
    if not isinstance(ref,str) or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}",ref):return False
    letters=re.match(r"[A-Z]+",ref)[0];column=0
    for ch in letters:column=column*26+ord(ch)-64
    return column<=16384 and int(ref[len(letters):])<=1048576
def capture_notes(path,source_sha):
    receipt={"schema":SCHEMA,"source_sha256":source_sha,"status":"NOT_DECLARED","declared_parts":0,"parts":0,"note_count":0,"held_parts":[],"threaded_source_status":"NOT_DECLARED"}
    records=[]
    hold=lambda part,reason:receipt["held_parts"].append({"part":part,"reason":str(reason)[:160]})
    try:
        with zipfile.ZipFile(path) as z:
            names=set(z.namelist())
            def read(name):
                if name not in names or z.getinfo(name).file_size>MAX_PART:raise ValueError("Absent or oversized package part")
                b=z.read(name)
                from src.engine.extractors.document_preflight import validate_xml_bytes
                validate_xml_bytes(b)
                return E.fromstring(b),b
            declarations,_=read("[Content_Types].xml")
            parts=[x.get("PartName","").lstrip("/") for x in declarations if x.tag==T+"Override" and x.get("ContentType","").lower()==NOTE_TYPE]
            threads=[x.get("PartName","") for x in declarations if "threadedcomment" in x.get("ContentType","").lower()]
            receipt["declared_parts"]=len(parts)
            if threads:
                receipt["threaded_source_status"]="THREAD_RELATIONSHIP_AND_PERSONS_NOT_QUALIFIED"
                hold("threadedComments","Threaded comments and fallback notes have not been qualified as equivalent")
            if not parts:
                receipt["status"]="PARTIAL_SOURCE_HOLD" if receipt["held_parts"] else "NOT_DECLARED"
                return receipt,records
            if len(parts)!=len(set(parts)) or len(parts)>1000:raise ValueError("Ambiguous or excessive comment part declarations")
            package,_=read("_rels/.rels")
            offices=[r for r in package if r.tag==P+"Relationship" and r.get("Type")==R+"/officeDocument" and r.get("TargetMode","").lower()!="external"]
            if len(offices)!=1:raise ValueError("Workbook source relationship unavailable")
            wbpath=_target("",offices[0].get("Target"))
            wb,_=read(wbpath)
            if wb.tag!=S+"workbook":raise ValueError("Unsupported workbook namespace")
            wr,_=read(_relpart(wbpath))
            relationships=[x for x in wr if x.tag==P+"Relationship"]
            if len({x.get("Id") for x in relationships})!=len(relationships):raise ValueError("Ambiguous workbook relationship IDs")
            lookup={x.get("Id"):x for x in relationships}
            owners={}
            sheet_ids=set()
            for sheet in wb.findall(S+"sheets/"+S+"sheet"):
                sid=sheet.get("sheetId");name=sheet.get("name");rid=sheet.get("{"+R+"}id")
                if not sid or sid in sheet_ids or not name:raise ValueError("Ambiguous workbook sheet identity")
                sheet_ids.add(sid);link=lookup.get(rid)
                if link is None:raise ValueError("Workbook sheet relationship unavailable")
                if link.get("Type")!=R+"/worksheet":continue
                if link.get("TargetMode","").lower()=="external":raise ValueError("External worksheet not followed")
                owner=_target(wbpath,link.get("Target"))
                srpath=_relpart(owner)
                if srpath not in names:continue
                sr,_=read(srpath)
                rels=[x for x in sr if x.tag==P+"Relationship"]
                if len({x.get("Id") for x in rels})!=len(rels):raise ValueError("Ambiguous worksheet relationship IDs")
                for rel in rels:
                    if rel.get("Type","").lower().endswith("/threadedcomment") and not threads:
                        receipt["threaded_source_status"]="UNDECLARED_THREADED_SOURCE_HELD"
                        hold(srpath,"Threaded comment relationship requires separate qualification")
                    if rel.get("Type")!=R+"/comments":continue
                    if rel.get("TargetMode","").lower()=="external":
                        hold(srpath,"External notes relationship not followed");continue
                    part=_target(owner,rel.get("Target"))
                    if part not in parts:
                        hold(part,"Linked comment part not declared");continue
                    owners.setdefault(part,[]).append((sid,name,dict(link.attrib),owner,srpath,dict(rel.attrib)))
            owner_counts=Counter(owner[0] for vv in owners.values() for owner in vv)
            total=0
            for part in sorted(parts):
                try:
                    if len(owners.get(part,[]))!=1:raise ValueError("Comment part worksheet ownership absent or ambiguous")
                    sid,name,wl,owner,srpath,cl=owners[part][0]
                    if owner_counts[sid]!=1:raise ValueError("Multiple comment parts for same worksheet are ambiguous")
                    c,b=read(part)
                    if c.tag!=S+"comments":raise ValueError("Unsupported classic notes XML")
                    authors=c.find(S+"authors")
                    if authors is None or any(x.tag!=S+"author" or len(x) for x in authors):raise ValueError("Invalid author table")
                    a=[x.text or "" for x in authors];container=c.find(S+"commentList")
                    if container is None:raise ValueError("Missing original note list")
                    staged=[];cells=set()
                    for j,n in enumerate(container):
                        if n.tag!=S+"comment":raise ValueError("Unknown note record type")
                        ref=n.get("ref");au=n.get("authorId")
                        if not _cell(ref) or ref in cells or not isinstance(au,str) or not au.isascii() or not au.isdigit() or len(au)>9 or int(au)>=len(a):
                            raise ValueError("Invalid/competing note-cell or author identity")
                        cells.add(ref);text=n.find(S+"text")
                        if text is None:raise ValueError("Note text container absent")
                        leaves=[]
                        for item in text:
                            if item.tag==S+"t":leaves.append((item,text.tag))
                            elif item.tag==S+"r":
                                for x in item:
                                    if x.tag==S+"t":leaves.append((x,item.tag))
                                    elif x.tag!=S+"rPr":raise ValueError("Unknown rich note run")
                            else:raise ValueError("Unsupported note text structure")
                        fields={"sheet_name":name,"sheet_id":sid,"workbook_relationship":wl,"sheet_part":owner,
                               "sheet_relationship_part":srpath,"comment_relationship":cl,"comment_part":part,"comment_part_sha256":sha(b),
                               "ordinal":j,"attributes":dict(n.attrib),"author":a[int(au)],"text":"".join(x.text or "" for x,_ in leaves),
                               "text_runs":[{"tag":x.tag,"parent_tag":parent,"text":x.text,"attributes":dict(x.attrib)} for x,parent in leaves]}
                        staged.append({"schema":SCHEMA,"source_sha256":source_sha,"id":sid+":"+ref+":"+str(j),"fields":fields,
                                       "use":"LITERAL_CLASSIC_NOTE_REVIEW_ONLY","threaded_fallback_possible":bool(threads),
                                       "can_govern_truth":False})
                        if len(records)+len(staged)>MAX_NOTES:raise ValueError("Note record budget exceeded")
                    encoded=sum(len(json.dumps(row,ensure_ascii=False).encode()) for row in staged)
                    if total+encoded>MAX_RECEIPT:raise ValueError("Note source aggregate byte budget exceeded")
                    total+=encoded;records.extend(staged);receipt["parts"]+=1
                except (ValueError,KeyError,E.ParseError,TypeError,OverflowError) as e:hold(part,e)
    except (ValueError,KeyError,E.ParseError,TypeError,zipfile.BadZipFile,OSError) as e:hold("workbook",e)
    receipt["note_count"]=len(records)
    receipt["status"]="PARTIAL_SOURCE_HOLD" if receipt["held_parts"] else "CLASSIC_NOTE_SOURCE_RETAINED"
    return receipt,records
def append_notes(result,path,context):
    if not result.success:return
    receipt,notes=capture_notes(path,context["source_sha256"])
    meta=result.metadata;meta["excel_note_source"]=receipt
    holds=meta.setdefault("coverage_holds",[])
    if receipt["status"]=="CLASSIC_NOTE_SOURCE_RETAINED":
        holds[:]=[v for v in holds if v!="Workbook comments not interpreted"]
    if receipt["declared_parts"] or receipt["held_parts"]:
        holds.append("Authored Excel classic notes retained as literal source review; not governing facts or rendered/threaded interpretation.")
        if receipt["held_parts"]:holds.append("One or more authored workbook note relationships/content remain held.")
        meta["partial"]=True
    start=sum(r["type"]=="native_reader_record" for r in result.records)
    for i,n in enumerate(notes):
        result.records.append({"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":start+i,
               "native_or_derivative_id":"excel-note:"+n["id"],"record_type":RECORD_TYPE,"derivative_sha256":context["source_sha256"],"raw":n}})
def needs_backfill(info):
    return "excel_note_source" not in info and "Workbook comments not interpreted" in info.get("coverage_holds",[])
