"""Selected native drawing schedule and tag reconciliation, never physical count.

Reuse verified PDF source data. Rectangular body grids are qualified by complete
native stroke coverage. Header and plan selection are explicit engineer context;
blank cells, dashes, duplicate IDs and other enclosed labels stay visible.
"""
import hashlib
import json
import math
from collections import defaultdict, Counter
from src.application.services.pdf_drawing_source_review import source_frame
from src.application.services.drawing_note_review import _oriented_labels
from src.engine.extractors.pdfium_vector_evidence import canonical
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository

METHOD="SELECTED_NATIVE_DRAWING_SCHEDULE_REVIEW_V1"
FACT_TYPE="project.observation.drawing_schedule_reconciliation"
TOL=.15  # page points, never engineering tolerances

def _contains(a,b,tol=0):
    return a[0]-tol<=b[0] and a[1]-tol<=b[1] and a[2]+tol>=b[2] and a[3]+tol>=b[3]

def _bbox(pts):
    return [min(p[0] for p in pts),min(p[1] for p in pts),max(p[0] for p in pts),max(p[1] for p in pts)]

def _same(a,b):return math.dist(a,b)<=TOL

def _strokes(paths):
    for p in paths:
        if not p["stroke"] or p["fill_mode"] or p["visibility"]=="EXPLICIT_CLIP_REVIEW_REQUIRED":continue
        pts=p["points"]
        if len(pts)>=2 and pts[0][1]==2 and all(q[1]==0 for q in pts[1:]):
            yield p["source_occurrence"],[q[2:4] for q in pts]

def _grid(strokes,box):
    # Snap only to a unique nearby authored rule, not arbitrary page geometry.
    selected=list(box);box=list(box)
    for axis in range(2):
        near=[defaultdict(list),defaultdict(list)]
        for _,pts in strokes:
            for a,b in zip(pts,pts[1:]):
                if abs(a[axis]-b[axis])>TOL:continue
                c=round((a[axis]+b[axis])/2,2)
                lo,hi=sorted([a[1-axis],b[1-axis]])
                if hi<selected[1-axis] or lo>selected[3-axis]:continue
                for i in range(2):
                    if abs(c-selected[axis+2*i])<=3:near[i][c].append((lo,hi))
        for i,groups in enumerate(near):
            candidates=[]
            for c,intervals in groups.items():
                end=selected[1-axis]+3
                for lo,hi in sorted(intervals):
                    if lo>end+TOL:break
                    end=max(end,hi)
                if end>=selected[3-axis]-3:candidates.append(c)
            if not candidates or max(candidates)-min(candidates)>TOL:
                raise ValueError("Select the outer grid rules more precisely; missing or ambiguous boundary.")
            box[axis+2*i]=min(candidates,key=lambda c:abs(c-selected[axis+2*i]))
    axes=[defaultdict(list),defaultdict(list)]
    for occ,pts in strokes:
        for a,b in zip(pts,pts[1:]):
            for axis in range(2):
                if abs(a[axis]-b[axis])>TOL:continue
                c=(a[axis]+b[axis])/2
                if not box[axis]-TOL<=c<=box[axis+2]+TOL:continue
                lo,hi=sorted([a[1-axis],b[1-axis]])
                lo=max(lo,box[1-axis]);hi=min(hi,box[3-axis])
                if hi-lo>TOL:axes[axis][round(c,2)].append((lo,hi,occ))
    lines=[]
    for axis,groups in enumerate(axes):
        complete=[]
        for c,intervals in sorted(groups.items()):
            end=box[1-axis];ids=[]
            for lo,hi,occ in sorted(intervals):
                if lo>end+TOL:break
                if hi>end:
                    end=hi;ids.append(occ)
            if end>=box[3-axis]-TOL:complete.append((c,ids))
        if len(complete)<2 or len(complete)>101 or abs(complete[0][0]-box[axis])>3 or abs(complete[-1][0]-box[axis+2])>3:
            raise ValueError("Select the complete rectangular schedule body at its outer grid rules; merged or incomplete grid held.")
        lines.append(complete)
    # An internal partial rule anchored on perpendicular grid rules can
    # separate a merged or incomplete cell. Do not silently flatten it.
    for axis,groups in enumerate(axes):
        full=[c for c,_ in lines[axis]]
        cross=[c for c,_ in lines[1-axis]]
        for c,intervals in groups.items():
            if c<=full[0]+TOL or c>=full[-1]-TOL or any(abs(c-q)<=TOL for q in full):continue
            for lo,hi,_ in intervals:
                if any(abs(lo-q)<=TOL for q in cross) and any(abs(hi-q)<=TOL for q in cross) and hi-lo>2*TOL:
                    raise ValueError("Partial internal grid rule; merged or incomplete cells need explicit review.")
    return lines

def _box(selection,frame):
    if not isinstance(selection,list) or len(selection)!=4 or any(type(x) not in (int,float) or not math.isfinite(x) for x in selection):
        raise ValueError("Select finite page rectangles.")
    w,h=frame[2]-frame[0],frame[3]-frame[1]
    if not 0<=selection[0]<selection[2]<=w or not 0<=selection[1]<selection[3]<=h:raise ValueError("Selection outside page.")
    return [frame[0]+selection[0],frame[3]-selection[3],frame[0]+selection[2],frame[3]-selection[1]]

def _closed_enclosures(strokes,label):
    b=label["bbox_user_points"];cx=(b[0]+b[2])/2;cy=(b[1]+b[3])/2
    w,h=b[2]-b[0],b[3]-b[1]
    if w<=0 or h<=0:return []
    local=[(o,p) for o,p in strokes if _contains([b[0]-w,b[1]-3*h,b[2]+w,b[3]+3*h],_bbox(p))]
    if len(local)>400:return []
    out=[]
    # Single closed polygon or ordered contiguous authored strokes.
    for i,(o,p) in enumerate(local):
        pts=list(p);ids=[o]
        for j in range(i,min(i+80,len(local))):
            if j>i:
                n,q=local[j]
                if not _same(pts[-1],q[0]):break
                pts.extend(q[1:]);ids.append(n)
            if len(pts)<4 or not _same(pts[0],pts[-1]):continue
            bb=_bbox(pts)
            if _contains(bb,b,TOL) and bb[2]-bb[0]<=3*w and bb[3]-bb[1]<=7*h:
                # Center must be in closed polygon, not just an enclosing bbox.
                odd=False
                for a,z in zip(pts,pts[1:]):
                    if (a[1]>cy)!=(z[1]>cy) and cx<(z[0]-a[0])*(cy-a[1])/(z[1]-a[1])+a[0]:odd=not odd
                if odd:out.append({"bbox_user_points":bb,"stroke_occurrences":ids})
            break
    return out

def reconcile(db,selection,*,_validated_frame=None):
    required={"file_version_id","page","table_body_bbox","header_bbox","view_bbox","id_column"}
    if not isinstance(selection,dict) or set(selection)!=required or type(selection["id_column"]) is not int:
        raise ValueError("Select exact schedule body, header and drawing view, with ID column.")
    vid,page=selection["file_version_id"],selection["page"]
    row,vector,text=_validated_frame or source_frame(db,vid,page)
    frame=vector["page_frame"]["box"]
    # The grid implementation handles native axis-aligned tables; keep rotated/merged
    # and OCR cases out until an explicit method supports their structure.
    if vector["page_frame"]["rotation"]!=0:raise ValueError("Rotated table grid not qualified.")
    body,header,view=(_box(selection[k],frame) for k in ("table_body_bbox","header_bbox","view_bbox"))
    if body[0]<view[2] and body[2]>view[0] and body[1]<view[3] and body[3]>view[1]:raise ValueError("Schedule and plan view must not overlap.")
    strokes=list(_strokes(vector["paths"]))
    x,y=_grid(strokes,body); xs=[a[0] for a in x];ys=[a[0] for a in y][::-1]
    col=selection["id_column"]
    if not 0<=col<len(xs)-1 or (len(xs)-1)*(len(ys)-1)>2000:raise ValueError("Invalid ID column or table size.")
    chars=text["characters"];rows=[];covered=set()
    # Maintain original source order for contiguous glyph spans, but bound
    # per-cell scanning to the schedule text run range.
    body_chars=[c for c in chars if c.get("bbox_user_points") and _contains([xs[0],ys[-1],xs[-1],ys[0]],c["bbox_user_points"])]
    if not body_chars or len(body_chars)>40000:raise ValueError("Select a smaller complete native table.")
    cell_chars=chars[min(c["char_index"] for c in body_chars):max(c["char_index"] for c in body_chars)+1]
    if len(cell_chars)>60000:raise ValueError("Table native source order is too dispersed for bounded review.")
    for top,bottom in zip(ys,ys[1:]):
        cells=[]
        for left,right in zip(xs,xs[1:]):
            bb=[left,bottom,right,top]
            labs=_oriented_labels(cell_chars,bb,0,max_groups=300,max_text=20000)
            for l in labs:
                source=set(range(*l["source_char_range"]))
                if covered&source:raise ValueError("Ambiguous glyph assignment across cells.")
                covered.update(source)
            cells.append({"bbox_user_points":bb,"labels":labs,"literal":" ".join(l["literal"] for l in labs)})
        rows.append({"id":cells[col]["literal"].strip(),"cells":cells})
    uncovered=[c["char_index"] for c in chars if c.get("bbox_user_points") and _contains([xs[0],ys[-1],xs[-1],ys[0]],c["bbox_user_points"]) and c.get("text","").strip() and c["char_index"] not in covered]
    if uncovered:raise ValueError("Native glyphs in selected table were not assigned to a cell; review grid.")
    if any(not r["id"] for r in rows):raise ValueError("Missing source ID; select complete data rows only.")
    heads=_oriented_labels(chars,header,0,max_groups=300,max_text=20000)
    if not heads:raise ValueError("No native header evidence; check selection.")
    column_headers=[_oriented_labels(chars,[a,header[1],b,header[3]],0,max_groups=300,max_text=20000) for a,b in zip(xs,xs[1:])]
    if not column_headers[col]:raise ValueError("Selected identity column has no header evidence.")
    labels=_oriented_labels(chars,view,0,max_groups=10000,max_text=200000)
    if len(labels)>1500:raise ValueError("Select a smaller drawing view for bounded tag review.")
    ids=Counter(r["id"] for r in rows);matches=defaultdict(list);other=[]
    for l in labels:
        literal=l["literal"].strip()
        if literal not in ids and not (len(literal)<=40 and literal and all(c.isalnum() or c in "._-" for c in literal)):continue
        rings=_closed_enclosures(strokes,l)
        entry={**l,"enclosures":rings}
        if literal in ids:matches[literal].append(entry)
        elif rings:other.append(entry)
    register=[]
    for r in rows:
        hits=matches[r["id"]];n=len(hits)
        if ids[r["id"]]>1:state="HOLD_DUPLICATE_SCHEDULE_ID"
        elif n==0:state="HOLD_TAG_NOT_FOUND_IN_SELECTED_VIEW"
        elif n>1:state="HOLD_MULTIPLE_LITERAL_OCCURRENCES"
        elif not hits[0]["enclosures"]:state="HOLD_LITERAL_WITHOUT_NATIVE_ENCLOSURE"
        else:state="MATCHED_ID_AND_ENCLOSURE_REVIEW_ONLY"
        register.append({**r,"status":state,"plan_occurrences":hits})
    return {"status":"REVIEW_ONLY","selection":selection,"source_path":row["source_path"],"source_sha256":row["sha256"],
        "text_manifest":text["manifest"]["chunk_set_sha256"],"vector_manifest":vector["chunk_set_sha256"],
        "grid":{"x_rules":x,"y_rules":y},"header_labels":heads,"column_header_labels":column_headers,"rows":register,"other_enclosed_labels":other,
        "holds":["Selected table and drawing view only. Verify header mapping, scope, symbol type and other enclosed labels on original.",
        "Duplicate stroke enclosures around one literal do not establish duplicate elements. No quantity, absence outside view, or physical element identity approved.",
        "Blank cells and dashes remain distinct; no values inferred. Native clipping/visibility and complete project applicability not certified."],
        "quantity_approved":False}
def _fact(db,r):
    s=r["selection"];fid="fact_drawing_schedule_"+hashlib.sha256(canonical([db.project_id,r]).encode()).hexdigest()
    return Fact(fid,db.project_id,FACT_TYPE,"drawing_schedule",str(s["table_body_bbox"]),{"file_version_id":s["file_version_id"]},
        {"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,r,None,FactStatus.CANDIDATE,1.0,METHOD,
        [FactInput(s["file_version_id"],{"page":s["page"],"receipt":r},"deterministic")],db._ts(),db._ts())
def save_review(db,r):
    fresh=reconcile(db,r["selection"])
    if canonical(fresh)!=canonical(r):raise ValueError("Schedule evidence changed.")
    f=_fact(db,fresh);FactRepository(db).save_facts([f]);return f.fact_id
def review_fact(db,fact,result):
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=METHOD:raise ValueError("Candidate unavailable.")
        r=json.loads(fact["value_json"]);fresh=reconcile(db,r["selection"]);f=_fact(db,fresh)
        rows=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if f.fact_id!=fact["fact_id"] or canonical(r)!=canonical(fresh) or len(rows)!=1 or rows[0][0]!=r["selection"]["file_version_id"] or rows[0][2]!="deterministic" or canonical(json.loads(rows[0][1]))!=canonical({"page":r["selection"]["page"],"receipt":r}):raise ValueError("Source binding changed.")
        result.update(status="REVIEW_ONLY",reason="DRAWING_SCHEDULE_SOURCE_VERIFIED",unique_matching_hashes=1,matches=[{"relation":"SCHEDULE_AND_VIEW_SOURCE_ONLY","file_version_id":rows[0][0],"source_path":r["source_path"],"page_no":r["selection"]["page"],"location_label":"Selected schedule and plan view","literal": "; ".join(q["id"]+" "+q["status"] for q in r["rows"])}])
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ArithmeticError):result["reason"]="DRAWING_SCHEDULE_SOURCE_OR_CANDIDATE_CHANGED"
    return result

KIND="PDF_NATIVE_SCHEDULE_TAG_REVIEW"

def snapshot(db,selection,digest):
    r=reconcile(db,selection)
    if hashlib.sha256(canonical(r).encode()).hexdigest()!=digest:raise ValueError("Displayed schedule review changed; select again.")
    archive=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(selection["file_version_id"],)).fetchone()[0]
    common={"source_path":r["source_path"],"file_version_id":selection["file_version_id"],"source_sha256":r["source_sha256"],"archive_relpath":archive,"classification":"NATIVE_SCHEDULE_SOURCE_REVIEW_ONLY"}
    inputs=[];rows=[]
    for q in r["rows"]:
        loc=[c["bbox_user_points"] for c in q["cells"]];literal=[c["literal"] for c in q["cells"]]
        inputs.append({**common,"field":"Schedule "+q["id"],"location":f"Physical page {selection['page']} | cell boxes {loc}","quote":" | ".join(literal)})
        for tag in q["plan_occurrences"]:
            inputs.append({**common,"field":"Plan "+q["id"],"location":f"Physical page {selection['page']} | native characters {tag['source_char_range']} | original bbox {tag['bbox_user_points']}","quote":tag["literal"]})
        rows.append({"id":q["id"],"cells":literal,"status":q["status"],"source_cell_char_ranges":[[l["source_char_range"] for l in c["labels"]] for c in q["cells"]],
             "tag_locations":[{"source_char_range":t["source_char_range"],"bbox_user_points":t["bbox_user_points"],"stroke_occurrences":[e["stroke_occurrences"] for e in t["enclosures"]]} for t in q["plan_occurrences"]]})
    result={"comparison_scope":METHOD,"summary":f"{sum(q['status']=='MATCHED_ID_AND_ENCLOSURE_REVIEW_ONLY' for q in rows)}/{len(rows)} selected schedule rows matched one native enclosed ID; {len(r['other_enclosed_labels'])} other enclosed labels for review.",
        "column_headers":[" ".join(l["literal"] for l in h) for h in r["column_header_labels"]],
        "row_register":rows,"other_enclosed_labels":[{"literal":l["literal"],"source_char_range":l["source_char_range"],"bbox_user_points":l["bbox_user_points"]} for l in r["other_enclosed_labels"]],
        "holds":r["holds"],"can_govern_truth":False}
    return r,inputs,result

def run_review(db,global_db,project_id,query,selection):
    from src.application.services.engineering_context import get_engineering_context,validate_current_context
    from src.application.services.engineering_request import EngineeringRequest
    task=EngineeringRequest(db,project_id,query,journey="U02",intent=KIND,global_db=global_db,
        deliverable="Selected drawing schedule and plan tag reconciliation",allowed_tools=(),max_calls=1)
    ctx=get_engineering_context(db,project_id);inputs=[];result=None;fid=None
    def finish(state,reason):
        work={"run_id":task.run_id,"project_id":project_id,"engineering_context":ctx,"state":state,"reason":reason,
              "inputs":inputs,"result":result if state=="PROPOSED" else None,"references":[],"tool_results":[],
              "schedule_selection":selection,"schedule_fact_id":fid,"can_govern_truth":False}
        task.finish(state,work,classification="DRAWING_SCHEDULE_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",
                    holds=result["holds"] if state=="PROPOSED" else [reason])
        response={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":work,
                  "citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"],"authority":"support_only"} for i in inputs]}
        if state=="PROPOSED":
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project_id,task.run_id,project_output="Working")
            except (ValueError,OSError,TypeError,KeyError,ImportError) as exc:response["answer"]+=" Draft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Set current engineering role, discipline and stage first.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U02","algorithm":"Compare selected native schedule ID cells with exact enclosed label occurrences in selected current drawing view; hold scope and physical identity."})
    try:
        if not isinstance(selection,dict) or set(selection)!={"kind","selection","displayed_register_sha256"} or selection["kind"]!=KIND:raise ValueError("Review exact selected schedule and plan first.")
        r,inputs,result=snapshot(db,selection["selection"],selection["displayed_register_sha256"])
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY",authority_holds=result["holds"])
        task.advance("EXECUTING")
        if get_engineering_context(db,project_id)!=ctx:raise ValueError("Engineering context changed.")
        fid=save_review(db,r)
        task.advance("CHECKED",checks=[{"check":"Exact current grid cells and native label/path receipts","status":"PASS"},{"check":"Physical element identity, complete scope and applicability","status":"ENGINEER_REVIEW_ONLY"}])
        return finish("PROPOSED",result["summary"]+" No physical count or approval.")
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,ImportError,ArithmeticError) as exc:return finish("HOLD",str(exc))

def validate_saved_review(db,project_id,work):
    s=work["schedule_selection"];r,inputs,result=snapshot(db,s["selection"],s["displayed_register_sha256"])
    if canonical([inputs,result])!=canonical([work["inputs"],work["result"]]) or _fact(db,r).fact_id!=work.get("schedule_fact_id"):
        raise ValueError("Saved schedule reconciliation changed.")
    from src.application.services.fact_source_review import fact_source_review
    if fact_source_review(db,work["schedule_fact_id"])["status"]!="REVIEW_ONLY":raise ValueError("Saved schedule fact changed.")
