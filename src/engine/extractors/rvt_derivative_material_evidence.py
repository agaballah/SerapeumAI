"""Bounded material association observations from an RVT scaffold IFC derivative.

Not native Revit material authority. Preserve relation identities, referenced
elements and material graph attributes without inserting them into fact/IFC
governing tables. Do not infer a material when the derivative omits one.
"""
from __future__ import annotations
import math

MAX_NODES=128
MAX_RELATED=10000

def capture_associations(path,source_ids,limit):
    import ifcopenshell
    model=ifcopenshell.file.from_string(path.read_text(encoding="utf-8"))
    rels=model.by_type("IfcRelAssociatesMaterial")
    if len(rels)>limit:
        raise ValueError("RVT derivative material-association record budget exceeded")
    observations=[]
    for rel in rels:
        graph={}
        def encode(value,depth=0):
            if depth>16:raise ValueError("IFC material graph depth exceeded")
            if value is None or isinstance(value,(str,bool,int)):return value
            if isinstance(value,float):
                if not math.isfinite(value):raise ValueError("Nonfinite IFC material attribute")
                return value
            if isinstance(value,(tuple,list)):
                if len(value)>MAX_RELATED:raise ValueError("IFC material aggregate budget exceeded")
                return [encode(x,depth+1) for x in value]
            if isinstance(value,ifcopenshell.entity_instance):
                step=value.id()
                if not step:
                    return {"type":value.is_a(),"literal":str(value)}
                key=str(step)
                if not (value.is_a("IfcMaterialDefinition") or value.is_a("IfcMaterialUsageDefinition") or value.is_a("IfcMaterialList")):
                    return {"step_id":step,"type":value.is_a(),"unexpanded_reference":True}
                if key not in graph:
                    if len(graph)>=MAX_NODES:raise ValueError("IFC material graph node budget exceeded")
                    graph[key]={"step_id":step,"type":value.is_a(),"attributes":{}}
                    attrs=value.get_info(recursive=False)
                    graph[key]["attributes"]={k:encode(v,depth+1) for k,v in attrs.items() if k not in ("id","type")}
                return {"step_id":step,"type":value.is_a()}
            raise TypeError("Unsupported IFC material attribute")
        related=[]
        if len(rel.RelatedObjects)>MAX_RELATED:raise ValueError("IFC association element budget exceeded")
        for obj in rel.RelatedObjects:
            tag=getattr(obj,"Tag",None)
            source_id=str(tag) if tag is not None and str(tag) in source_ids else None
            related.append({"step_id":obj.id(),"type":obj.is_a(),"global_id":getattr(obj,"GlobalId",None),
                            "tag":tag,"native_id_candidate":source_id})
        root=encode(rel.RelatingMaterial)
        observations.append((f"ifc-material-association:{rel.id()}","rvt_derivative_material_association",
                             {"use":"RVT_SCAFFOLD_DERIVATIVE_REVIEW_ONLY",
                              "relation_step_id":rel.id(),"relation_global_id":rel.GlobalId,
                              "related_objects":related,"material_root":root,"material_graph":graph}))
    return observations


def capture_associations_protected(path,source_ids,limit):
    """Re-use the existing native IFC runtime only inside an isolated process."""
    import sys,shutil,tempfile
    from pathlib import Path
    from src.infra.persistence.original_archive import sha256_file
    from src.workers.document_reader_worker import strict_json,require_plain_file
    path=Path(path);sha=sha256_file(path)
    if type(limit) is not int or not 0<=limit<=50000:raise ValueError("Invalid material association limit")
    if getattr(sys,"frozen",False):
        base=Path(sys.executable).resolve().parent/"native_readers"/"ifc"
        python,runner=base/"python.exe",base/"read_ifc.py"
        if not all(p.is_file() and p.resolve().is_relative_to(base) for p in (python,runner)):
            raise ValueError("App-owned isolated IFC material reader unavailable")
        from src.infra.services.windows_dwg_isolation import run_ifc
        with tempfile.TemporaryDirectory(prefix="ifc-read-") as root:
            work=Path(root)/"work";work.mkdir()
            source=work/"source.ifc";output=work/"materials.json";shutil.copyfile(path,source)
            if sha256_file(source)!=sha:raise ValueError("RVT scaffold changed during staging")
            run_ifc(python,runner,source,output,sha256_file(python),rvt_material_limit=limit)
            require_plain_file(output,128*1024*1024)
            payload=strict_json(output.read_bytes())
            if payload.get("source_sha256")!=sha or sha256_file(source)!=sha:raise ValueError("RVT scaffold material receipt mismatch")
    else:
        from src.infra.services.document_reader_process import execute_document_review
        payload,_,_=execute_document_review(path,sha,{"kind":"rvt_materials","limit":limit},suffix=".ifc")
    if sha256_file(path)!=sha:raise ValueError("RVT scaffold changed during material read")
    rows=payload.get("rows")
    if not isinstance(rows,list) or len(rows)>limit:raise ValueError("Material association receipt count mismatch")
    seen=set()
    for row in rows:
        if (not isinstance(row,list) or len(row)!=3 or row[1]!="rvt_derivative_material_association" or not isinstance(row[2],dict)
            or row[2].get("use")!="RVT_SCAFFOLD_DERIVATIVE_REVIEW_ONLY" or row[0]!="ifc-material-association:"+str(row[2].get("relation_step_id"))
            or row[0] in seen or not isinstance(row[2].get("related_objects"),list) or len(row[2]["related_objects"])>MAX_RELATED
            or not isinstance(row[2].get("material_graph"),dict) or len(row[2]["material_graph"])>MAX_NODES):
            raise ValueError("Invalid material association receipt")
        seen.add(row[0])
        for related in row[2]["related_objects"]:
            if not isinstance(related,dict) or related.get("native_id_candidate") is not None:raise ValueError("Unexpected native material identity assertion")
            tag=related.get("tag")
            related["native_id_candidate"]=str(tag) if tag is not None and str(tag) in source_ids else None
    return rows
