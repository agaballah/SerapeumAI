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


def bind_receipt(db, project_id, field, receipt):
    if not isinstance(receipt, dict) or receipt.get("status")!="REVIEW_ONLY":
        raise ValueError("A source-reviewed drawing measurement is required.")
    if receipt.get("project_id")!=project_id or db.project_id!=project_id:
        raise ValueError("Drawing measurement project mismatch.")
    row=db.execute("""SELECT fv.sha256,fv.archive_relpath,fv.source_path FROM file_versions fv
                 JOIN file_registry fr ON fr.file_id=fv.file_id
                 JOIN documents d ON d.project_id=fr.project_id AND d.abs_path=fv.source_path AND d.file_hash=fv.sha256
                 JOIN extraction_runs er ON er.rowid=(SELECT MAX(rowid) FROM extraction_runs WHERE file_version_id=fv.file_version_id)
                 WHERE fr.project_id=? AND fv.file_version_id=? AND er.status='SUCCESS'""",
                 (project_id,receipt.get("file_version_id"))).fetchone()
    if not row or row["sha256"]!=receipt.get("source_sha"):
        raise ValueError("Drawing source revision changed or not current.")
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
    from src.analysis_engine.geometry_rules import (
        line_length, line_angle_deg, angle_diff_deg, parallel_thickness_mm,
        classify_wall_kind,
    )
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
    direction=((q[0]-p[0])/line_length(p,q),(q[1]-p[1])/line_length(p,q))
    length=line_length(p,q)
    angle=line_angle_deg(p,q)
    bounds=base["view_bbox"]
    candidates=[]
    excluded={tuple(base["anchor_line"]),tuple(base["measured_line"])}
    def projection(point):
        return (point[0]-p[0])*direction[0]+(point[1]-p[1])*direction[1]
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
        if line_length(r,s)<=.001 or angle_diff_deg(angle,line_angle_deg(r,s))>0.0005:
            continue
        low,high=sorted((projection(r),projection(s)))
        overlap=min(length,high)-max(0,low)
        if overlap<=.001:
            continue
        separation=parallel_thickness_mm(p,q,r,s,scale)
        # Coincident strokes, disjoint lines and overly distant lines do not qualify.
        if not .001<separation<=max_separation_mm:
            continue
        if len(candidates)>=100:
            raise ValueError("More than 100 parallel-edge candidates; select a smaller view or separation.")
        hint,_,_=classify_wall_kind(separation,"")
        candidates.append({"source_occurrence":path["source_occurrence"],"line_selector":list(selector),
                           "points":[list(r),list(s)],"separation_mm":separation,
                           "overlap_mm":overlap*scale,"edge_length_mm":line_length(r,s)*scale,
                           "thickness_band_hint":hint,"classification":"UNCONFIRMED_GEOMETRY_HINT"})
    candidates.sort(key=lambda r:(r["separation_mm"],-r["overlap_mm"],r["source_occurrence"]))
    return {"status":"PARALLEL_EDGE_REVIEW_ONLY","source_receipt":base,"candidates":candidates,
            "source_strokes_checked":len(paths),"max_separation_mm":max_separation_mm,
            "engineering_element_verified":False,"quantity_approved":False}
