"""Whole selected drawing-view evidence and deterministic written-chain candidates.

Page-space extents only identify a candidate chain; arithmetic uses exclusively
authored values. No physical scale, element identity, quantities or approval.
"""
import hashlib
import json
import math
from decimal import Decimal
from collections import defaultdict

from src.engine.extractors.pdfium_vector_evidence import canonical
from src.application.services.pdf_drawing_source_review import source_frame
from src.application.services.drawing_note_review import _oriented_labels
from src.application.services.pdfium_dimension_relationships import discover_dimension_relationships
from src.infra.services.document_reader_process import execute_document_review
from src.application.services.file_inspector_presentation import verified_inspector_archive
from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
from src.domain.facts.repository import FactRepository

METHOD="NATIVE_DRAWING_VIEW_CHAIN_REVIEW_V1"
FACT_TYPE="project.observation.drawing_view_register"
KIND="PDF_NATIVE_VIEW_DIMENSION_CHAIN"
TOL=.65  # incumbent source-page shaft tolerance, never physical units
FACTORS={"mm":Decimal(1),"cm":Decimal(10),"m":Decimal(1000),"in":Decimal("25.4"),"ft":Decimal("304.8")}

def _inside(b,p):return b[0]<=p[0]<=b[2] and b[1]<=p[1]<=b[3]
def _contains(b,a):return _inside(b,a[:2]) and _inside(b,a[2:])
def _intersects(a,b):return a[0]<=b[2] and a[2]>=b[0] and a[1]<=b[3] and a[3]>=b[1]
def _fmt(x):return format(x.normalize(),"f")

def _chain_candidates(dimensions):
    """Match geometrically adjacent parallel rows; preserve gaps and ambiguity.

    Each segment must have an individual source shaft relationship. Same-row
    neighbors require a shared original extension occurrence at their joint.
    Outer extents must coincide in source points, not merely equal values.
    """
    valid=[q for q in dimensions if q["status"]=="SHAFT_AND_EXPLICIT_VALUE_REVIEW_ONLY"]
    if len(valid)>200:raise ValueError("Select a smaller drawing view for chain review.")
    chains=[]
    for overall in valid:
        axis=overall["axis"];lo,hi=overall["interval"];lane=overall["lane"]
        span=hi-lo
        # Use glyph height to constrain the candidate adjacent dimension row.
        # Size is page-space only; no measurement or semantic claim.
        band=min(48.,max(12.,4*overall["cross_text_size"]))
        parts=[q for q in valid if q["axis"]==axis and q["span"]!=overall["span"]
            and TOL<abs(q["lane"]-lane)<=band and q["interval"][0]>=lo-TOL and q["interval"][1]<=hi+TOL
            and q["interval"][1]-q["interval"][0]<span-TOL]
        rows=[]
        for q in sorted(parts,key=lambda r:r["lane"]):
            if rows and abs(q["lane"]-rows[-1][0]["lane"])<=TOL:rows[-1].append(q)
            else:rows.append([q])
        candidates=[]
        for row in rows:
            row=sorted(row,key=lambda r:r["interval"])
            if len(row)<2 or abs(row[0]["interval"][0]-lo)>TOL or abs(row[-1]["interval"][1]-hi)>TOL:continue
            gaps=[];ambiguous=[]
            for a,b in zip(row,row[1:]):
                gap=b["interval"][0]-a["interval"][1]
                if abs(gap)>TOL:
                    gaps.append({"from":a["span"],"to":b["span"],"source_gap_page_points":gap})
                elif not set(a["extensions"][1])&set(b["extensions"][0]):
                    ambiguous.append({"from":a["span"],"to":b["span"],"reason":"NO_SHARED_NATIVE_EXTENSION_OCCURRENCE"})
            state="HOLD_GAP_OR_OVERLAP" if gaps else "HOLD_AMBIGUOUS_JOINT" if ambiguous else "SAME_EXTENT_CANDIDATE_REVIEW_ONLY"
            candidates.append({"overall_span":overall["span"],"segment_spans":[q["span"] for q in row],
                  "axis":axis,"overall_lane":lane,"segment_lane":row[0]["lane"],"source_interval":overall["interval"],
                  "status":state,"gaps":gaps,"ambiguous_joints":ambiguous})
        if len(candidates)>1:
            for c in candidates:c["status"]="HOLD_MULTIPLE_POSSIBLE_ROWS"
        chains.extend(candidates)
    return sorted(chains,key=lambda c:(c["axis"],c["overall_lane"],c["source_interval"]))

def review_view(db,selection):
    if not isinstance(selection,dict) or set(selection)!={"file_version_id","page","view_bbox"}:raise ValueError("Select one exact complete drawing view.")
    vid,page,box=selection["file_version_id"],selection["page"],selection["view_bbox"]
    row,vector,text=source_frame(db,vid,page)
    frame=vector["page_frame"]["box"];w,h=frame[2]-frame[0],frame[3]-frame[1]
    if not isinstance(box,list) or len(box)!=4 or any(type(x) not in (float,int) or not math.isfinite(x) for x in box) or not (0<=box[0]<box[2]<=w and 0<=box[1]<box[3]<=h):
        raise ValueError("Select a valid view inside the exact original page.")
    native_box=[box[0]+frame[0],frame[3]-box[3],box[2]+frame[0],frame[3]-box[1]]
    archive=verified_inspector_archive(db,row)
    written,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_written","page":page,"backend":"pdfium"})
    relationships=discover_dimension_relationships(vector,written)
    by_span=defaultdict(list)
    for r in relationships.get("relationships",[]):
        for label in r["label_candidates"]:by_span[tuple(label["source_char_range"])].append(r)
    dims=[]
    for c in written["candidates"]:
        if not _intersects(box,c["bbox"]):continue
        a,b=c["source_char_range"];span=[a,b]
        d={"span":span,"literal":c["literal"],"unit":c["unit"],"value":c["value"],"kind":c["kind"],"bbox":c["bbox"]}
        dims.append(d)
        if not _contains(box,c["bbox"]):d["status"]="HOLD_CROSSES_VIEW";continue
        chars=text["characters"][a:b]
        if (not 0<=a<b<=len(text["characters"]) or "".join(x["text"] for x in chars)!=c["literal"]
            or any(x["pdfium_generated_flag"]!=0 or x["unicode_map_error_flag"]!=0 or not x.get("bbox_user_points") for x in chars if not x["text"].isspace())
            or written.get("source_text_origin")=="PDF_PRODUCER_REPORTS_OCR"):
            d["status"]="HOLD_NATIVE_LITERAL_UNVERIFIED";continue
        if c["kind"]!="PRINTED_DIMENSION" or c["unit"] not in FACTORS or c.get("source_dimension_qualifier"):
            d["status"]="HOLD_BARE_CONDITIONAL_OR_UNIT";continue
        links=by_span[tuple(span)]
        if len(links)!=1 or links[0]["status"]!="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" or len(links[0]["label_candidates"])!=1:
            d["status"]="HOLD_MISSING_OR_AMBIGUOUS_SHAFT";continue
        r=links[0];ends=r.get("arrow_tip_interval") or (r.get("shaft") or {}).get("points")
        if not ends or len(ends)!=2 or not all(_inside(box,p) for p in ends):d["status"]="HOLD_SHAFT_OUTSIDE_VIEW";continue
        p,q=ends;axis=0 if abs(p[1]-q[1])<=TOL else 1 if abs(p[0]-q[0])<=TOL else None
        if axis is None or abs(p[axis]-q[axis])<=TOL:d["status"]="HOLD_NONORTHOGONAL_SHAFT";continue
        try:v=Decimal(c["value"])*FACTORS[c["unit"]]
        except (ArithmeticError,ValueError):d["status"]="HOLD_EXACT_UNIT_CONVERSION";continue
        ext=r.get("extension_candidates",[])
        if not v.is_finite() or v<=0 or len(ext)!=2 or not all(ext):d["status"]="HOLD_DIMENSION_SUPPORT";continue
        es=[[x["source_occurrence"] for x in group] for group in ext]
        if p[axis]>q[axis]:es.reverse()
        d.update(status="SHAFT_AND_EXPLICIT_VALUE_REVIEW_ONLY",normalized_mm=_fmt(v),axis=axis,
            interval=sorted([p[axis],q[axis]]),lane=(p[1-axis]+q[1-axis])/2,
            cross_text_size=c["bbox"][3-axis]-c["bbox"][1-axis],shaft_points=ends,
            shaft_occurrence=(r.get("shaft") or {}).get("source_occurrence"),extensions=es)
    notes=_oriented_labels(text["characters"],native_box,text["manifest"]["rotation"],max_groups=10000,max_text=200000)
    # Keep exact source path membership, but do not call paths visible elements.
    inside=[];crossing=[];clips=0
    for p in vector["paths"]:
        pts=p["points"]
        if not pts:continue
        pb=[min(q[2] for q in pts),min(q[3] for q in pts),max(q[2] for q in pts),max(q[3] for q in pts)]
        if _contains(native_box,pb):inside.append(p["source_occurrence"])
        elif _intersects(native_box,pb):crossing.append(p["source_occurrence"])
        else:continue
        clips+=p["visibility"]=="EXPLICIT_CLIP_REVIEW_REQUIRED"
    def located(key):return [q for q in written.get(key,[]) if _intersects(box,q["bbox"])]
    from src.application.services.pdf_scale_policy import require_scale_policy,ScalePolicyHold
    try:
        require_scale_policy(db,row,archive,page,backend="pdfium")
        policy={"status":"CHECKED_NOT_USED"}
    except ScalePolicyHold as exc:
        policy={"status":"HOLD","reason":str(exc),"evidence":exc.evidence}
    return {"status":"REVIEW_ONLY","selection":selection,"source_path":row["source_path"],"source_sha256":row["sha256"],
        "text_manifest":text["manifest"]["chunk_set_sha256"],"vector_manifest":vector["chunk_set_sha256"],
        "rotation":text["manifest"]["rotation"],"geometry":{"inside_count":len(inside),"boundary_candidate_count":len(crossing),
        "clip_review_count":clips,"source_membership_sha256":hashlib.sha256(canonical([inside,crossing]).encode()).hexdigest()},
        "native_labels":notes,"dimensions":dims,"scale_observations":located("scale_observations"),
        "unit_notes":located("unit_notes"),"conditional_observations":located("conditional_dimension_observations"),
        "scale_policy":policy,"scale_applied":False,"chains":_chain_candidates(dims),
        "holds":["Complete selected rectangle only, not an inferred view boundary. Native text and source paths may be visually incomplete.",
            "Same-extent chains are geometric candidates; engineer must review the actual extension lines and scope.",
            "Written sizes are used without scaling; no physical measurement or quantity approved."]}

def _fact(db,r):
    s=r["selection"];fid="fact_view_register_"+hashlib.sha256(canonical([db.project_id,r]).encode()).hexdigest()
    loc={"page":s["page"],"view_bbox":s["view_bbox"],"receipt":r}
    return Fact(fid,db.project_id,FACT_TYPE,"drawing_view",str(s["view_bbox"]),{"file_version_id":s["file_version_id"]},
        {"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,r,None,FactStatus.CANDIDATE,1.0,METHOD,
        [FactInput(s["file_version_id"],loc,"deterministic")],db._ts(),db._ts())

def save_review(db,r):
    fresh=review_view(db,r["selection"])
    if canonical(fresh)!=canonical(r):raise ValueError("Drawing view evidence changed.")
    f=_fact(db,fresh);FactRepository(db).save_facts([f]);return f.fact_id

def review_fact(db,fact,result):
    try:
        if fact["status"]!="CANDIDATE" or fact["method_id"]!=METHOD:raise ValueError("Review candidate unavailable.")
        inputs=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if len(inputs)!=1 or inputs[0][2]!="deterministic":raise ValueError("Source binding changed.")
        loc=json.loads(inputs[0][1]);r=review_view(db,{"file_version_id":inputs[0][0],"page":loc["page"],"view_bbox":loc["view_bbox"]})
        if canonical(loc["receipt"])!=canonical(r) or canonical(json.loads(fact["value_json"]))!=canonical(r) or _fact(db,r).fact_id!=fact["fact_id"]:
            raise ValueError("Drawing view review changed.")
        result.update(status="REVIEW_ONLY",reason="VIEW_REGISTER_SOURCE_VERIFIED",unique_matching_hashes=1,
            matches=[{"relation":"SELECTED_VIEW_SOURCE_ONLY","file_version_id":inputs[0][0],"source_path":r["source_path"],"page_no":loc["page"],
                      "location_label":f"Page {loc['page']} | selected view {loc['view_bbox']}","literal":f"{len(r['dimensions'])} numeric candidates; {len(r['chains'])} candidate chains"}])
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,ArithmeticError):result["reason"]="DRAWING_VIEW_SOURCE_OR_CANDIDATE_CHANGED"
    return result


def snapshot(db,selection,digest):
    r=review_view(db,selection)
    if hashlib.sha256(canonical(r).encode()).hexdigest()!=digest:raise ValueError("Displayed view review changed; select again.")
    row=db.execute("SELECT archive_relpath FROM file_versions WHERE file_version_id=?",(selection["file_version_id"],)).fetchone()
    by_span={tuple(d["span"]):d for d in r["dimensions"]}
    checks=[];inputs=[]
    for c in r["chains"]:
        if c["status"]!="SAME_EXTENT_CANDIDATE_REVIEW_ONLY":continue
        dims=[by_span[tuple(s)] for s in [c["overall_span"],*c["segment_spans"]]]
        values=[Decimal(q["normalized_mm"]) for q in dims]
        total=sum(values[1:],Decimal(0));difference=total-values[0]
        result={**c,"overall_literal":dims[0]["literal"],"segment_literals":[q["literal"] for q in dims[1:]],
                "overall_mm":_fmt(values[0]),"segment_values_mm":[_fmt(x) for x in values[1:]],
                "sum_mm":_fmt(total),"difference_mm":_fmt(difference),"arithmetic_matches":difference==0}
        checks.append(result)
        for i,q in enumerate(dims):
            inputs.append({"field":f"Chain {len(checks)} {'overall' if i==0 else 'segment '+str(i)}",
                "source_path":r["source_path"],"file_version_id":selection["file_version_id"],"source_sha256":r["source_sha256"],
                "archive_relpath":row[0],"location":f"Physical page {selection['page']} | native characters {q['span']} | source shaft/arrow-interval extensions {q['extensions']}",
                "quote":q["literal"],"source_value_mm":q["normalized_mm"],"classification":"WRITTEN_CHAIN_SOURCE_REVIEW_ONLY"})
    if not checks:raise ValueError("No unambiguous complete geometric chain candidate in this selected view; review the held source labels.")
    holds=r["holds"]+["Other candidate dimensions may lack shaft evidence; no omitted dimension is zero or approved."]
    count=sum(d["status"]=="SHAFT_AND_EXPLICIT_VALUE_REVIEW_ONLY" for d in r["dimensions"])
    result={"comparison_scope":METHOD,"summary":f"{len(checks)} source-extent chain arithmetic checks; {count}/{len(r['dimensions'])} numeric candidates have explicit written value and qualified shaft.",
        "view_bbox":selection["view_bbox"],"chain_checks":checks,"row_register":r["dimensions"],"view_source_notes":r["native_labels"],
        "held_chains":[c for c in r["chains"] if c["status"]!="SAME_EXTENT_CANDIDATE_REVIEW_ONLY"],
        "scale_observations":r["scale_observations"],"scale_policy":r["scale_policy"],"geometry":r["geometry"],
        "scale_applied":False,"holds":holds}
    return r,inputs,result


def run_review(db,global_db,project_id,query,selection):
    from src.application.services.engineering_context import get_engineering_context,validate_current_context
    from src.application.services.engineering_request import EngineeringRequest
    task=EngineeringRequest(db,project_id,query,journey="U03",intent=KIND,global_db=global_db,
        deliverable="Selected drawing view written dimension chain review",allowed_tools=("calculator.local",),max_calls=40)
    ctx=get_engineering_context(db,project_id);inputs=[];result=None;tools=[];fid=None
    def finish(state,reason):
        work={"run_id":task.run_id,"project_id":project_id,"engineering_context":ctx,"state":state,"reason":reason,
              "inputs":inputs,"result":result if state=="PROPOSED" else None,"references":[],"tool_results":tools,
              "view_chain_selection":selection,"view_fact_id":fid,"can_govern_truth":False}
        task.finish(state,work,classification="WRITTEN_VIEW_CHAIN_REVIEW_ONLY" if state=="PROPOSED" else "UNRESOLVED",
                    holds=result["holds"] if state=="PROPOSED" else [reason])
        response={"answer":reason,"mode":"answered" if state=="PROPOSED" else "refused","supporting_only":True,"engineering_work_run":work,
                  "citations":[{"source_path":i["source_path"],"file_version_id":i["file_version_id"],"location":i["location"],"authority":"support_only"} for i in inputs]}
        if state=="PROPOSED":
            response["answer"]+=" "+ "; ".join(f"Chain {n}: overall {c['overall_mm']} mm, sum {c['sum_mm']} mm, difference {c['difference_mm']} mm" for n,c in enumerate(result["chain_checks"],1))+". No scale or construction approval."
            from src.application.services.engineering_dossier import export_engineering_dossier
            try:response["artifact_receipt"]=export_engineering_dossier(db,global_db,project_id,task.run_id,project_output="Working")
            except (ValueError,OSError,TypeError,KeyError,ImportError) as exc:response["answer"]+=" Draft export held: "+str(exc)
        return response
    if not validate_current_context(ctx):return finish("HOLD","Set the current engineering role, discipline and stage first.")
    task.advance("CONTEXT_RESOLVED",context=ctx)
    task.advance("METHOD_SELECTED",method={"procedure":"U03","algorithm":"Review geometrically coincident written dimension chains in an explicitly selected view; exact written values, deterministic sum/subtract, engineer confirms scope"})
    try:
        if not isinstance(selection,dict) or set(selection)!={"kind","view","displayed_register_sha256"} or selection["kind"]!=KIND:raise ValueError("Select and review an exact drawing view first.")
        r,inputs,result=snapshot(db,selection["view"],selection["displayed_register_sha256"])
        if len(result["chain_checks"])>20:raise ValueError("Select fewer chains in a smaller drawing view.")
        task.advance("EVIDENCE_BOUND",evidence_plan=inputs,method_authority="REVIEW_ONLY",authority_holds=result["holds"])
        task.advance("EXECUTING")
        for c in result["chain_checks"]:
            for op,values,expected in (("sum",c["segment_values_mm"],c["sum_mm"]),("subtract",[c["sum_mm"],c["overall_mm"]],c["difference_mm"])):
                tool=task.execute("calculator.local",{"operation":op,"inputs":values});tools.append(tool)
                if Decimal(tool["tool_response"]["result"]["computed_result"])!=Decimal(expected):raise ValueError("Independent arithmetic disagreement.")
        # Exact original and context rechecked before writing candidate fact.
        if get_engineering_context(db,project_id)!=ctx:raise ValueError("Current engineering context changed.")
        fid=save_review(db,r)
        task.advance("CHECKED",checks=[{"check":"Exact current native text, vectors, candidate shaft intervals and shared joint occurrences","status":"PASS"},
                    {"check":"Deterministic arithmetic on authored written dimensions","status":"PASS"},{"check":"Engineering applicability and same extent","status":"ENGINEER_REVIEW_ONLY"}])
        return finish("PROPOSED",result["summary"])
    except (ValueError,OSError,KeyError,TypeError,RuntimeError,ImportError,ArithmeticError) as exc:return finish("HOLD",str(exc))


def validate_saved_review(db,project_id,work):
    selection=work["view_chain_selection"]
    r,inputs,result=snapshot(db,selection["view"],selection["displayed_register_sha256"])
    if canonical([inputs,result])!=canonical([work["inputs"],work["result"]]):raise ValueError("Saved drawing view or arithmetic changed.")
    fid=_fact(db,r).fact_id
    if fid!=work.get("view_fact_id"):raise ValueError("Saved view fact binding changed.")
    from src.application.services.fact_source_review import fact_source_review
    if fact_source_review(db,fid)["status"]!="REVIEW_ONLY":raise ValueError("Saved view evidence changed.")
    expected=[Decimal(x) for c in result["chain_checks"] for x in (c["sum_mm"],c["difference_mm"])]
    actual=[Decimal(x["tool_response"]["result"]["computed_result"]) for x in work["tool_results"]]
    if expected!=actual:raise ValueError("Saved calculator receipt differs from verified arithmetic.")
