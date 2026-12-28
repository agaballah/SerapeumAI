"""Exact OOXML workbook definition and formula-source records.
No calculation, formula expansion, external dereference or macro execution.
"""
from __future__ import annotations
import hashlib,json,posixpath,zipfile
from collections import Counter,defaultdict
from xml.etree import ElementTree as ET
from .excel_note_source import _target,_relpart,_cell
from .document_preflight import validate_xml_bytes
from .pdfium_vector_evidence import canonical,digest
SCHEMA="serapeum.workbook-native-definitions/v1"
RECORD_TYPE="workbook_native_definition"
S="{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R="{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
P="{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_PART=8*1024*1024
MAX_INPUT=32*1024*1024
MAX_RECORD=128*1024
MAX_TOTAL=16*1024*1024
MAX_ROWS=100_000
MAX_RECORDS=4096
FAMILIES=("sheets","names","controls","relations","validation","formulas")
def sha(b):return hashlib.sha256(b).hexdigest()
def tree(n):return {"tag":n.tag,"attrs":dict(n.attrib),"text":n.text,"tail":n.tail,"children":[tree(x) for x in n]}
def children(x,tag):return [(i,e) for i,e in enumerate(x) if e.tag==tag]
def capture(path,source_sha):
    data={k:[] for k in FAMILIES};hashes={};holds=[];inputs=0;total=0;row_count=0
    def hold(part,reason):
        if len(holds)<1000:holds.append({"part":part,"reason":str(reason)[:180]})
    with zipfile.ZipFile(path) as z:
        members=z.namelist();parts=set(members)
        if len(members)!=len(parts):raise ValueError("Ambiguous package member identity")
        def xml(part):
            nonlocal inputs
            if part not in parts or z.getinfo(part).file_size>MAX_PART or inputs+z.getinfo(part).file_size>MAX_INPUT:raise ValueError("Workbook source XML missing or over budget")
            b=z.read(part);inputs+=len(b);validate_xml_bytes(b);hashes[part]=sha(b);return ET.fromstring(b)
        def add(k,row):
            nonlocal total,row_count
            n=len(canonical(row).encode())
            if n>MAX_RECORD-2048 or row_count>=MAX_ROWS or total+n>MAX_TOTAL:raise ValueError("Workbook native source row budget exceeded")
            data[k].append(row);row_count+=1;total+=n
        def relations(owner,rp):
            if rp not in parts:return []
            a=xml(rp);rows=[];ids=set()
            for i,n in children(a,P+"Relationship"):
                at=dict(n.attrib);rid=at.get("Id")
                if not rid or rid in ids:hold(rp,"Missing/duplicate authored relationship ID")
                ids.add(rid)
                mode=at.get("TargetMode","Internal")
                if mode.casefold()=="external":hold(rp,"External target declaration retained; not followed")
                elif mode.casefold()=="internal":
                    try:
                        if _target(owner,at.get("Target")) not in parts:hold(rp,"Missing native target")
                    except (ValueError,TypeError):hold(rp,"Unsafe native target")
                else:hold(rp,"Unknown target mode")
                row={"owner":owner,"part":rp,"path":[i],"attributes":at}
                add("relations",row);rows.append(row)
            return rows
        root=relations("","_rels/.rels")
        main=[r for r in root if r["attributes"].get("Type","").endswith("/officeDocument") and r["attributes"].get("TargetMode","Internal").casefold()=="internal"]
        if len(main)!=1:raise ValueError("Missing or ambiguous workbook source relationship")
        wb=_target("",main[0]["attributes"]["Target"]);w=xml(wb)
        if w.tag!=S+"workbook":raise ValueError("Unsupported workbook namespace")
        wrels=relations(wb,_relpart(wb));by_id=defaultdict(list)
        for r in wrels:by_id[r["attributes"].get("Id")].append(r)
        sheetlists=children(w,S+"sheets")
        if len(sheetlists)!=1:raise ValueError("Missing or ambiguous native sheet order")
        si,sl=sheetlists[0];sheets=children(sl,S+"sheet");seen=set()
        for ni,container in children(w,S+"definedNames"):
            for i,n in children(container,S+"definedName"):
                at=dict(n.attrib);local=at.get("localSheetId")
                if not at.get("name") or (local is not None and (not local.isascii() or not local.isdigit() or int(local)>=len(sheets))):
                    hold(wb,"Invalid native name or local sheet index")
                add("names",{"part":wb,"path":[ni,i],"attributes":at,"text":n.text})
        for i,n in enumerate(w):
            if n.tag in (S+"workbookPr",S+"calcPr",S+"externalReferences",S+"bookViews"):
                add("controls",{"part":wb,"path":[i],"tree":tree(n)})
        shared=defaultdict(list);formula_kinds=Counter()
        for order,(i,n) in enumerate(sheets):
            at=dict(n.attrib);rid=at.get(R+"id");refs=by_id.get(rid,[]);part=None
            if len(refs)==1 and refs[0]["attributes"].get("TargetMode","Internal").casefold()=="internal":
                try:part=_target(wb,refs[0]["attributes"]["Target"])
                except (ValueError,TypeError):pass
            if not part or part not in parts or not at.get("sheetId") or at.get("sheetId") in seen:hold(wb,"Missing, ambiguous or unsupported authored sheet target")
            seen.add(at.get("sheetId"))
            add("sheets",{"part":wb,"path":[si,i],"attributes":at,"ordinal":order,"target_part":part,"relationship_id":rid})
            if len(refs)!=1 or not refs[0]["attributes"].get("Type","").endswith("/worksheet"):continue
            if not part or part not in parts:continue
            try:ws=xml(part)
            except (ValueError,ET.ParseError,KeyError) as e:hold(part,e);continue
            if ws.tag!=S+"worksheet":hold(part,"Unexpected worksheet root");continue
            relations(part,_relpart(part))
            seen_cells=set()
            for d,sd in children(ws,S+"sheetData"):
                for r,row in children(sd,S+"row"):
                    for ci,c in children(row,S+"c"):
                        f=children(c,S+"f")
                        if not f:continue
                        ref=c.get("r")
                        if not _cell(ref) or ref in seen_cells or len(f)!=1:hold(part,"Invalid/ambiguous native formula cell identity")
                        seen_cells.add(ref)
                        for fi,formula in f:
                            fp=[d,r,ci,fi];cp=[d,r,ci];atf=dict(formula.attrib)
                            vals=[{"path":cp+[vi],"attributes":dict(v.attrib),"text":v.text} for vi,v in children(c,S+"v")]
                            if len(vals)>1:hold(part,"Ambiguous saved formula value nodes")
                            kind=atf.get("t","normal")
                            if kind=="shared":
                                formula_kinds["shared_master" if formula.text is not None else "shared_follower"]+=1
                                shared[(order,atf.get("si"))].append((ref,formula.text is not None,atf.get("ref")))
                            else:formula_kinds[kind]+=1
                            add("formulas",{"part":part,"sheet_ordinal":order,"cell_path":cp,"cell_attributes":dict(c.attrib),"formula_path":fp,"formula_attributes":atf,"formula_text":formula.text,"saved_values":vals})
            for vi,container in children(ws,S+"dataValidations"):
                for j,v in children(container,S+"dataValidation"):
                    add("validation",{"part":part,"sheet_ordinal":order,"path":[vi,j],"container_path":[vi],"container_attributes":dict(container.attrib),"tree":tree(v)})
        for (ord,si),items in shared.items():
            masters=[(ref,bounds) for ref,is_master,bounds in items if is_master]
            if si is None or len(masters)!=1 or not masters[0][1]:hold("shared:"+str(ord)+":"+str(si),"Shared formula source master absent or ambiguous; no expansion")
        external=sorted(n for n in parts if n.startswith("xl/externalLinks/") and n.endswith(".xml") and "/_rels/" not in n)
        tables=sorted(n for n in parts if n.startswith("xl/tables/") and n.endswith(".xml"))
        # These declarations are held scope, not a proof of their resolution.
        if external:
            hold(wb,"External workbook source parts retained in original, external references not resolved")
            # The local package may declare the external target in its
            # associated .rels component. Read only that original local XML;
            # never resolve the external target or evaluate external values.
            for part in external:
                try:relations(part,_relpart(part))
                except (ValueError,ET.ParseError,KeyError) as e:hold(part,e)
        if tables:hold(wb,"Native table source definitions outside this scope")
    records=[]
    for family in FAMILIES:
        batch=[];size=0;chunk=0
        def flush():
            nonlocal batch,size,chunk
            if not batch:return
            records.append({"schema":SCHEMA,"source_sha256":source_sha,"id":f"xlsx-definition:{family}:{chunk}","kind":family,"chunk":chunk,"rows":batch,"can_govern_truth":False})
            chunk+=1;batch=[];size=0
        for row in data[family]:
            n=len(canonical(row).encode())+1
            if batch and size+n>MAX_RECORD-2048:flush()
            batch.append(row);size+=n
        flush()
    if len(records)>MAX_RECORDS or sum(len(canonical(r).encode()) for r in records)>MAX_TOTAL:raise ValueError("Workbook native source packet budget exceeded")
    counts={k:len(v) for k,v in data.items()}
    receipt={"schema":SCHEMA,"source_sha256":source_sha,"status":"NATIVE_WORKBOOK_DEFINITION_SOURCE_RETAINED" if not holds else "PARTIAL_SOURCE_HOLD",
             "counts":counts,"chunks":len(records),"record_set_sha256":digest(records),"part_hashes":hashes,"formula_kinds":dict(formula_kinds),
             "shared_group_count":len(shared),"held":holds,"external_link_parts":external,"table_parts":tables,"can_govern_truth":False,
             "formula_expansion":"NOT_PERFORMED","external_targets":"NOT_FOLLOWED"}
    validate(receipt,records,source_sha)
    return receipt,records

def validate(receipt,records,source_sha):
    if (not isinstance(receipt,dict) or receipt.get("schema")!=SCHEMA or receipt.get("source_sha256")!=source_sha
        or receipt.get("can_govern_truth") is not False or receipt.get("status") not in ("NATIVE_WORKBOOK_DEFINITION_SOURCE_RETAINED","PARTIAL_SOURCE_HOLD")
        or receipt.get("formula_expansion")!="NOT_PERFORMED" or receipt.get("external_targets")!="NOT_FOLLOWED"
        or not isinstance(records,list) or len(records)>MAX_RECORDS or receipt.get("chunks")!=len(records)):
        raise ValueError("Native workbook definition receipt identity invalid")
    count=Counter();chunks=Counter();size=0;ids=set()
    for r in records:
        if not isinstance(r,dict) or r.get("schema")!=SCHEMA or r.get("source_sha256")!=source_sha or r.get("can_govern_truth") is not False or r.get("kind") not in FAMILIES or not isinstance(r.get("rows"),list):raise ValueError("Invalid native workbook definition packet")
        k=r["kind"];i=r.get("chunk");ident=r.get("id");n=len(canonical(r).encode());size+=n
        if type(i) is not int or i!=chunks[k] or ident!=f"xlsx-definition:{k}:{i}" or ident in ids or n>MAX_RECORD or not r["rows"] or any(not isinstance(x,dict) for x in r["rows"]):raise ValueError("Native workbook definition packet sequence invalid")
        chunks[k]+=1;count[k]+=len(r["rows"]);ids.add(ident)
    if size>MAX_TOTAL or sum(count.values())>MAX_ROWS or {k:count[k] for k in FAMILIES}!=receipt.get("counts") or digest(records)!=receipt.get("record_set_sha256"):raise ValueError("Incomplete or invalid native workbook definition source")
    return True

def append_definitions(result,path,context):
    if not result.success:return
    try:r,rows=capture(path,context["source_sha256"])
    except (ValueError,ET.ParseError,KeyError,OSError,zipfile.BadZipFile) as e:
        r={"schema":SCHEMA,"source_sha256":context["source_sha256"],"status":"SOURCE_DEFINITIONS_HELD","reason":str(e)[:180],"counts":{},"chunks":0,"can_govern_truth":False};rows=[]
    result.metadata["workbook_native_definitions"]=r
    if r["status"]!="NATIVE_WORKBOOK_DEFINITION_SOURCE_RETAINED":
        result.metadata["partial"]=True;result.metadata.setdefault("coverage_holds",[]).append("Native workbook definition scope partially held; original retained")
    start=max((x["data"]["ordinal"] for x in result.records if x["type"]=="native_reader_record"),default=-1)+1
    result.records.extend({"type":"native_reader_record","data":{"run_id":context["run_id"],"ordinal":start+i,"native_or_derivative_id":x["id"],"record_type":RECORD_TYPE,"raw":x,"derivative_sha256":context["source_sha256"]}} for i,x in enumerate(rows))
