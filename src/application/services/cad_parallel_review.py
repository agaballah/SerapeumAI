"""Source-backed native DXF planar parallel-edge review, using the PDF geometry kernel."""
import json
import re
import math

from src.application.services.engineering_boq_workflow import _source,UNITS
from src.analysis_engine.geometry_rules import parallel_edge_metrics,classify_wall_kind
from src.infra.persistence.original_archive import sha256_file

LAYER_COMMAND=re.compile(r'^\s*find\s+parallel\s+edges\s+in\s+"([^"\r\n]+\.dxf)"\s+layer\s+"([^"\r\n]+)"\s*\.?\s*$',re.I)
COMMAND=re.compile(r'^\s*find\s+parallel\s+edges\s+in\s+"([^"\r\n]+\.dxf)"\s+handle\s+([0-9a-f]+)(?:\s+edge\s+([1-9]\d{0,3}))?\s*\.?\s*$',re.I)


def native_cad_inventory(archive,op):
    """Source-only native modelspace inventory, with selected layer geometry."""
    import ezdxf
    drawing=ezdxf.readfile(str(archive));model=drawing.modelspace()
    code=int(drawing.header.get("$INSUNITS",0))
    if len(model)>20000:raise ValueError("Drawing exceeds bounded modelspace review.")
    layer=None
    if op["kind"]=="cad_layer":
        handle,layer=op["handle"],op["layer"]
        if handle is not None:
            anchor=next((e for e in model if str(e.dxf.handle).upper()==handle.upper()),None)
            if anchor is None or anchor.dxftype() not in ("LINE","LWPOLYLINE"):
                raise ValueError("Named straight modelspace source entity not found.")
            layer=anchor.dxf.layer
        elif not any(e.dxf.layer==layer for e in model):raise ValueError("Exact modelspace layer not found.")
    entities=[];vertices=0
    for ent in model:
        if layer is not None and ent.dxf.layer!=layer:continue
        result={"handle":str(ent.dxf.handle),"entity_type":ent.dxftype(),"layer":ent.dxf.layer}
        if layer is not None:
            if ent.dxftype()=="LINE":
                result.update(start=list(ent.dxf.start),end=list(ent.dxf.end),thickness=ent.dxf.get("thickness",0))
            elif ent.dxftype()=="LWPOLYLINE":
                points=[list(map(float,p)) for p in ent.get_points("xyseb")]
                vertices+=len(points)
                if vertices>250000:raise ValueError("CAD layer native vertex review budget exceeded.")
                result.update(points=points,closed=bool(ent.closed),elevation=ent.dxf.elevation,extrusion=list(ent.dxf.extrusion),
                              constant_width=ent.dxf.const_width,thickness=ent.dxf.get("thickness",0))
        entities.append(result)
    return {"insunits":code,"layer":layer,"entities":entities}


def _edges(ent,raw):
    """Verify exact stored raw data against independently read native fields."""
    if ent["entity_type"]=="LINE":
        p,q=tuple(ent["start"]),tuple(ent["end"])
        stored=tuple(raw[f"{side}_{axis}"] for side in ("start","end") for axis in "xyz")
        if stored!=p+q:raise ValueError("Stored LINE geometry differs from archived source.")
        if p[2]!=0 or q[2]!=0 or ent["thickness"]!=0:return []
        return [(1,p[:2],q[:2])]
    if ent["entity_type"]=="LWPOLYLINE":
        points=[tuple(p) for p in ent["points"]];stored=raw["vertices"]
        if (raw["vertex_count"]!=len(points) or len(stored)!=len(points)
            or raw["closed"]!=ent["closed"] or raw["elevation"]!=ent["elevation"]
            or raw["extrusion"]!=ent["extrusion"] or raw["constant_width"]!=ent["constant_width"]
            or any(tuple(v[k] for k in ("x","y","start_width","end_width","bulge"))!=pt
                   or v["z"]!=ent["elevation"] for v,pt in zip(stored,points))):
            raise ValueError("Stored LWPOLYLINE geometry differs from archived source.")
        if len(points)>1000 or ent["extrusion"]!=[0,0,1] or ent["elevation"]!=0 or ent["constant_width"]!=0 or ent["thickness"]!=0:return []
        result=[]
        for i,(p,q) in enumerate(zip(points,points[1:]+points[:1] if ent["closed"] else points[1:]),1):
            if p[2:]==(0,0,0):result.append((i,p[:2],q[:2]))
        return result
    return []


def review_cad_edges(db,project_id,name,handle=None,edge=1,*,layer_name=None):
    """Exact current archive + persisted geometry, no unit inference or semantic approval."""
    from src.application.services.engineering_boq_workflow import _cad_review
    if db.project_id!=project_id:
        raise ValueError("Drawing project mismatch.")
    row,archive=_source(db,project_id,name,"dxf")
    source=_cad_review(archive,{"kind":"cad_layer","handle":handle,"layer":layer_name})
    code=source["insunits"]
    if code not in UNITS:raise ValueError("Missing or unsupported explicit DXF insertion units.")
    unit,factor=UNITS[code];scale=float(factor*1000);layer=source["layer"];model=source["entities"]
    candidates=[]; segments=[]; all_edges=0; excluded_entities=0
    for ent in model:
        if ent["layer"]!=layer:
            continue
        if ent["entity_type"] not in ("LINE","LWPOLYLINE"):
            excluded_entities+=1
            continue
        h=ent["handle"]
        stored=db.execute("SELECT entity_type,layer,layout,raw_json FROM cad_entities WHERE file_version_id=? AND handle=?",
                          (row["file_version_id"],h)).fetchone()
        if not stored or stored["entity_type"]!=ent["entity_type"] or stored["layer"]!=layer or str(stored["layout"]).lower() not in ("model","modelspace"):
            raise ValueError("Current CAD source evidence is incomplete or inconsistent.")
        local_edges=_edges(ent,json.loads(stored["raw_json"]))
        if not local_edges:
            excluded_entities+=1
        for index,p,q in local_edges:
            if not all(math.isfinite(x) for point in (p,q) for x in point):
                raise ValueError("Invalid native source coordinate.")
            segments.append((h,index,p,q))
            all_edges+=1
            if all_edges>20000:
                raise ValueError("Too many native edges for bounded review.")
    def edge_record(segment):
        h,index,p,q=segment
        return {"handle":h,"edge":index,"layer":layer,"points":[list(p),list(q)]}

    def compare(first,second):
        metrics=parallel_edge_metrics(first[2],first[3],second[2],second[3],scale,500)
        if metrics is None:
            return
        if len(candidates)>=100:
            raise ValueError("More than 100 candidates; select an individual source handle.")
        hint,_,_=classify_wall_kind(metrics["separation_mm"],layer)
        candidates.append({**edge_record(second),"paired_with":edge_record(first),
                           **metrics,"thickness_band_hint":hint,"classification":"UNCONFIRMED_GEOMETRY_HINT"})

    if handle is not None:
        primary=next((s for s in segments if s[0].upper()==handle.upper() and s[1]==edge),None)
        if primary is None:
            raise ValueError("Selected edge is not a qualified planar straight source segment.")
        for second in segments:
            if second[:2]!=primary[:2]:
                compare(primary,second)
        selected=edge_record(primary)
    else:
        # Bound all-pairs comparisons; stop rather than falsely claim complete
        # understanding of a very dense layer or silently truncate.
        if len(segments)*(len(segments)-1)//2>100000:
            raise ValueError("Layer exceeds bounded pair review; select a source handle.")
        for i,first in enumerate(segments):
            for second in segments[i+1:]:
                compare(first,second)
        selected={"layer":layer,"scope":"EXACT_LAYER"}
    candidates.sort(key=lambda c:(c["separation_mm"],-c["overlap_mm"],c["handle"],c["edge"]))
    if sha256_file(archive)!=row["sha256"]:
        raise ValueError("Archived source changed during review.")
    return {"status":"PARALLEL_EDGE_REVIEW_ONLY","project_id":project_id,
            "source_path":row["source_path"],"file_version_id":row["file_version_id"],
            "source_sha":row["sha256"],"source_unit":unit,"insunits":code,
            "selected":selected,
            "candidates":candidates,"same_layer_edges_checked":all_edges,"same_layer_entities_excluded":excluded_entities,
            "scope":"TOP_LEVEL_MODELSPACE_PLANAR_STRAIGHT_EDGES_ONLY",
            "engineering_element_verified":False,"quantity_approved":False}


def answer_cad_edge_command(db,project_id,query):
    match=COMMAND.fullmatch(query)
    layer_match=LAYER_COMMAND.fullmatch(query)
    if not match and not layer_match:
        return None
    name=(match or layer_match)[1]
    try:
        if match:
            result=review_cad_edges(db,project_id,name,match[2],int(match[3] or 1))
            location=f"Handle {match[2]} edge {match[3] or 1}"
        else:
            result=review_cad_edges(db,project_id,name,layer_name=layer_match[2])
            location=f"Layer {layer_match[2]}"
    except (ValueError,RuntimeError,OSError,KeyError,TypeError,ImportError) as exc:
        return {"answer":f"Drawing edge review unavailable: {exc}","citations":[],"mode":"refused",
                "compliance_status":"PROJECT_SOURCE_NOT_READY"}
    rows=result["candidates"]
    lines=[f"Native DXF {name}, {location}, layer {result['selected']['layer']}, declared units {result['source_unit']}.",
           f"{len(rows)} geometric parallel-edge candidates within 500 mm on the same layer. Not confirmed elements or approved quantities.",
           f"{result['same_layer_edges_checked']} eligible straight edges reviewed; {result['same_layer_entities_excluded']} entities excluded. Blocks, curves, widths and non-planar geometry are not fully evaluated."]
    lines.extend(f"Handle {c['paired_with']['handle']} edge {c['paired_with']['edge']} / {c['handle']} edge {c['edge']}: spacing {c['separation_mm']:.3f} mm; overlap {c['overlap_mm']:.3f} mm." for c in rows[:20])
    if len(rows)>20:
        lines.append("Showing first 20 candidates; narrow to a source handle to inspect more.")
    return {"answer":"\n".join(lines),"citations":[{"source":"project","file":name,
                "table":"cad_entities","file_version_id":result["file_version_id"],"source_sha256":result["source_sha"],
                "layout":"modelspace","location":location}],"mode":"answered",
            "compliance_status":"ANSWERED_WITH_PROJECT_GROUNDED_SUPPORT","cad_edge_review":result,
            "scope_authority":"PROJECT_EVIDENCE","supporting_only":True}
