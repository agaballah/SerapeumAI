"""Bounded U04 reconciliation of one explicitly mapped DXF closed planar outline and issued BOQ row.

Read-only verified current archives. No semantic takeoff, quantity certification,
or implicit specification equivalence. The engineer selects the item/entity;
the application proves exact source identity, units, and arithmetic.
"""
import json
import re
from decimal import Decimal
from pathlib import Path
from src.application.services.engineering_context import get_engineering_context,validate_current_context,require_same_context
from src.application.services.engineering_request import EngineeringRequest
from src.application.services.file_inspector_presentation import verified_inspector_archive
from src.application.services.procedure_catalog import status as procedure_status
from src.infra.persistence.original_archive import sha256_file

UNITS={1:("in",Decimal("0.0254")),2:("ft",Decimal("0.3048")),4:("mm",Decimal("0.001")),5:("cm",Decimal("0.01")),6:("m",Decimal("1"))}
COMMAND=re.compile(r'^\s*(?:compare|check|reconcile)\s+BOQ\s+item\s+"([^"\r\n]+)"\s+in\s+"([^"\r\n]+\.xlsx)"\s+sheet\s+"([^"\r\n]+)"\s+against\s+"([^"\r\n]+\.dxf)"\s+handle\s+([0-9A-Fa-f]+)\s+and\s+specification\s+"([^"\r\n]+\.txt)"\s*\.?\s*$',re.I)

def boq_intent(query):
    return bool(re.search(r"\b(?:compare|check|reconcile)\b.*\bboq\b|\bboq\b.*\b(?:compare|check|reconcile)\b",query,re.I))

def _source(db,project_id,name,ext):
    rows=[dict(r) for r in db.execute("""SELECT fv.* FROM file_versions fv JOIN file_registry fr ON fr.file_id=fv.file_id
        WHERE fr.project_id=? ORDER BY fv.imported_at DESC,fv.rowid DESC""",(project_id,)).fetchall()]
    groups={}
    for r in rows:groups.setdefault(r["file_id"],r)
    norm=lambda x:str(x).replace("\\","/").casefold()
    exact=[r for r in groups.values() if norm(r["source_path"])==norm(name)]
    matches=exact or [r for r in groups.values() if Path(norm(r["source_path"])).name==norm(name)]
    if len(matches)!=1:raise ValueError("Exact current source not found or ambiguous: "+name)
    row=matches[0]
    if str(row["file_ext"]).lower().lstrip(".")!=ext or not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(project_id,row["source_path"],row["sha256"])).fetchone():
        raise ValueError("Latest registered source is not current: "+name)
    status=db.execute("SELECT status FROM extraction_runs WHERE file_version_id=? ORDER BY rowid DESC LIMIT 1",(row["file_version_id"],)).fetchone()
    if not status or status[0]!="SUCCESS":raise ValueError("Incomplete native extraction: "+name)
    archive=verified_inspector_archive(db,row)
    if archive.stat().st_size>100*1024*1024:raise ValueError("Source exceeds bounded comparison size.")
    return row,archive

def _identity(row,field,location,quote):
    return {"field":field,"source_path":row["source_path"],"file_version_id":row["file_version_id"],
            "source_sha256":row["sha256"],"archive_relpath":row["archive_relpath"],"location":location,"quote":quote,"classification":"NATIVE_SOURCE_UNCERTIFIED"}

def _positive(value):
    if type(value) not in (int,float,Decimal):raise ValueError("Quantity must be an explicit native number, not formula or text.")
    n=Decimal(str(value))
    if not n.is_finite() or n<=0:raise ValueError("Missing or invalid positive quantity")
    return n

def _boq(archive,sheet,item):
    from openpyxl import load_workbook
    with archive.open("rb") as source:
        book=load_workbook(source,read_only=True,data_only=False)
        try:
            if sheet not in book.sheetnames:raise ValueError("Named BOQ worksheet missing")
            ws=book[sheet]
            if ws.max_row is None or ws.max_row>10000 or ws.max_column is None or ws.max_column>100:raise ValueError("BOQ exceeds bounded review scope.")
            rows=ws.iter_rows(values_only=True)
            headers=next(rows,())
            names=("item","description","unit","quantity")
            norm=[str(x or "").strip().casefold() for x in headers]
            if any(norm.count(n)!=1 for n in names):raise ValueError("BOQ header requires one Item, Description, Unit, Quantity column.")
            cols=[norm.index(n) for n in names]
            matches=[(num,[row[c] for c in cols]) for num,row in enumerate(rows,2) if str(row[cols[0]])==item]
            if len(matches)!=1:raise ValueError("BOQ item missing or duplicated.")
            num,values=matches[0]
            if not isinstance(values[1],str) or not values[1].strip():raise ValueError("Missing BOQ description")
            unit=str(values[2]).strip().casefold().replace("²","2")
            if unit not in ("m2","mm2","cm2","ft2"):raise ValueError("BOQ item has unsupported or incompatible area unit.")
            from openpyxl.utils import get_column_letter
            return values[1],unit,_positive(values[3]),[f"{sheet}!{get_column_letter(c+1)}{num}" for c in cols]
        finally:book.close()

def _spec(archive,item,description):
    prefix="ITEM "+item+": "
    lines=[(n,v) for n,v in enumerate(archive.read_text(encoding="utf-8-sig").splitlines(),1) if v.startswith(prefix)]
    if len(lines)!=1 or lines[0][1][len(prefix):]!=description:
        raise ValueError("Specification item missing, duplicated or description differs; equivalence not established.")
    return lines[0]

def _rectangle(archive,item,handle):
    import ezdxf
    drawing=ezdxf.readfile(str(archive))
    code=int(drawing.header.get("$INSUNITS",0))
    if code not in UNITS:raise ValueError("Missing or unsupported explicit DXF insertion units.")
    entities=[e for e in drawing.modelspace() if str(e.dxf.handle).upper()==handle.upper()]
    if len(entities)!=1:raise ValueError("Explicit modelspace entity handle missing or ambiguous.")
    ent=entities[0]
    if ent.dxftype()!="LWPOLYLINE" or not ent.closed or ent.dxf.layer!=item or tuple(ent.dxf.extrusion)!=(0,0,1) or ent.dxf.elevation!=0 or ent.dxf.get("const_width",0)!=0:
        raise ValueError("Only closed planar modelspace polylines on the exact item layer are qualified.")
    from src.engine.quantity.openqto_polygon import straight_closed_polyline
    geometry=straight_closed_polyline(ent)
    pts=[tuple(Decimal(v) for v in p) for p in geometry["source_vertices"]]
    xs=sorted({p[0] for p in pts});ys=sorted({p[1] for p in pts})
    rectangle=(len(pts)==4 and len(xs)==2 and len(ys)==2
        and set(pts)=={(x,y) for x in xs for y in ys}
        and all((a[0]==b[0])!=(a[1]==b[1]) for a,b in zip(pts,pts[1:]+pts[:1])))
    width,height=(xs[1]-xs[0],ys[1]-ys[0]) if rectangle else (None,None)
    return UNITS[code],width,height,geometry["area_raw"],geometry["source_vertices"]


def _current_check(db,project_id,ctx,inputs):
    if get_engineering_context(db,project_id)!=ctx:raise ValueError("Engineering context changed; regenerate.")
    for i in inputs:
        row,_=_source(db,project_id,i["source_path"],Path(i["source_path"]).suffix.lower().lstrip("."))
        if (row["file_version_id"],row["sha256"],row["archive_relpath"])!=(i["file_version_id"],i["source_sha256"],i["archive_relpath"]):
            raise ValueError("Source revision changed; regenerate.")

def _export(db,run_id,headers,values,inputs):
    from openpyxl import Workbook,load_workbook
    root=Path(db.root_dir).resolve()
    folder=root/"engineering_work_products"
    folder.mkdir(exist_ok=True)
    if folder.resolve().parent!=root or folder.is_symlink():raise ValueError("Unsafe work product folder.")
    output=folder/(run_id+".xlsx")
    if output.exists():raise ValueError("Work product already exists.")
    wb=Workbook();ws=wb.active;ws.title="BOQ review";ws.append(headers);ws.append(values)
    evidence=wb.create_sheet("Source evidence")
    evidence.append(["Role","Source","Version","SHA256","Location","Exact evidence"])
    for i in inputs:evidence.append([i[k] for k in ("field","source_path","file_version_id","source_sha256","location","quote")])
    # Literal evidence, never executable spreadsheet formula.
    for sheet in wb:
        for row in sheet:
            for cell in row:
                if isinstance(cell.value,str):cell.data_type="s"
    try:
        with output.open("xb") as f:wb.save(f)
        checked=load_workbook(output,read_only=True,data_only=False)
        try:
            if list(checked["BOQ review"].values)!=[tuple(headers),tuple(values)] or len(list(checked["Source evidence"].values))!=len(inputs)+1:
                raise ValueError("Independent workbook read-back failed.")
        finally:checked.close()
        return {"relative_path":output.relative_to(root).as_posix(),"sha256":sha256_file(output)}
    except Exception:
        output.unlink(missing_ok=True);raise
    finally:wb.close()

def run_boq_workflow(db,global_db,project_id,query):
    task=EngineeringRequest(db,project_id,query,journey="U04",intent="BOQ_RECONCILIATION",
        deliverable="Single explicit drawing/specification/BOQ item comparison",allowed_tools=("unit_conversion.local","quantity_formula.local","calculator.local"),max_calls=5)
    ctx=get_engineering_context(db,project_id);inputs=[];result=None;tool_results=[];workbook=None
    geometry_basis=None
    def finish(state,reason):
        payload={"run_id":task.run_id,"project_id":project_id,"engineering_context":ctx,"phase":(ctx or {}).get("stage"),
                 "formula_id":"U04 native outline BOQ review","geometry_basis":geometry_basis,"state":state,"reason":reason,"inputs":inputs,"references":[],
                 "tool_results":tool_results,"result":result if state=="PROPOSED" else None,"can_govern_truth":False}
        task.finish(state,payload,classification="PROVISIONAL_CALCULATION" if state=="PROPOSED" else "UNRESOLVED",holds=[reason] if state=="HOLD" else task.data.get("authority_holds",[]))
        answer=reason
        if state=="PROPOSED":answer+="\n"+result["summary"]+"\nSeparate review workbook: "+result["workbook"]["relative_path"]
        return {"answer":answer,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":payload,
             "citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"],"authority":"support_only"} for i in inputs]}
    if not validate_current_context(ctx):return finish("HOLD","Configure Engineering context first.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    match=COMMAND.fullmatch(query)
    if not match:return finish("HOLD",'Specify exact sources: Compare BOQ item "A1" in "BOQ.xlsx" sheet "BOQ" against "Plan.dxf" handle ABC and specification "Spec.txt".')
    item,boq,sheet,dxf,handle,spec=match.groups()
    task.advance("METHOD_SELECTED",method={"procedure":"U04","algorithm":"OpenQTO native straight polygon and exact item reconciliation v2"})
    try:
        br,ba=_source(db,project_id,boq,"xlsx");dr,da=_source(db,project_id,dxf,"dxf");sr,sa=_source(db,project_id,spec,"txt")
        description,boq_unit,issued,locations=_boq(ba,sheet,item)
        line,contents=_spec(sa,item,description)
        (drawing_unit,factor),width,height,shoelace,points=_rectangle(da,item,handle)
        from src.engine.quantity.openqto_polygon import OPENQTO_REVISION
        geometry_basis={"kernel":"OpenQTO 0.0.1 straight closed polyline","revision":OPENQTO_REVISION,
                        "shape":"RECTANGLE" if width is not None else "SIMPLE_POLYGON",
                        "item":item,"handle":handle.upper(),"unit":drawing_unit,"raw_area":str(shoelace)}
        inputs.extend([_identity(br,"issued BOQ","; ".join(locations),f"{item} | {description} | {issued} {boq_unit}"),
                       _identity(sr,"specification",f"Line {line}",contents),
                       _identity(dr,"drawing",f"Modelspace handle {handle.upper()}, layer {item}",json.dumps({"vertices":points,"unit":drawing_unit}))])
        method=procedure_status(db,global_db,project_id,"U04") if global_db else {"state":"HOLD","holds":["No professional reference library"]}
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority=method["state"],authority_holds=method["holds"])
        task.advance("EXECUTING")
        def call(tool,args,key):
            _current_check(db,project_id,ctx,inputs)
            response=task.execute(tool,args);tool_results.append(response)
            return Decimal(response["tool_response"]["result"][key])
        if width is not None:
            dims=[call("unit_conversion.local",{"value":str(v),"from_unit":drawing_unit,"to_unit":"m","dimension":"length"},"converted_value") for v in (width,height)]
            measured=call("quantity_formula.local",{"formula_id":"rectangle_area","inputs":{"length":str(dims[0]),"width":str(dims[1])}},"computed_result")
            if dims!=[width*factor,height*factor]:
                raise ValueError("Independent dimension conversion check failed.")
        else:
            measured=call("unit_conversion.local",{"value":str(shoelace),"from_unit":drawing_unit+"2","to_unit":"m2","dimension":"area"},"converted_value")
        issued_m2=call("unit_conversion.local",{"value":str(issued),"from_unit":boq_unit,"to_unit":"m2","dimension":"area"},"converted_value")
        difference=call("calculator.local",{"operation":"subtract","inputs":[str(measured),str(issued_m2)]},"computed_result")
        factors={"m2":Decimal(1),"mm2":Decimal("0.000001"),"cm2":Decimal("0.0001"),"ft2":Decimal("0.09290304")}
        if measured!=shoelace*factor*factor or issued_m2!=issued*factors[boq_unit] or difference!=measured-issued_m2:
            raise ValueError("Independent geometry, units or arithmetic check failed.")
        _current_check(db,project_id,ctx,inputs)
        fmt=lambda n:format(n.normalize(),"f")
        classification="POTENTIAL_QUANTITY_DIFFERENCE" if difference else "NUMERIC_MATCH_ONLY"
        headers=["Item","Description","Measured m2","Issued m2","Measured minus issued m2","Status","Authority"]
        values=[item,description,fmt(measured),fmt(issued_m2),fmt(difference),classification,"Review only; not certified scope or takeoff."]
        workbook=_export(db,task.run_id,headers,values,inputs)
        _current_check(db,project_id,ctx,inputs)
        task.advance("CHECKED",checks=[{"check":"exact current sources and native item mapping","status":"PASS"},{"check":"independent shoelace and unit/difference oracle","status":"PASS"},{"check":"literal workbook read-back","status":"PASS"},{"check":"scope and method applicability","status":"REVIEW_ONLY"}])
        result={"summary":f"Measured {fmt(measured)} m²; issued {fmt(issued_m2)} m²; difference {fmt(difference)} m²; {classification}.",
                "item":item,"measured_m2":fmt(measured),"issued_m2":fmt(issued_m2),"difference_m2":fmt(difference),"classification":classification,"workbook":workbook,"can_govern_truth":False}
    except Exception as exc:
        if workbook:
            path=Path(db.root_dir)/workbook["relative_path"]
            if path.is_file() and sha256_file(path)==workbook["sha256"]:path.unlink()
        return finish("HOLD",str(exc))
    return finish("PROPOSED","Explicit item comparison only. Engineer must verify scope, measurement technique and applicability; no original BOQ modification.")

def review_boq_workflow(db,project_id,run_id,decision,note,*,global_db=None):
    if decision not in ("APPROVE","REJECT","REVISE") or not str(note).strip():raise ValueError("Specify review decision and reason.")
    if db.project_id and db.project_id!=project_id:raise ValueError("Wrong project.")
    row=db.execute("SELECT state,payload_json FROM engineering_work_runs WHERE project_id=? AND run_id=?",(project_id,run_id)).fetchone()
    if not row or row[0]!="PROPOSED":raise ValueError("No proposed BOQ comparison.")
    work=json.loads(row[1])
    if work.get("request_envelope",{}).get("journey")!="U04":raise ValueError("Wrong review route.")
    with db.transaction() as conn:
        if decision=="APPROVE":
            from src.application.services.engineering_review_state import validate_current_work,require_approval_eligible
            require_approval_eligible(conn,project_id,run_id)
            validate_current_work(db,global_db,project_id,"",work)
            require_same_context(conn,project_id,work["engineering_context"])
        conn.execute("INSERT INTO engineering_work_reviews(run_id,project_id,decision,note,created_at) VALUES (?,?,?,?,?)",(run_id,project_id,decision,str(note).strip(),db._ts()))
    return {"run_id":run_id,"decision":decision,"note":note,"can_govern_truth":False}


def validate_saved_boq(db,project_id,work):
    """Recompute archived native geometry and BOQ arithmetic before approval/export."""
    result=work["result"]
    row=db.execute("SELECT query FROM engineering_work_runs WHERE project_id=? AND run_id=?",
                   (project_id,work["run_id"])).fetchone()
    match=COMMAND.fullmatch(row[0]) if row else None
    if not match:
        raise ValueError("Saved BOQ source selection unavailable.")
    item,boq,sheet,dxf,handle,spec=match.groups()
    br,ba=_source(db,project_id,boq,"xlsx");dr,da=_source(db,project_id,dxf,"dxf");sr,sa=_source(db,project_id,spec,"txt")
    description,boq_unit,issued,locations=_boq(ba,sheet,item)
    line,contents=_spec(sa,item,description)
    (drawing_unit,factor),width,height,area,points=_rectangle(da,item,handle)
    inputs=[_identity(br,"issued BOQ","; ".join(locations),f"{item} | {description} | {issued} {boq_unit}"),
            _identity(sr,"specification",f"Line {line}",contents),
            _identity(dr,"drawing",f"Modelspace handle {handle.upper()}, layer {item}",json.dumps({"vertices":points,"unit":drawing_unit}))]
    if inputs!=work["inputs"]:
        raise ValueError("Saved BOQ geometry or source evidence changed.")
    from src.engine.quantity.openqto_polygon import OPENQTO_REVISION
    basis={"kernel":"OpenQTO 0.0.1 straight closed polyline","revision":OPENQTO_REVISION,
           "shape":"RECTANGLE" if width is not None else "SIMPLE_POLYGON",
           "item":item,"handle":handle.upper(),"unit":drawing_unit,"raw_area":str(area)}
    if (work.get("geometry_basis") is not None and work["geometry_basis"]!=basis
            or work.get("geometry_basis") is None and width is None):
        raise ValueError("Saved quantity geometry basis differs from the exact source.")
    measured=area*factor*factor
    issued_m2=issued*{"m2":Decimal(1),"mm2":Decimal("0.000001"),"cm2":Decimal("0.0001"),"ft2":Decimal("0.09290304")}[boq_unit]
    if (Decimal(result["measured_m2"])!=measured or Decimal(result["issued_m2"])!=issued_m2
            or Decimal(result["difference_m2"])!=measured-issued_m2 or result["item"]!=item):
        raise ValueError("Saved quantity result differs from recomputed native evidence.")
