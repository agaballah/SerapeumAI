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
