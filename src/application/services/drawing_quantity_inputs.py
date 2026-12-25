"""Bind engineer-selected PDFium measurement receipts to U03 source inputs.

No caller value becomes a calculator argument until the exact current
archived drawing and calibration are recomputed. This is provisional geometry
review, not semantic object classification or approved quantity takeoff.
"""
from decimal import Decimal
import math
import json

from src.application.services.file_inspector_presentation import measure_archived_pdf_line
from src.engine.extractors.pdfium_vector_evidence import canonical


PAIRED_WRITTEN_STATUS="WRITTEN_PAIRED_DIMENSION_REVIEW_ONLY"
WRITTEN_STATUSES=frozenset(("WRITTEN_RECTANGLE_INPUT_REVIEW_ONLY",PAIRED_WRITTEN_STATUS))


def _explicit_dimension_mm(text):
    """Exact authored units only; do not infer a default or round."""
    import re
    ft=re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:['′]|ft)(?:\s*[-–]?\s*(\d+(?:\.\d+)?)\s*(?:[\"″]|in))?",text,re.I)
    if ft:
        feet=Decimal(ft[1]);inch=Decimal(ft[2] or "0")
        if ft[2] is not None and (feet!=feet.to_integral_value() or inch>=12):
            raise ValueError("Ambiguous compounded feet/inches.")
        value=feet*Decimal("304.8")+inch*Decimal("25.4")
    else:
        simple=re.fullmatch(r"(\d+(?:\.\d+)?)\s*(mm|cm|m|in|[\"″])",text,re.I)
        if not simple:raise ValueError("Both written sides need explicit supported units.")
        factors={"mm":Decimal(1),"cm":Decimal(10),"m":Decimal(1000),"in":Decimal("25.4"),'"':Decimal("25.4"),"″":Decimal("25.4")}
        value=Decimal(simple[1])*factors[simple[2].lower()]
    if not value.is_finite() or not 0<value<=1000000:
        raise ValueError("Written side outside bounded positive measurement range.")
    return value


def selected_written_pair(db,project_id,selection):
    """One engineer-selected room label with an exact adjacent two-side note.

    No inferred unit, scale, boundary, orientation, shape or net floor area.
    The pair is an arithmetic gross rectangle envelope only.
    """
    import re
    from src.application.services.drawing_note_review import _pdf_note
    from src.application.services.pdfium_raw_text_review import read_page
    if db.project_id!=project_id:raise ValueError("Drawing project mismatch.")
    receipt=_pdf_note(db,selection)
    labels=receipt["labels"]
    if len(labels)!=2:
        raise ValueError("Select exactly one room/detail name and its single paired dimension note.")
    name,dimensions=labels
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 -]{1,59}",name["literal"]):
        raise ValueError("Select an explicit room/detail name.")
    a,b=dimensions["source_char_range"]
    native=read_page(db,receipt["file_version_id"],receipt["page"])
    chars=native["characters"][a:b]
    if not 0<=a<b<=len(native["characters"]) or "".join(c["text"] for c in chars)!=dimensions["literal"]:
        raise ValueError("Paired dimension text does not match exact native source characters.")
    # Both labels are in the same small directly selected region and must
    # share a neighboring aligned text lane in the declared page rotation.
    rot=native["manifest"]["rotation"]
    def turn(x,y):return {0:(x,y),90:(y,-x),180:(-x,-y),270:(-y,x)}[rot]
    def box(label):
        x0,y0,x1,y1=label["bbox_user_points"]
        p,q=turn(x0,y0),turn(x1,y1)
        return (min(p[0],q[0]),min(p[1],q[1]),max(p[0],q[0]),max(p[1],q[1]))
    n,d=box(name),box(dimensions)
    height=max(n[3]-n[1],d[3]-d[1])
    overlap=min(n[2],d[2])-max(n[0],d[0])
    gap=max(n[1],d[1])-min(n[3],d[3])
    if height<=0 or overlap<=0 or gap < -height*.15 or gap>height*2.5:
        raise ValueError("Selected labels are not one neighboring named dimension note.")
    # Exact distinct source literal spans; require a single explicit x sign.
    m=re.fullmatch(r"(.+?)\s*[xX×]\s*(.+)",dimensions["literal"])
    if not m:raise ValueError("Select one explicit paired dimension note (length x width).")
    base={"status":PAIRED_WRITTEN_STATUS,"project_id":project_id,
          "file_version_id":receipt["file_version_id"],"source_sha256":receipt["source_sha256"],
          "page_no":receipt["page"],"source_manifest_sha256":receipt["text_manifest"],
          "selection":selection,"named_note":receipt,"selection_scope":"ENGINEER_SELECTED_EXPLICIT_PAIRED_DIMENSION_ENVELOPE",
          "quantity_approved":False}
    result={}
    for i,field in enumerate(("length","width"),1):
        raw=m[i];literal=raw.strip();start,end=m.span(i)
        start+=len(raw)-len(raw.lstrip());end-=len(raw)-len(raw.rstrip())
        selected=chars[start:end]
        if not selected or any(c.get("pdfium_generated_flag")!=0 or c.get("unicode_map_error_flag")!=0 or not c.get("bbox_user_points") for c in selected if not c["text"].isspace()):
            raise ValueError("Written side contains unresolved or generated character evidence.")
        value=_explicit_dimension_mm(literal)
        result[field]={**base,"field":field,"number":{"literal":literal,"source_char_range":[a+start,a+end]},
                       "unit":"mm","length_mm":str(value)}
    return json.loads(canonical(result))


def bind_receipt(db, project_id, field, receipt):
    if isinstance(receipt,dict) and receipt.get("status")==PAIRED_WRITTEN_STATUS:
        actual=selected_written_pair(db,project_id,receipt["selection"])[field]
        if canonical(actual)!=canonical(receipt):raise ValueError("Paired written receipt differs from exact archived source.")
        row=db.execute("SELECT source_path,archive_relpath,sha256 FROM file_versions WHERE file_version_id=?",(receipt["file_version_id"],)).fetchone()
        return {"input_kind":"DRAWING_MEASUREMENT","field":field,
                "quote":f"{field}: {actual['number']['literal']} (selected {actual['named_note']['labels'][0]['literal']} paired written dimension, no scaling)",
                "source_path":row["source_path"],"file_version_id":receipt["file_version_id"],
                "location":f"Page {receipt['page_no']} | native chars {actual['number']['source_char_range']}",
                "archive_relpath":row["archive_relpath"],"source_sha256":row["sha256"],
                "source_unit":"mm","source_value_mm":actual["length_mm"],"receipt":actual,"classification":"DRAWING_REVIEW_ONLY"}
    if isinstance(receipt,dict) and receipt.get("status")=="WRITTEN_RECTANGLE_INPUT_REVIEW_ONLY":
        actual=selected_written_receipt(db,project_id,receipt["file_version_id"],receipt["page_no"],receipt["numeric_point"],receipt["unit_note_point"],receipt["view_bbox"])
        if canonical(actual)!=canonical(receipt):raise ValueError("Written drawing receipt differs from exact archived source.")
        row=db.execute("SELECT source_path,archive_relpath,sha256 FROM file_versions WHERE file_version_id=?",(receipt["file_version_id"],)).fetchone()
        return {"input_kind":"DRAWING_MEASUREMENT","field":field,"quote":f"{field}: {actual['number']['literal']} (selected written dimension, no scaling)","source_path":row["source_path"],"file_version_id":receipt["file_version_id"],"location":f"Page {receipt['page_no']} | native chars {actual['number']['source_char_range']}","archive_relpath":row["archive_relpath"],"source_sha256":row["sha256"],"source_unit":"mm","source_value_mm":actual["length_mm"],"receipt":actual,"classification":"DRAWING_REVIEW_ONLY"}
    if not isinstance(receipt, dict) or receipt.get("status")!="REVIEW_ONLY":
        raise ValueError("A source-reviewed drawing measurement is required.")
    if receipt.get("project_id")!=project_id or db.project_id!=project_id:
        raise ValueError("Drawing measurement project mismatch.")
    row=db.execute("""SELECT fv.sha256,fv.archive_relpath,fv.source_path FROM file_versions fv
                 JOIN file_registry fr ON fr.file_id=fv.file_id
                 JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
                 JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id)
                 WHERE fr.project_id=? AND fv.file_version_id=? AND er.status IN ('SUCCESS','PARTIAL')""",
                 (project_id,receipt.get("file_version_id"))).fetchone()
    if not row or row["sha256"]!=receipt.get("source_sha"):
        raise ValueError("Drawing source revision changed or not current.")
    from src.infra.persistence.original_archive import current_mounted_source_matches
    if not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"]):
        raise ValueError("Drawing source revision changed before current intake.")
    # PARTIAL is admissible only for this selected PDFium proof. The original
    # native page, complete vector manifest, scale policy and selection are
    # independently checked below. Other holds and project readiness stand.
    manifest=receipt.get("source_manifest_sha256")
    if not manifest:
        raise ValueError("Source-bound PDFium vector manifest required.")
    manual=receipt.get("view_origin")=="USER_SELECTED"
    actual=measure_archived_pdf_line(db,file_version_id=receipt["file_version_id"],page_no=receipt["page_no"],
        expected_vector_manifest=manifest,viewport_index=receipt.get("viewport_index"),
        label_index=receipt["label"]["label_index"],anchor_line=receipt["anchor_line"],measured_line=receipt["measured_line"],
        manual_box=receipt["view_bbox"] if manual else None,manual_view_note="Engineer selected one preview view" if manual else "")
    if actual.get("status")!="REVIEW_ONLY" or canonical(actual)!=canonical(receipt):
        raise ValueError("Drawing receipt differs from the recomputed exact source, view, value or units.")
    actual=json.loads(canonical(actual))
    value=Decimal(str(actual["length_mm"]))
    if not value.is_finite() or value<=0:
        raise ValueError("Invalid source-linked physical dimension.")
    return {"input_kind":"DRAWING_MEASUREMENT","field":field,
            "quote":f"{field}: {value} mm (reviewed drawing stroke; anchor {actual['label']['literal']})",
            "source_path":row["source_path"],"file_version_id":receipt["file_version_id"],
            "location":f"Page {receipt['page_no']} | Occurrence {receipt['measured_occurrence']}",
            "archive_relpath":row["archive_relpath"],"source_sha256":row["sha256"],
            "source_unit":"mm","source_value_mm":str(value),"receipt":actual,
            "classification":"DRAWING_REVIEW_ONLY"}


def revalidate_input(db, project_id, item):
    rebound=bind_receipt(db,project_id,item["field"],item["receipt"])
    supplied={k:v for k,v in item.items() if k!="value_m"}
    if canonical(rebound)!=canonical(supplied):
        raise ValueError("Saved drawing input does not match its exact source receipt.")
    if "value_m" in item and Decimal(item["value_m"])!=Decimal(rebound["source_value_mm"])*Decimal("0.001"):
        raise ValueError("Drawing unit conversion differs from the exact source value.")
    return Decimal(rebound["source_value_mm"]),"mm"


def validate_rectangle(inputs):
    """One selected view, one calibration, distinct adjacent orthogonal sides.

    The engineer selects the rectangle; this is not an automatic rectangle
    detector, net-area takeoff, or proof of element identity/closure.
    """
    if [i.get("field") for i in inputs]!=["length","width"]:
        raise ValueError("Two explicitly selected rectangle sides are required.")
    a,b=[i["receipt"] for i in inputs]
    paired=[x.get("status")==PAIRED_WRITTEN_STATUS for x in (a,b)]
    if any(paired):
        if not all(paired) or a.get("field")!="length" or b.get("field")!="width" or any(canonical(a[k])!=canonical(b[k]) for k in ("file_version_id","page_no","source_manifest_sha256","selection","named_note","selection_scope")):
            raise ValueError("Both dimensions must come from the same exact selected paired note.")
        if a["number"]["source_char_range"]==b["number"]["source_char_range"]:
            raise ValueError("Distinct written sides are required.")
        return
    written=[x.get("status")=="WRITTEN_RECTANGLE_INPUT_REVIEW_ONLY" for x in (a,b)]
    if any(written):
        if not all(written):raise ValueError("Do not mix written and scaled dimensions.")
        if any(canonical(a[k])!=canonical(b[k]) for k in ("file_version_id","page_no","source_manifest_sha256","view_bbox","selection_scope")):raise ValueError("Select the same exact source view for both written dimensions.")
        if a["number"]["source_char_range"]==b["number"]["source_char_range"]:raise ValueError("Select two distinct written dimensions.")
        p,q=a["shaft_endpoints"];r,s=b["shaft_endpoints"]
        u=(q[0]-p[0],q[1]-p[1]);v=(s[0]-r[0],s[1]-r[1])
        length=math.hypot(*u)*math.hypot(*v)
        if length<=0 or abs(u[0]*v[0]+u[1]*v[1])/length>1e-4:raise ValueError("Selected authored dimension shafts are not orthogonal.")
        return
    fields=("file_version_id","page_no","source_manifest_sha256","viewport_index",
            "view_bbox","view_origin","anchor_occurrence","label","mm_per_page_point")
    if any(canonical(a[k])!=canonical(b[k]) for k in fields):
        raise ValueError("Rectangle sides must share the exact same version, view and calibration.")
    if a["measured_occurrence"]==b["measured_occurrence"]:
        raise ValueError("Two distinct source strokes are required.")
    p,q=a["measured_points"];r,s=b["measured_points"]
    u=(q[0]-p[0],q[1]-p[1]);v=(s[0]-r[0],s[1]-r[1])
    lengths=math.hypot(*u)*math.hypot(*v)
    if lengths<=0 or abs(u[0]*v[0]+u[1]*v[1])/lengths>1e-5:
        raise ValueError("Selected rectangle sides are not orthogonal.")
    if min(math.dist(x,y) for x in (p,q) for y in (r,s))>0.01:
        raise ValueError("Selected rectangle sides do not share a source corner.")


def find_parallel_edges(db, project_id, receipt, *, max_separation_mm=500):
    """Review possible paired edges of one selected, calibrated native line.

    Re-bind the exact current source and calibration before using any geometry.
    Results are geometric observations, not walls/materials/facts or takeoff.
    Search only fully contained, simple native strokes in the selected view.
    """
    from src.application.services.pdfium_measurement_evidence import build_review_metadata
    from src.analysis_engine.geometry_rules import parallel_edge_metrics,classify_wall_kind
    if type(max_separation_mm) not in (int,float) or not 0<max_separation_mm<=5000:
        raise ValueError("Provide a bounded positive edge separation (up to 5000 mm).")
    base=bind_receipt(db,project_id,"edge",receipt)["receipt"]
    meta=build_review_metadata(db,base["file_version_id"],base["page_no"])
    vector=meta["native_vector_evidence"]
    if vector["source_manifest_sha256"]!=base["source_manifest_sha256"]:
        raise ValueError("Drawing geometry changed during review.")
    paths=vector["paths"]
    if len(paths)>20000:
        raise ValueError("Too many native strokes for a bounded edge review.")
    p,q=base["measured_points"]
    scale=base["mm_per_page_point"]
    bounds=base["view_bbox"]
    candidates=[]
    excluded={tuple(base["anchor_line"]),tuple(base["measured_line"])}
    for path in paths:
        selector=(path["path_order"],1)
        if selector in excluded:
            continue
        # build_review_metadata already restricted these to independent simple strokes.
        if path.get("level")!=0 or path.get("kind")!="s" or len(path.get("items",[]))!=1 or path["items"][0][0]!="l":
            continue
        _,r,s=path["items"][0]
        if not all(bounds[0]<x<bounds[2] and bounds[1]<y<bounds[3] for x,y in (r,s)):
            continue
        metrics=parallel_edge_metrics(p,q,r,s,scale,max_separation_mm)
        if metrics is None:
            continue
        if len(candidates)>=100:
            raise ValueError("More than 100 parallel-edge candidates; select a smaller view or separation.")
        hint,_,_=classify_wall_kind(metrics["separation_mm"],"")
        candidates.append({"source_occurrence":path["source_occurrence"],"line_selector":list(selector),
                           "points":[list(r),list(s)],**metrics,
                           "thickness_band_hint":hint,"classification":"UNCONFIRMED_GEOMETRY_HINT"})
    candidates.sort(key=lambda r:(r["separation_mm"],-r["overlap_mm"],r["source_occurrence"]))
    return {"status":"PARALLEL_EDGE_REVIEW_ONLY","source_receipt":base,"candidates":candidates,
            "source_strokes_checked":len(paths),"max_separation_mm":max_separation_mm,
            "engineering_element_verified":False,"quantity_approved":False}


def selected_written_receipt(db,project_id,file_version_id,page_no,numeric_point,unit_note_point,view_bbox):
    """Same written-size inspector evidence, now a review-only calculation input.
    The selected view and orthogonal authored dimension shafts constrain scope;
    source labels, never page lengths, supply numeric values."""
    from src.application.services.file_inspector_presentation import resolve_inspector_version,verified_inspector_archive
    from src.application.services.pdfium_dimension_relationships import attach_dimension_relationships
    from src.application.services.pdfium_raw_vector_review import read_page
    from src.engine.extractors.pdf_written_observation import select_written_text
    from src.engine.extractors.pdf_written_anchor import _box,_contains
    from src.infra.services.document_reader_process import execute_document_review
    from src.infra.persistence.original_archive import current_mounted_source_matches
    if db.project_id!=project_id:raise ValueError("Drawing project mismatch.")
    row=resolve_inspector_version(db,file_version_id=file_version_id)
    if row["registry_project_id"]!=project_id or not db.execute("SELECT 1 FROM documents WHERE project_id=? AND abs_path=? AND file_hash=?",(project_id,row["source_path"],row["sha256"])).fetchone() or not current_mounted_source_matches(db.root_dir,row["source_path"],row["sha256"]):raise ValueError("Written drawing source revision changed.")
    archive=verified_inspector_archive(db,row)
    raw=read_page(db,file_version_id,page_no)
    if raw["status"]!="RAW_VECTOR_CAPTURED":raise ValueError("Exact native vector source relationship unavailable.")
    rec,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_vector_manifest","page":page_no})
    if any(rec["vector_manifest"].get(k)!=raw["manifest"].get(k) for k in ("schema","source_sha256","page_no","backend","status","counts","chunks","chunk_set_sha256","bytes")):raise ValueError("Exact native vector original recapture differs.")
    source,_,_=execute_document_review(archive,row["sha256"],{"kind":"pdf_written","page":page_no,"backend":"pdfium"})
    if source.get("source_text_origin")=="PDF_PRODUCER_REPORTS_OCR":raise ValueError("OCR is not native written evidence.")
    source=attach_dimension_relationships(db,file_version_id,page_no,source)
    box=_box(view_bbox);pagebox=_box(source["page_frame"]["page_box"])
    if not all(_contains(pagebox,p) for p in (box[:2],box[2:])):raise ValueError("Selected view exceeds exact page.")
    r=select_written_text(source,numeric_point,unit_note_point)
    textmeta=db.execute("SELECT metadata_json FROM pdf_pages WHERE file_version_id=? AND page_no=?",(file_version_id,page_no)).fetchone()
    if not textmeta or json.loads(textmeta[0]).get("evidence_quality")=="NATIVE_FONT_MAPPING_UNVERIFIED":raise ValueError("Native font mapping unverified.")
    from src.application.services.pdfium_raw_text_review import read_page as read_text
    native_text=read_text(db,file_version_id,page_no)
    if native_text.get("status")!="NATIVE_TEXT_CAPTURED":raise ValueError("Exact native character receipt unavailable.")
    for selection in (r["number"],r.get("unit_note")):
        if selection is None:continue
        a,b=selection["source_char_range"]
        chars=native_text["characters"][a:b]
        if not 0<=a<b<=len(native_text["characters"]) or "".join(c["text"] for c in chars)!=selection["literal"] or any(c["pdfium_generated_flag"]!=0 or c["unicode_map_error_flag"]!=0 or not c.get("bbox_user_points") for c in chars if not c["text"].isspace()):raise ValueError("Selected native character evidence differs or is unresolved.")
    if r["status"]!="WRITTEN_TEXT_REVIEW_ONLY" or r["number"].get("kind") not in ("PRINTED_DIMENSION",None):raise ValueError("Select a literal, unconditional authored dimension.")
    links=r["source_dimension_context"]["relationships"]
    if len(links)!=1 or links[0]["status"]!="DIMENSION_SOURCE_RELATIONSHIP_REVIEW_ONLY" or len(links[0]["label_candidates"])!=1:raise ValueError("Select one unambiguous authored dimension shaft relationship.")
    link=links[0];ends=link.get("arrow_tip_interval") or (link.get("shaft") or {}).get("points")
    if not ends or len(ends)!=2:raise ValueError("Exact dimension endpoints unavailable.")
    if not all(box[0]<x<box[2] and box[1]<y<box[3] for x,y in (*ends,r["number"]["bbox"][:2],r["number"]["bbox"][2:])):raise ValueError("Written dimension lies outside selected view.")
    # Source numeric literals only. Unsupported fractions or conditional values hold.
    factors={"mm":Decimal(1),"cm":Decimal(10),"m":Decimal(1000),"in":Decimal("25.4"),"ft":Decimal("304.8")}
    v=Decimal(str(r["value"]))*factors[r["unit"]]
    if not v.is_finite() or v<=0:raise ValueError("Invalid exact written dimension.")
    return json.loads(canonical({**r,"status":"WRITTEN_RECTANGLE_INPUT_REVIEW_ONLY","project_id":project_id,"file_version_id":file_version_id,
        "source_manifest_sha256":raw["manifest"]["chunk_set_sha256"],"numeric_point":numeric_point,"unit_note_point":unit_note_point,
        "view_bbox":list(box),"shaft_endpoints":ends,"length_mm":str(v),"selection_scope":"ENGINEER_SELECTED_GROSS_RECTANGLE_ENVELOPE"}))

WRITTEN_DIMENSION_FACT="project.observation.written_drawing_dimension"
WRITTEN_DIMENSION_METHOD="WRITTEN_DRAWING_DIMENSION_EXACT_SOURCE_V1"


def written_dimension_facts(db,project_id,inputs):
    """Immutable candidate observations only; never promote a selected dimension."""
    from hashlib import sha256
    from src.domain.facts.models import Fact,FactInput,FactStatus,ValueType
    for item in inputs:
        r=item.get("receipt") or {}
        if r.get("status") not in WRITTEN_STATUSES:continue
        val={"literal":r["number"]["literal"],"written_unit":r["unit"] if r.get("status")!=PAIRED_WRITTEN_STATUS else "explicit unit in literal; normalized to mm","normalized_mm":r["length_mm"],"page":r["page_no"],"source_char_range":r["number"]["source_char_range"],"scope":r["selection_scope"]}
        loc={"receipt":r,"field":item["field"]}
        fid="fact_written_drawing_"+sha256(canonical([project_id,item["file_version_id"],val,loc]).encode()).hexdigest()
        yield Fact(fid,project_id,WRITTEN_DIMENSION_FACT,"written_drawing_dimension",str(r["number"]["source_char_range"]),{"file_version_id":item["file_version_id"]},{"authority":"SOURCE_OBSERVATION_REVIEW_ONLY"},ValueType.JSON,val,None,FactStatus.CANDIDATE,1.0,WRITTEN_DIMENSION_METHOD,[FactInput(item["file_version_id"],loc,"deterministic")],db._ts(),db._ts())


def verify_written_dimension_facts(db,project_id,inputs):
    for f in written_dimension_facts(db,project_id,inputs):
        stored=db.execute("SELECT status,fact_type,method_id,value_json FROM facts WHERE fact_id=? AND project_id=?",(f.fact_id,project_id)).fetchone()
        loc=db.execute("SELECT file_version_id,location_json,input_kind FROM fact_inputs WHERE fact_id=?",(f.fact_id,)).fetchall()
        if not stored or tuple(stored[:3])!=("CANDIDATE",WRITTEN_DIMENSION_FACT,WRITTEN_DIMENSION_METHOD) or json.loads(stored[3])!=f.value or {(x[0],canonical(json.loads(x[1])),x[2]) for x in loc}!={(i.file_version_id,canonical(i.location),i.input_kind) for i in f.inputs}:raise ValueError("Written dimension candidate or lineage differs.")


def review_written_dimension_fact(db,fact,result):
    try:
        loc=db.execute("SELECT file_version_id,location_json FROM fact_inputs WHERE fact_id=?",(fact["fact_id"],)).fetchall()
        if len(loc)!=1:raise ValueError("Expected one exact written source.")
        x=json.loads(loc[0][1]);item=bind_receipt(db,db.project_id,x["field"],x["receipt"])
        if item["file_version_id"]!=loc[0][0]:raise ValueError("Source version changed.")
        f=next(written_dimension_facts(db,db.project_id,[item]));verify_written_dimension_facts(db,db.project_id,[item])
        if f.fact_id!=fact["fact_id"]:raise ValueError("Written candidate identity changed.")
        result.update(status="REVIEW_ONLY",reason="EXACT_WRITTEN_DRAWING_OBSERVATION",unique_matching_hashes=1,matches=[{"relation":"WRITTEN_DRAWING_DIMENSION","source_path":item["source_path"],"file_version_id":item["file_version_id"],"page_no":item["receipt"]["page_no"],"location_label":item["location"],"literal":item["quote"]}])
    except (ValueError,OSError,RuntimeError,KeyError,TypeError,StopIteration,ArithmeticError):result["reason"]="WRITTEN_DIMENSION_SOURCE_OR_CANDIDATE_CHANGED"
    return result
