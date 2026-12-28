"""Approved complete selected exterior-door workgroup review.

Uses existing source schedule, native vector and exact text receipts. Engineer
selects the physical occurrence geometry; model only selects the approved
procedure. Written nominal W×H takes precedence over drawing scale. No rough
opening, wall deduction, payment or certified quantities are inferred.
"""
from collections import Counter
from decimal import Decimal
import hashlib,json,math,re
from src.application.services.drawing_schedule_review import reconcile,_strokes,_bbox,_box,_contains,_closed_enclosures
from src.application.services.drawing_note_review import _oriented_labels
from src.application.services.pdf_drawing_source_review import source_frame
from src.application.services.pdfium_raw_text_review import locate_native_quote
from src.application.services.drawing_quantity_inputs import _explicit_dimension_mm
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository

KIND="PDF_NATIVE_DOOR_WORKGROUP_REVIEW"
FACT_TYPE="project.observation.door_workgroup"
METHOD="SELECTED_EXTERIOR_DOOR_NOMINAL_WORKGROUP_V1"
ODOT_SHA="c4a835fb7377d98ba855c80f571f46c5d8ec728d8463d433792b4d91842cc932"

def _value(v):return format(Decimal(v).normalize(),"f")

def _geometry(strokes,selected):
    """Explicit source edge selection, no nearest-line or automatic scaling."""
    if not isinstance(selected,list) or len(selected)!=len(set(selected)) or not selected:raise ValueError("Distinct exact source strokes required.")
    index={str(o):p for o,p in strokes};out=[]
    for occ in selected:
        pts=index.get(str(occ))
        if not pts or len(pts)!=2 or math.dist(*pts)<1:raise ValueError("Selected exact straight source stroke missing.")
        out.append({"occurrence":str(occ),"points":pts})
    return out

def _rectangle(strokes,selected):
    if len(selected)!=4:raise ValueError("Select left, right, top and bottom authored strokes.")
    lines=_geometry(strokes,selected)
    vertical,horizontal=[],[]
    for line in lines:
        a,b=line["points"]
        if abs(a[0]-b[0])<=.15:vertical.append(((a[0]+b[0])/2,sorted([a[1],b[1]])))
        elif abs(a[1]-b[1])<=.15:horizontal.append(((a[1]+b[1])/2,sorted([a[0],b[0]])))
        else:raise ValueError("Nonorthogonal selected door elevation boundary.")
    if len(vertical)!=2 or len(horizontal)!=2:raise ValueError("Selected boundary does not have four orthogonal sides.")
    vertical.sort();horizontal.sort();x0,x1=[v[0] for v in vertical];y0,y1=[h[0] for h in horizontal]
    if min(x1-x0,y1-y0)<5 or any(v[1][0]>y0+.15 or v[1][1]<y1-.15 for v in vertical) or any(h[1][0]>x0+.15 or h[1][1]<x1-.15 for h in horizontal):raise ValueError("Selected door elevation boundary does not close against all sides.")
    return [x0,y0,x1,y1],lines

def _overlaps(a,b):return min(a[2],b[2])-max(a[0],b[0])>.15 and min(a[3],b[3])-max(a[1],b[1])>.15

def _all_ids(text,box,ids):
    found={}
    for rot in (0,90,180,270):
        for l in _oriented_labels(text["characters"],box,rot,max_groups=10000,max_text=200000):
            if l["literal"].strip() in ids:
                found.setdefault(tuple(l["source_char_range"]),{**l,"label_rotation":rot})
    return list(found.values())

def _adjacent(a,b):
    if _contains(a,b,.15):return True
    for axis in range(2):
        span=min(a[axis+2],b[axis+2])-max(a[axis],b[axis])
        gap=max(a[1-axis]-b[3-axis],b[1-axis]-a[3-axis],0)
        if span>0 and gap<=30:return True
    return False

def _plan_geometry(s,ps,pv,view,used_p):
    plan=_box(s["plan_bbox"],pv["page_frame"]["box"]);pline=_geometry(ps,s["plan_strokes"])
    if not _contains(view,plan,.15) or len(pline)<2 or any(not _contains(plan,_bbox(z["points"]),.15) for z in pline):raise ValueError("Selected physical plan strokes outside selected region.")
    if any(_overlaps(plan,b) for b in used_p):raise ValueError("Selected physical plan regions overlap.")
    return plan,pline

def snapshot(db,selection):
    if isinstance(selection,dict) and selection.get("layout_class")=="DISPLAY_TYPE_COUNT_V1":
        from src.application.services.drawing_type_count_review import snapshot as type_snapshot
        return type_snapshot(db,selection)
    keys={"kind","schedule","elevation_page","elevation_views","size_column","type_column","reviewed_workgroup","selected_instances","notes"}
    v2=isinstance(selection,dict) and selection.get("layout_class")=="EXPLICIT_MULTI_VIEW_SCOPE_V2"
    if v2:keys|={"layout_class","schedule_title","scope_exclusions","duplicate_id_enclosure_class"}
    if not isinstance(selection,dict) or set(selection)!=keys or selection["kind"]!=KIND or selection["reviewed_workgroup"]!="EXTERIOR_DOORS":raise ValueError("Select the complete reviewed exterior door workgroup.")
    sel=selection["schedule"];vid=sel["file_version_id"];page=sel["page"];ep=selection["elevation_page"]
    if ep==page and not v2:raise ValueError("Select the distinct relevant exterior elevation source page.")
    pf=source_frame(db,vid,page);_,pv,pt=pf
    schedule=reconcile(db,sel,_validated_frame=pf)
    row,ev,et=pf if ep==page else source_frame(db,vid,ep)
    if ev["page_frame"]["rotation"]!=0:raise ValueError("Rotated native elevation source not qualified.")
    ps=list(_strokes(pv["paths"]));es=list(_strokes(ev["paths"]))
    headings=[" ".join(x["literal"] for x in h) for h in schedule["column_header_labels"]]
    sc,tc=selection["size_column"],selection["type_column"]
    if v2:
        title=selection["schedule_title"]
        title_loc=locate_native_quote(pt,title) if isinstance(title,str) else {}
        header=_box(sel["header_bbox"],pv["page_frame"]["box"])
        title_region=[header[0],header[1],header[2],header[3]+50]
        if not isinstance(title,str) or "DOOR SCHEDULE" not in title.upper() or title_loc.get("status")!="EXACT_NATIVE_QUOTE" or any(not _contains(title_region,b,.15) for b in title_loc.get("regions_user_points",[])):raise ValueError("Exact authored door schedule title adjacent to selected grid required.")
    if any(type(i) is not int or not 0<=i<len(headings) for i in (sc,tc)) or ("DOOR" not in headings[sel["id_column"]].upper() and not (v2 and headings[sel["id_column"]].upper().strip()=="NUMBER")) or "SIZE" not in headings[sc].upper() or not re.search(r"WxHxT",headings[sc],re.I) or "TYPE" not in headings[tc].upper() or sc==tc:
        raise ValueError("Selected source schedule must explicitly identify door instance, width/height/thickness and type columns.")
    views=selection["elevation_views"]
    if not isinstance(views,list) or len(views)!=4 or len({x["name"] for x in views})!=4:raise ValueError("Select all four distinct exterior elevation views.")
    viewboxes={};captions={};tags={}
    ids=Counter(q["id"] for q in schedule["rows"])
    for v in views:
        name=v["name"]
        if set(v)!=({"name","bbox","caption"} if v2 else {"name","bbox"}) or not re.fullmatch(r"(?:NORTH|SOUTH|EAST|WEST) ELEVATION",name,re.I):raise ValueError("Identify four titled exterior views.")
        box=_box(v["bbox"],ev["page_frame"]["box"])
        if any(_overlaps(box,b) for b in viewboxes.values()):raise ValueError("Exterior view selections overlap.")
        if v2 and ep==page and any(_overlaps(box,_box(sel[k],pv["page_frame"]["box"])) for k in ("view_bbox","table_body_bbox","header_bbox")):raise ValueError("Selected source views overlap.")
        viewboxes[name]=box
        label=v["caption"] if v2 else name
        if v2 and ("ELEVATION" not in label.upper() or name.split()[0] not in label.upper()):raise ValueError("Explicit cardinal elevation title required.")
        caption=locate_native_quote(et,label)
        if caption.get("status")!="EXACT_NATIVE_QUOTE" or (v2 and any(not _contains(box,b,.15) for b in caption.get("regions_user_points",[]))):raise ValueError("Exact exterior view caption not found in selected view.")
        captions[name]=caption
        for l in (_all_ids(et,box,ids) if v2 else _oriented_labels(et["characters"],box,0,max_groups=10000,max_text=200000)):
            if l["literal"].strip() in ids:
                tags.setdefault(l["literal"].strip(),[]).append({"view":name,**l})
    instances=selection["selected_instances"]
    if not isinstance(instances,list) or len(instances)>100 or len({q["id"] for q in instances})!=len(instances) or any(q["id"] not in ids for q in instances):raise ValueError("Duplicate or unlisted physical occurrence selection; reconcile source scope.")
    chosen={q["id"]:q for q in instances};outputs=[];inputs=[];used_b=[];used_p=[]
    exclusions={};plan_tags={}
    plan_view=_box(sel["view_bbox"],pv["page_frame"]["box"])
    if v2:
        ex=selection["scope_exclusions"]
        if not isinstance(ex,list) or len(ex)>100 or any(not isinstance(x,dict) or set(x)!={"id","plan_bbox","plan_strokes","tag_bbox","scope"} or x["scope"]!="INTERIOR_SELECTED_ROOM_DOOR" or x["id"] not in ids or x["id"] in chosen for x in ex) or len({x["id"] for x in ex})!=len(ex):raise ValueError("Explicit distinct interior scope exclusions required.")
        exclusions={x["id"]:x for x in ex}
        for tag in _all_ids(pt,plan_view,ids):plan_tags.setdefault(tag["literal"].strip(),[]).append(tag)
    common={"source_path":row["source_path"],"file_version_id":vid,"source_sha256":row["sha256"],"archive_relpath":row["archive_relpath"],"classification":"SELECTED_DRAWING_REVIEW_ONLY"}
    if v2:
        inputs.append({**common,"field":"Schedule title","location":f"Physical page {page} | native chars {title_loc['char_start']}-{title_loc['char_end_exclusive']}","quote":title})
        for view,cap in captions.items():inputs.append({**common,"field":"Selected exterior view "+view,"location":f"Physical page {ep} | native chars {cap['char_start']}-{cap['char_end_exclusive']}","quote":next(v["caption"] for v in views if v["name"]==view)})
    for q in schedule["rows"]:
        ident=q["id"];cells=[c["literal"] for c in q["cells"]];s=chosen.get(ident);hits=tags.get(ident,[])
        rec={"id":ident,"schedule_cells":cells,"type":cells[tc],"size_literal":cells[sc],"plan_locations":q["plan_occurrences"],"elevation_tag_locations":hits,"status":"HOLD_PHYSICAL_OCCURRENCE_OR_SIZE","hold":None,"count":None,"nominal_face_area_m2":None,"width_mm":None,"height_mm":None,"geometry":None}
        inputs.append({**common,"field":"Schedule "+ident,"location":f"Physical page {page} | cell boxes {[c['bbox_user_points'] for c in q['cells']]}","quote":" | ".join(cells)})
        try:
            if v2:
                reviewed=exclusions.get(ident) or s
                all_tags=plan_tags.get(ident,[])
                rec["all_plan_literal_candidates"]=all_tags
                if not reviewed:raise ValueError("Exact selected plan occurrence required.")
                box=_box(reviewed["tag_bbox"],pv["page_frame"]["box"])
                q={**q,"plan_occurrences":[tag for tag in all_tags if _contains(box,tag["bbox_user_points"],.15)]}
                rec["plan_locations"]=q["plan_occurrences"]
                if ids[ident]!=1 or not _contains(plan_view,box,.15) or len(q["plan_occurrences"])!=1:raise ValueError("Exact unique selected source plan ID required.")
                if len(all_tags)>1:
                    # An explicitly reviewed drawing symbol convention, not
                    # a universal semantic declaration. Distinguish literal
                    # room numbers with a different enclosure geometry.
                    tag=q["plan_occurrences"][0]
                    rings=_closed_enclosures(ps,tag)
                    if selection["duplicate_id_enclosure_class"]!="NONRECTANGULAR_CLOSED_TAG":raise ValueError("Repeated source ID requires explicit reviewed tag enclosure class.")
                    compatible=[]
                    for ring in rings:
                        edges=_geometry(ps,ring["stroke_occurrences"])
                        if any(abs(e["points"][0][0]-e["points"][1][0])>.15 and abs(e["points"][0][1]-e["points"][1][1])>.15 for e in edges):compatible.append(ring)
                    if len(compatible)!=1:raise ValueError("Repeated literal selected tag does not match the explicitly reviewed distinct tag geometry.")
                    tag["reviewed_enclosure"]=compatible[0]
                if ident in exclusions:
                    if hits:raise ValueError("Proposed interior exclusion also has exterior elevation tag.")
                    ex=exclusions[ident];plan,pline=_plan_geometry(ex,ps,pv,plan_view,used_p)
                    if not _adjacent(plan,q["plan_occurrences"][0]["bbox_user_points"]):raise ValueError("Interior plan ID not adjacent to selected source region.")
                    used_p.append(plan);rec.update(status="EXCLUDED_INTERIOR_SCOPE_REVIEW_ONLY",geometry={"plan_bbox_user_points":plan,"plan_strokes":pline})
                    inputs.append({**common,"field":"Selected interior exclusion "+ident,"location":f"Physical page {page} | selected native strokes {ex['plan_strokes']} | tag chars {q['plan_occurrences'][0]['source_char_range']}","quote":ident})
                    outputs.append(rec);continue
            if ids[ident]!=1 or (not v2 and q["status"]!="MATCHED_ID_AND_ENCLOSURE_REVIEW_ONLY") or not s or len(hits)!=1 or hits[0]["view"]!=s["view"]:raise ValueError("One selected unique plan tag and matching elevation occurrence required.")
            if set(s)!=({"id","view","plan_bbox","plan_strokes","elevation_bbox","elevation_sides","tag_bbox"} if v2 else {"id","view","plan_bbox","plan_strokes","elevation_sides"}):raise ValueError("Invalid selected physical occurrence receipt.")
            plan=_box(s["plan_bbox"],pv["page_frame"]["box"]);pline=_geometry(ps,s["plan_strokes"])
            if len(pline)<2 or any(not _contains(plan,_bbox(z["points"]),.15) for z in pline):raise ValueError("Selected physical plan strokes not in selected door region.")
            tag=q["plan_occurrences"][0]["bbox_user_points"]
            if (v2 and (not _contains(plan_view,plan,.15) or not _adjacent(plan,tag))) or (not v2 and max(plan[0]-tag[2],tag[0]-plan[2],plan[1]-tag[3],tag[1]-plan[3])>30):raise ValueError("Plan tag not adjacent to selected physical region.")
            if v2:
                # The engineer-selected visible door region is evidence of an
                # occurrence, not a computed closed shape. Segmented/occluded
                # authored sides are retained, never bridged or measured.
                rect=_box(s["elevation_bbox"],ev["page_frame"]["box"])
                edges=_geometry(es,s["elevation_sides"])
                if len(edges)<4 or any(not _contains(rect,_bbox(z["points"]),.15) for z in edges) or sum(abs(z["points"][0][0]-z["points"][1][0])<=.15 for z in edges)<2 or sum(abs(z["points"][0][1]-z["points"][1][1])<=.15 for z in edges)<2:raise ValueError("Select actual visible vertical and horizontal source strokes within reviewed elevation region.")
            else:rect,edges=_rectangle(es,s["elevation_sides"])
            if not _contains(viewboxes[s["view"]],rect,.15) or not (_adjacent(rect,hits[0]["bbox_user_points"]) if v2 else _contains(rect,hits[0]["bbox_user_points"],.15)):raise ValueError("Elevation ID is not within selected physical opening rectangle.")
            if any(_overlaps(rect,b) for b in used_b) or any(_overlaps(plan,b) for b in used_p):raise ValueError("Selected physical occurrence regions overlap.")
            used_b.append(rect);used_p.append(plan)
            parts=re.split(r"\s*[xX×]\s*",cells[sc])
            if len(parts)!=3:raise ValueError("Exact authored width, height and thickness fields required.")
            width,height=_explicit_dimension_mm(parts[0]),_explicit_dimension_mm(parts[1])
            area=width*height/Decimal(1000000)
            rec.update(status="SELECTED_PHYSICAL_OCCURRENCE_NOMINAL_SIZE_REVIEW_ONLY",count=1,width_mm=_value(width),height_mm=_value(height),nominal_face_area_m2=_value(area),geometry={"plan_bbox_user_points":plan,"plan_strokes":pline,"elevation_page":ep,"elevation_view":s["view"],"elevation_bbox_user_points":rect,"elevation_sides":edges,**({"elevation_geometry_scope":"SELECTED_SOURCE_REGION_NOT_A_CLOSED_OR_MEASURED_BOUNDARY"} if v2 else {})})
            inputs.extend([{**common,"field":"Plan physical "+ident,"location":f"Physical page {page} | selected native strokes {s['plan_strokes']} | tag chars {q['plan_occurrences'][0]['source_char_range']}","quote":ident},
                           {**common,"field":"Elevation physical "+ident,"location":f"Physical page {ep} | selected edges {s['elevation_sides']} | tag chars {hits[0]['source_char_range']}","quote":ident}])
        except (ValueError,KeyError,TypeError,ArithmeticError) as exc:rec["hold"]=str(exc)
        outputs.append(rec)
    notes=[]
    for quote in selection["notes"]:
        if not isinstance(quote,str) or len(quote)>800:raise ValueError("Select exact authored note.")
        found=locate_native_quote(pt,quote)
        if found.get("status")!="EXACT_NATIVE_QUOTE":raise ValueError("Selected scope note not uniquely source-located.")
        notes.append({"literal":quote,"source_locator":found})
        inputs.append({**common,"field":"Scope note","location":f"Physical page {page} | native chars {found['char_start']}-{found['char_end_exclusive']}","quote":quote})
    qualified=[x for x in outputs if x["count"]==1];complete=len(qualified)==len(outputs) and len(chosen)==len(outputs)
    excluded=[x for x in outputs if x["status"]=="EXCLUDED_INTERIOR_SCOPE_REVIEW_ONLY"]
    if v2:complete=len(qualified)+len(excluded)==len(outputs) and len(qualified)==len(chosen) and len(excluded)==len(exclusions)
    subtotal=sum((Decimal(x["nominal_face_area_m2"]) for x in qualified),Decimal(0))
    # Source wording is retained, including publisher typos. The OH operator
    # arithmetic is conditional, never an adopted scope assignment.
    op=[]
    for n in notes:
        match=re.fullmatch(r"ALL (OVERHEAD|OVERHEARD) DOORS SHALL RECEIVE (\d+) DOOR OPERATORS EACH\.",n["literal"],re.I)
        if match:
            count=sum(x["type"].upper()=="OH" for x in qualified)
            op.append({"literal":n["literal"],"selected_OH_count":count,"authored_operators_per_door":int(match[2]),"conditional_operator_subtotal":count*int(match[2]),"status":"HOLD_CONFIRM_SCOPE_AND_SOURCE_WORDING"})
    holds=["Engineer-selected physical occurrence regions and native source geometry are review evidence, not automatic element classification. Full visible workgroup coverage requires independent engineer review.",
           "Written nominal face area only. Do not infer rough opening, frame area, net wall deduction, actual installation, contractual/pay quantity or cost.",
           "All authored scope notes remain literal; verify actual hardware/paint responsibilities and selected professional method applicability."]
    if not complete:holds.append("Unqualified or missing physical occurrence(s); whole workgroup total held. Qualified subtotal is not a complete quantity.")
    return inputs,{"comparison_scope":METHOD,"row_register":outputs,"reviewed_schedule_rows":len(outputs),"qualified_selected_count":len(qualified),
        "complete_selected_workgroup_review":complete,"nominal_face_area_m2_subtotal":_value(subtotal),"whole_selected_nominal_face_area_m2":_value(subtotal) if complete else None,
        "scope_notes":notes,"operator_review":op,"other_enclosed_plan_labels":[x["literal"] for x in schedule["other_enclosed_labels"]],
        "elevation_view_captions":captions,"source_manifests":{"plan_text":pt["manifest"]["chunk_set_sha256"],"plan_vector":pv["chunk_set_sha256"],"elevation_text":et["manifest"]["chunk_set_sha256"],"elevation_vector":ev["chunk_set_sha256"]},
        "holds":holds,"can_govern_truth":False,**({"layout_class":selection["layout_class"],"reviewed_exterior_scope_rows":len(outputs)-len(excluded),"excluded_interior_scope_count":len(excluded),"schedule_title":selection["schedule_title"],"schedule_title_source_locator":title_loc} if v2 else {})}

def method_reference(db,g,project):
    from src.application.services.procedure_catalog import status
    st=status(db,g,project,"U03")
    if st["state"]!="BOUND_REVIEW_ONLY":raise ValueError("Select exact applicable measurement formula, practice and ethics sources first.")
    src=st["binding"]["source"]
    if src["source_sha256"]!=ODOT_SHA or not src["locator"].startswith("PDF page 20, native chars 1-"):
        raise ValueError("Selected exact implemented rectangle arithmetic method not established.")
    return {**src,"standard_title":src["code"],"path":src["locator"],"method_quote":src["excerpt"]}

def _fact(db,selection,inputs,result):
    vid=selection["schedule"]["file_version_id"];value={"selection":selection,"result":result}
    fid="fact_door_workgroup_"+hashlib.sha256(canonical([db.project_id,value,inputs]).encode()).hexdigest()
    return Fact(fid,db.project_id,FACT_TYPE,"exterior_door_workgroup",str(selection["schedule"]["view_bbox"]),{"file_version_id":vid},{"authority":"SOURCE_GEOMETRY_AND_WRITTEN_NOMINAL_REVIEW_ONLY"},ValueType.JSON,value,None,FactStatus.CANDIDATE,1.0,METHOD,[FactInput(vid,{"location_label":"Selected native plan and elevations, source rows and exact geometry","inputs":inputs},"deterministic")],db._ts(),db._ts())

def review_fact(db,fact,result):
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=METHOD:raise ValueError("Review candidate unavailable.")
        data=json.loads(fact["value_json"]);selection=data["selection"];inputs,fresh=snapshot(db,selection);f=_fact(db,selection,inputs,fresh)
        rows=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if f.fact_id!=fact["fact_id"] or canonical(data["result"])!=canonical(fresh) or len(rows)!=1 or rows[0][0]!=f.inputs[0].file_version_id or rows[0][2]!="deterministic" or canonical(json.loads(rows[0][1]))!=canonical(f.inputs[0].location):raise ValueError("Selected physical source evidence changed.")
        scope=fresh.get("reviewed_exterior_scope_rows") if fresh.get("layout_class")=="DISPLAY_TYPE_COUNT_V1" else fresh["reviewed_schedule_rows"]
        result.update(status="REVIEW_ONLY",reason="DOOR_WORKGROUP_EXACT_SOURCE_REVIEW_ONLY",unique_matching_hashes=1,matches=[{"relation":"SOURCE_WORKGROUP_REVIEW_ONLY","file_version_id":rows[0][0],"source_path":inputs[0]["source_path"],"location_label":"Selected current plan and exterior elevations","literal":f"{fresh['qualified_selected_count']}/{scope} selected physical instances; nominal subtotal {fresh['nominal_face_area_m2_subtotal']} m2"}])
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ArithmeticError):result["reason"]="DOOR_WORKGROUP_SOURCE_OR_CANDIDATE_CHANGED"
    return result

def run_review(db,g,project,query,selection):
    from src.application.services.engineering_request import EngineeringRequest
    from src.application.services.engineering_context import get_engineering_context,validate_current_context
    task=EngineeringRequest(db,project,query,global_db=g,journey="U03",intent=KIND,deliverable="Selected exterior door workgroup nominal quantity review",allowed_tools=("unit_conversion.local","quantity_formula.local","calculator.local"),max_calls=350)
    ctx=get_engineering_context(db,project);inputs=[];refs=[];tools=[];result=None;fid=None
    def finish(state,reason):
        w={"run_id":task.run_id,"project_id":project,"engineering_context":ctx,"state":state,"reason":reason,"inputs":inputs,"references":refs,"tool_results":tools,"result":result if state=="PROPOSED" else None,"workgroup_selection":selection,"workgroup_fact_id":fid,"can_govern_truth":False}
        task.finish(state,w,classification="PROVISIONAL_CALCULATION" if state=="PROPOSED" else "UNRESOLVED",holds=result["holds"] if state=="PROPOSED" else [reason])
        response={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":w,"citations":[{"source_path":x["source_path"],"file_version_id":x["file_version_id"],"location":x["location"],"authority":"support_only"} for x in inputs]}
        if state=="PROPOSED":
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,g,project,task.run_id,project_output="Working")
            except (ValueError,OSError,KeyError,TypeError) as exc:response["answer"]+=" Draft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Set engineering context first.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U03","algorithm":METHOD})
    try:
        refs=[method_reference(db,g,project)];inputs,result=snapshot(db,selection)
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="BOUND_REVIEW_ONLY",authority_holds=result["holds"])
        task.advance("EXECUTING")
        qualified=[x for x in result["row_register"] if x["count"]==1]
        for x in qualified:
            vals={}
            for field,key in (("length","width_mm"),("width","height_mm")):
                conv=task.execute("unit_conversion.local",{"value":x[key],"from_unit":"mm","to_unit":"m","dimension":"length"});tools.append(conv)
                vals[field]=conv["tool_response"]["result"]["converted_value"]
                if Decimal(vals[field])!=Decimal(x[key])/1000:raise ValueError("Independent source unit conversion mismatch.")
            calc=task.execute("quantity_formula.local",{"formula_id":"rectangle_area","inputs":vals});tools.append(calc)
            if Decimal(calc["tool_response"]["result"]["computed_result"])!=Decimal(x["nominal_face_area_m2"]):raise ValueError("Independent nominal rectangle arithmetic mismatch.")
        if qualified:
            for key,values,expected in (("area",[x["nominal_face_area_m2"] for x in qualified],result["nominal_face_area_m2_subtotal"]),("count",[1]*len(qualified),result["qualified_selected_count"])):
                calc=task.execute("calculator.local",{"operation":"sum","inputs":values});tools.append(calc)
                if Decimal(calc["tool_response"]["result"]["computed_result"])!=Decimal(expected):raise ValueError("Workgroup subtotal disagreement.")
        for x in result["operator_review"]:
            calc=task.execute("calculator.local",{"operation":"multiply","inputs":[x["selected_OH_count"],x["authored_operators_per_door"]]});tools.append(calc)
            if Decimal(calc["tool_response"]["result"]["computed_result"])!=Decimal(x["conditional_operator_subtotal"]):raise ValueError("Conditional operator subtotal arithmetic mismatch.")
        if canonical(snapshot(db,selection))!=canonical((inputs,result)) or method_reference(db,g,project)!=refs[0]:raise ValueError("Source or selected method changed.")
        f=_fact(db,selection,inputs,result);FactRepository(db).save_facts([f]);fid=f.fact_id
        task.advance("CHECKED",checks=[{"check":"Exact selected source schedule, native occurrence geometry and cross-view ID","status":"PASS"},{"check":"Independent nominal area/unit/conditional arithmetic","status":"PASS"},{"check":"Physical coverage applicability and final quantities","status":"ENGINEER_REVIEW_ONLY"}])
        scope=result.get("reviewed_exterior_scope_rows",result["reviewed_schedule_rows"])
        exclusions=result.get("excluded_interior_scope_count",0)
        exclusion_text=f" {exclusions} explicit interior-door exclusions retained." if exclusions else ""
        return finish("PROPOSED",f"{result['qualified_selected_count']}/{scope} selected physical exterior-door occurrences; nominal face area subtotal {result['nominal_face_area_m2_subtotal']} m².{exclusion_text} Whole total is held if any row is unresolved. Not rough opening or contractual quantity.")
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,ArithmeticError) as exc:return finish("HOLD",str(exc))

def validate_saved(db,g,project,work):
    s=work["workgroup_selection"];inputs,result=snapshot(db,s);refs=[method_reference(db,g,project)]
    if canonical((inputs,result,refs))!=canonical((work["inputs"],work["result"],work["references"])) or _fact(db,s,inputs,result).fact_id!=work["workgroup_fact_id"]:raise ValueError("Saved selected door workgroup source/method changed.")
    from src.application.services.fact_source_review import fact_source_review
    if fact_source_review(db,work["workgroup_fact_id"])["status"]!="REVIEW_ONLY":raise ValueError("Saved source candidate changed.")
