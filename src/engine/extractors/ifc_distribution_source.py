"""Bounded authored IFC2X3 distribution inventory; no topology/size inference."""
import hashlib,json,re
from src.engine.extractors.ifc_extractor import _exact_step_statements
from src.engine.extractors.pdfium_vector_evidence import canonical

CLASSES=("IfcEnergyConversionDevice","IfcFlowMovingDevice","IfcFlowController","IfcFlowTerminal","IfcFlowSegment","IfcFlowFitting")
PROPERTIES=frozenset(("System Name","System Classification","System Abbreviation"))
FIELD_COUNTS={"elements":5,"ports":5,"ownership":3,"connectivity":4,"types":3,"type_targets":4,"containment":3,"container_targets":4,"system_psets":3,"system_values":4,"system_links":3,"formal_systems":4,"formal_assignments":4}
MAX_ROWS=40_000
MAX_PACKET_BYTES=3*1024*1024
MAX_PAYLOAD_BYTES=24*1024*1024

def _val(v):
    if hasattr(v,"id") and hasattr(v,"is_a"):
        return v.id() if v.id() else [v.is_a().upper(),_val(v.wrappedValue)]
    if isinstance(v,(tuple,list)):return [_val(x) for x in v]
    if v is None or isinstance(v,(str,int,float,bool)):return v
    raise ValueError("Unsupported literal IFC field.")

def capture(path,model):
    if model.schema!="IFC2X3":raise ValueError("This exact distribution source review only supports IFC2X3; other schemas held.")
    rows={k:[] for k in FIELD_COUNTS};wanted=set();byid={}
    def add(k,e,values):
        if sum(map(len,rows.values()))>=MAX_ROWS:raise ValueError("Distribution source row budget exceeded.")
        n=e.id()
        if not n or n in byid:raise ValueError("Repeated or invalid IFC source identity.")
        wanted.add(n);row=[n,e.is_a().upper(),None,[_val(v) for v in values]]
        rows[k].append(row);byid[n]=row
    def indices(e,ix):return [e[i] for i in ix]
    els={e.id():e for c in CLASSES for e in model.by_type(c,include_subtypes=False)}
    ports={e.id():e for e in model.by_type("IfcDistributionPort",include_subtypes=False)}
    if not els:raise ValueError("No supported authored distribution occurrence classes.")
    for e in els.values():add("elements",e,indices(e,(0,2,3,4,7)))
    for e in ports.values():add("ports",e,indices(e,(0,2,3,4,7)))
    for e in model.by_type("IfcRelConnectsPortToElement",include_subtypes=False):
        if e.RelatedElement.id() in els:
            if e.RelatingPort.id() not in ports:raise ValueError("Missing authored port identity.")
            add("ownership",e,indices(e,(0,4,5)))
    for e in model.by_type("IfcRelConnectsPorts",include_subtypes=False):
        if e.RelatingPort.id() not in ports or e.RelatedPort.id() not in ports:raise ValueError("Unsupported authored connection endpoints.")
        add("connectivity",e,indices(e,(0,4,5,6)))
    tt={};ct={};ps={};pv={}
    for c,k,targets in (("IfcRelDefinesByType","types",tt),("IfcRelContainedInSpatialStructure","containment",ct)):
        for e in model.by_type(c,include_subtypes=False):
            if any(v.id() in els for v in e[4]):
                add(k,e,indices(e,(0,4,5)));targets[e[5].id()]=e[5]
    for e in tt.values():add("type_targets",e,indices(e,(0,2,3,4)))
    for e in ct.values():add("container_targets",e,indices(e,(0,2,3,4)))
    for e in model.by_type("IfcRelDefinesByProperties",include_subtypes=False):
        if not any(v.id() in els for v in e.RelatedObjects):continue
        p=e.RelatingPropertyDefinition
        if not p.is_a("IfcPropertySet"):continue
        values=[v for v in p.HasProperties if v.is_a("IfcPropertySingleValue") and v.Name in PROPERTIES]
        if not values:continue
        add("system_links",e,indices(e,(0,4,5)));ps[p.id()]=(p,values);pv.update({v.id():v for v in values})
    for p,values in ps.values():add("system_psets",p,[p.GlobalId,p.Name,values])
    for v in pv.values():add("system_values",v,indices(v,(0,1,2,3)))
    for e in model.by_type("IfcSystem",include_subtypes=False):add("formal_systems",e,indices(e,(0,2,3,4)))
    for e in model.by_type("IfcRelAssignsToGroup",include_subtypes=False):add("formal_assignments",e,indices(e,(0,4,5,6)))
    authored=_exact_step_statements(path,wanted)
    for sid,row in byid.items():row[2]=hashlib.sha256(authored[sid].encode("utf-8")).hexdigest()
    packets={k:sorted(v,key=lambda x:x[0]) for k,v in rows.items()}
    payload={"schema":"ifc-distribution-authored-review/v1","ifc_schema":model.schema,"reader_version":"0.8.5","categories":packets,
             "counts":{k:len(v) for k,v in packets.items()},"can_govern_truth":False}
    validate(payload)
    return payload

def validate(payload):
    if not isinstance(payload,dict) or payload.get("schema")!="ifc-distribution-authored-review/v1" or payload.get("ifc_schema")!="IFC2X3" or payload.get("reader_version")!="0.8.5" or payload.get("can_govern_truth") is not False:raise ValueError("Invalid exact IFC distribution review envelope.")
    cats=payload.get("categories");counts=payload.get("counts")
    if not isinstance(cats,dict) or set(cats)!=set(FIELD_COUNTS) or counts!={k:len(v) for k,v in cats.items()}:raise ValueError("Incomplete IFC distribution packet set.")
    seen=set()
    for k,v in cats.items():
        if not isinstance(v,list) or len(canonical(v).encode())>MAX_PACKET_BYTES:raise ValueError("IFC source packet budget exceeded.")
        ids=[]
        for row in v:
            if (not isinstance(row,list) or len(row)!=4 or type(row[0]) is not int or row[0]<=0 or row[0] in seen or not isinstance(row[1],str) or not re.fullmatch(r"IFC[A-Z0-9_]+",row[1]) or not isinstance(row[2],str) or not re.fullmatch(r"[0-9a-f]{64}",row[2]) or not isinstance(row[3],list) or len(row[3])!=FIELD_COUNTS[k]):raise ValueError("Invalid IFC source packet row.")
            ids.append(row[0]);seen.add(row[0])
        if ids!=sorted(ids):raise ValueError("IFC source packet order changed.")
    if len(seen)>MAX_ROWS or len(canonical(payload).encode())>MAX_PAYLOAD_BYTES:raise ValueError("IFC distribution review aggregate budget exceeded.")
    ids=lambda k:{r[0] for r in cats[k]}
    e=ids("elements");p=ids("ports");tt=ids("type_targets");ct=ids("container_targets");ps=ids("system_psets");pv=ids("system_values")
    if not e or any(r[1] not in {c.upper() for c in CLASSES} for r in cats["elements"]):raise ValueError("Invalid selected distribution class inventory.")
    if any(r[3][1] not in p or r[3][2] not in e for r in cats["ownership"]) or any(r[3][1] not in p or r[3][2] not in p for r in cats["connectivity"]):raise ValueError("IFC source connection identity invalid.")
    for k,u in (("types",tt),("containment",ct),("system_links",ps)):
        if any(not isinstance(r[3][1],list) or not(e&set(r[3][1])) or r[3][2] not in u for r in cats[k]):raise ValueError("IFC source relation target identity invalid.")
    if any(not set(r[3][2])<=pv for r in cats["system_psets"]) or any(r[3][0] not in PROPERTIES for r in cats["system_values"]):raise ValueError("IFC source property membership invalid.")
    return True
