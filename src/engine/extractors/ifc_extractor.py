import logging
import re
import json
import os
import sys
import subprocess
import tempfile
from pathlib import Path
from typing import List, Dict, Any, Optional

from src.engine.extractors.base import BaseExtractor, ExtractionResult

logger = logging.getLogger(__name__)

# Only explicit authored occurrence quantities. Type quantities inherited by
# get_psets are intentionally excluded from this evidence lane.
_QUANTITY_KIND = {"IfcQuantityLength":("LengthValue","LENGTHUNIT","m",1),
                  "IfcQuantityArea":("AreaValue","AREAUNIT","m²",2),
                  "IfcQuantityVolume":("VolumeValue","VOLUMEUNIT","m³",3),
                  "IfcQuantityCount":("CountValue",None,"count",0)}
_PREFIX_EXP = {"EXA":18,"PETA":15,"TERA":12,"GIGA":9,"MEGA":6,"KILO":3,
               "HECTO":2,"DECA":1,"DECI":-1,"CENTI":-2,"MILLI":-3,
               "MICRO":-6,"NANO":-9,"PICO":-12,"FEMTO":-15,"ATTO":-18}


def _ifc_quantity_unit(unit, unit_type, power, depth=0):
    from decimal import Decimal
    if unit is None or depth>4 or getattr(unit,"UnitType",None)!=unit_type:
        return None
    if unit.is_a("IfcSIUnit"):
        expected={1:"METRE",2:"SQUARE_METRE",3:"CUBIC_METRE"}[power]
        prefix=getattr(unit,"Prefix",None)
        if unit.Name!=expected or (prefix is not None and prefix not in _PREFIX_EXP):
            return None
        return Decimal(10)**(_PREFIX_EXP.get(prefix,0)*power)
    if unit.is_a("IfcConversionBasedUnit") and not unit.is_a("IfcConversionBasedUnitWithOffset"):
        component=unit.ConversionFactor
        token=getattr(component.ValueComponent,"wrappedValue",None)
        factor=_ifc_quantity_unit(component.UnitComponent,unit_type,power,depth+1)
        if type(token) not in (float,int) or factor is None:
            return None
        value=Decimal(str(token))
        return value*factor if value.is_finite() and value>0 else None
    return None


def _native_occurrence_quantities(product,projects):
    """Direct relationship, STEP entity IDs and independently explicit unit basis."""
    from decimal import Decimal
    out=[]
    for rel in getattr(product,"IsDefinedBy",[]):
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        definition=rel.RelatingPropertyDefinition
        if not hasattr(definition,"is_a"):
            # IFC4 complex relationship selections are not silently omitted.
            out.append({"relationship_step":rel.id(),"status":"UNSUPPORTED_QUANTITY_RELATIONSHIP"})
            continue
        if not definition.is_a("IfcElementQuantity"):
            continue
        for q in definition.Quantities:
            kind=q.is_a()
            rule=_QUANTITY_KIND.get(kind)
            raw={"relationship_step":rel.id(),"set_step":definition.id(),"set_id":definition.GlobalId,
                 "set_name":definition.Name,"method":definition.MethodOfMeasurement,
                 "quantity_step":q.id(),"quantity_name":q.Name,"quantity_type":kind,
                 "raw_quantity":str(q),"status":"UNIT_OR_VALUE_UNVERIFIED"}
            if rule:
                field,unit_type,label,power=rule
                value=getattr(q,field,None)
                unit=getattr(q,"Unit",None)
                raw.update(value=value,unit_basis="EXPLICIT_QUANTITY_UNIT" if unit else "IFC_PROJECT_UNIT",
                           unit_step=unit.id() if unit else None,unit_raw=str(unit) if unit else None,
                           normalized_unit=label)
                factor=None
                if unit_type is None and unit is None:
                    factor=Decimal(1);raw["unit_basis"]="DIMENSIONLESS_COUNT"
                elif unit_type is not None:
                    if unit is None and len(projects)==1:
                        units=[u for u in getattr(getattr(projects[0],"UnitsInContext",None),"Units",[])
                               if getattr(u,"UnitType",None)==unit_type]
                        if len(units)==1:
                            unit=units[0]
                            raw.update(unit_step=unit.id(),unit_raw=str(unit))
                    if unit is not None:
                        factor=_ifc_quantity_unit(unit,unit_type,power)
                if type(value) in (int,float) and factor is not None:
                    number=Decimal(str(value))
                    if number.is_finite() and number>=0 and (kind!="IfcQuantityCount" or number==number.to_integral_value()):
                        raw.update(status="AUTHORED_VALUE_UNIT_VERIFIED",factor_to_si=str(factor),normalized_value=str(number*factor))
            else:
                raw["status"]="UNSUPPORTED_QUANTITY_KIND"
            out.append(raw)
    return out


def _native_rectangular_solid(product,projects):
    """Bounded analytic source descriptors, no mesh, inferred dimensions or netting.

    Exactly one body, one direct non-boolean normal rectangular extrusion,
    normal local placements and no declared openings. All other shapes remain
    explicit holds; native authoring quantities are kept separately.
    """
    import math
    result={"status":"GEOMETRY_HOLD","reason":"NO_SUPPORTED_DIRECT_RECTANGULAR_SOLID"}
    if not hasattr(product,"id"):
        return result
    result["product_step"]=product.id()
    representation=getattr(product,"Representation",None)
    bodies=[r for r in getattr(representation,"Representations",[]) if r.RepresentationIdentifier=="Body"]
    if len(bodies)!=1 or len(bodies[0].Items)!=1:
        return result
    body=bodies[0];solid=body.Items[0]
    result.update(body_step=body.id(),solid_step=solid.id(),solid_type=solid.is_a())
    if solid.is_a()!="IfcExtrudedAreaSolid" or solid.SweptArea.is_a()!="IfcRectangleProfileDef":
        return result
    profile=solid.SweptArea
    result.update(profile_step=profile.id(),profile_type=profile.is_a(),profile_raw=str(profile),
                  solid_raw=str(solid))
    if getattr(product,"HasOpenings",[]):
        return {**result,"reason":"DECLARED_OPENINGS_REQUIRE_NET_GEOMETRY"}
    if profile.ProfileType!="AREA":
        return {**result,"reason":"PROFILE_NOT_AREA"}
    d=tuple(solid.ExtrudedDirection.DirectionRatios)
    if len(d)!=3 or not all(math.isfinite(x) for x in d) or d[0]!=0 or d[1]!=0 or abs(d[2])<=0:
        return {**result,"reason":"EXTRUSION_NOT_NORMAL_TO_PROFILE"}
    # IFC local placement is rigid, not mapped/scaled geometry. Refuse
    # unsupported placement classes/cycles or invalid axis vectors.
    def valid_placement(axis,dimensions):
        if axis is None:
            return True
        if axis.is_a()!=f"IfcAxis2Placement{dimensions}D":
            return False
        loc=tuple(axis.Location.Coordinates)
        if len(loc)!=dimensions or not all(math.isfinite(x) for x in loc):
            return False
        vectors=[]
        for attr in ("Axis","RefDirection"):
            direction=getattr(axis,attr,None)
            if direction is None:continue
            v=tuple(direction.DirectionRatios)
            if len(v)!=dimensions or not all(math.isfinite(x) for x in v) or not math.hypot(*v)>0:
                return False
            vectors.append(v)
        if dimensions==3 and len(vectors)==2:
            u,v=vectors
            cross=(u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0])
            if not math.hypot(*cross)>1e-12*math.hypot(*u)*math.hypot(*v):return False
        return True
    if not valid_placement(getattr(profile,"Position",None),2) or not valid_placement(getattr(solid,"Position",None),3):
        return {**result,"reason":"UNVERIFIED_PROFILE_OR_SOLID_PLACEMENT"}
    placement=getattr(product,"ObjectPlacement",None);visited=set()
    while placement is not None:
        if placement.id() in visited or len(visited)>=64 or placement.is_a()!="IfcLocalPlacement":
            return {**result,"reason":"UNSUPPORTED_PRODUCT_PLACEMENT"}
        visited.add(placement.id())
        axis=placement.RelativePlacement
        if not valid_placement(axis,3):
            return {**result,"reason":"UNVERIFIED_PRODUCT_PLACEMENT"}
        placement=placement.PlacementRelTo
    dims=(profile.XDim,profile.YDim,solid.Depth)
    if any(type(v) not in (float,int) or not math.isfinite(v) or v<=0 for v in dims):
        return {**result,"reason":"INVALID_SOLID_DIMENSIONS"}
    units=[u for u in getattr(getattr(projects[0],"UnitsInContext",None),"Units",[])
           if getattr(u,"UnitType",None)=="LENGTHUNIT"] if len(projects)==1 else []
    factor=_ifc_quantity_unit(units[0],"LENGTHUNIT",1) if len(units)==1 else None
    if factor is None:
        return {**result,"reason":"EXPLICIT_LENGTH_UNIT_UNVERIFIED"}
    return {**result,"status":"RECTANGULAR_EXTRUSION_SOURCE_VERIFIED","reason":None,
            "dimensions_raw":[str(x) for x in dims],"direction_ratios":list(d),
            "unit_step":units[0].id(),"unit_raw":str(units[0]),"length_factor_to_m":str(factor),
            "opening_count":0,"scope":"SINGLE_DIRECT_RECTANGULAR_SOLID_NO_DECLARED_OPENINGS"}


# Exact authored statements, not reader-specific numeric formatting.
_STEP_TOKEN = re.compile(rb"''|'|\"|/\*|\*/|;|#([0-9]+)[ \t\r\n\f]*=")


def _exact_step_statements(file_path, wanted):
    """Return only requested STEP assignments, including their source delimiter.

    Scan the read-only file mapping once, respecting quoted strings, doubled
    apostrophes, binary literals and comments. The original archive remains
    the authority; no numeric formatting or reconstruction is performed.
    """
    import mmap
    if not wanted:
        return {}
    found = {}
    active = None
    point = None
    quoted = binary = comment = False
    with open(file_path, "rb") as stream:
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as source:
            for token in _STEP_TOKEN.finditer(source):
                spelling = token.group(0)
                if comment:
                    if spelling == b"*/":
                        comment = False
                    continue
                if quoted:
                    if spelling == b"'":
                        quoted = False
                    continue
                if binary:
                    if spelling == b'"':
                        binary = False
                    continue
                if spelling == b"/*":
                    comment = True
                elif spelling == b"'":
                    quoted = True
                elif spelling == b'"':
                    binary = True
                elif token.group(1) is not None:
                    if active is not None:
                        raise ValueError("Unterminated STEP source assignment")
                    candidate = int(token.group(1))
                    if candidate in wanted:
                        active, point = candidate, token.start()
                elif spelling == b";" and active is not None:
                    if active in found or token.end() - point > 1024 * 1024:
                        raise ValueError("Duplicate or oversized STEP source assignment")
                    raw = source[point:token.end()]
                    try:
                        found[active] = raw.decode("utf-8")
                    except UnicodeDecodeError:
                        # Reversible representation for legacy source bytes.
                        found[active] = raw.decode("latin-1")
                    active, point = None, None
    if active is not None or wanted != found.keys():
        raise ValueError("Required exact STEP source assignment missing")
    return found


def _native_space_identity(product):
    """Authored IFC space identity, literal long name and direct aggregate parents.
    This compact source lane stays independent of the whole authored graph budget.
    """
    parents=[]
    for rel in getattr(product,"Decomposes",[]) or []:
        if not rel.is_a("IfcRelAggregates") or product not in rel.RelatedObjects:
            continue
        parent=rel.RelatingObject
        parents.append({"relationship_step":rel.id(),"relationship_raw":str(rel),"parent_step":parent.id(),
                        "parent_class":parent.is_a(),"parent_guid":getattr(parent,"GlobalId",None),
                        "parent_name":getattr(parent,"Name",None),"parent_raw":str(parent)})
    return {"step_id":product.id(),"raw_space":str(product),"guid":product.GlobalId,
            "class":product.is_a(),"name":product.Name,"long_name":getattr(product,"LongName",None),
            "parents":sorted(parents,key=lambda x:x["relationship_step"])}


def _native_door_identity(product):
    """Literal occurrence and direct authored type, containment and boundary relations.
    Storey containment is not a room assignment; no geometry or name inference.
    """
    links={"type":[],"container":[],"boundary":[]}
    def append(kind,rel,target):
        if target is None:return
        links[kind].append({"relationship_step":rel.id(),"relationship_raw":str(rel),
            "target_step":target.id(),"target_class":target.is_a(),"target_guid":getattr(target,"GlobalId",None),
            "target_name":getattr(target,"Name",None),"target_raw":str(target)})
    type_rels=list(getattr(product,"IsTypedBy",[]) or [])+list(getattr(product,"IsDefinedBy",[]) or [])
    for rel in {r.id():r for r in type_rels}.values():
        if rel.is_a("IfcRelDefinesByType") and product in rel.RelatedObjects:append("type",rel,rel.RelatingType)
    for rel in getattr(product,"ContainedInStructure",[]) or []:
        if rel.is_a("IfcRelContainedInSpatialStructure") and product in rel.RelatedElements:append("container",rel,rel.RelatingStructure)
    for rel in getattr(product,"ProvidesBoundaries",[]) or []:
        if rel.is_a("IfcRelSpaceBoundary") and rel.RelatedBuildingElement==product:append("boundary",rel,rel.RelatingSpace)
    return {"step_id":product.id(),"raw_door":str(product),"guid":product.GlobalId,"class":product.is_a(),
        "name":product.Name,"description":product.Description,
        **{k:sorted(v,key=lambda x:x["relationship_step"]) for k,v in links.items()}}


# Compact direct type association for any exact native element class. No
# geometry, inferred relation, or type-property semantics. Bound the whole
# indexed source independent of the general STEP graph budget; if held,
# preserve all existing source lanes and explicit diagnostics.
MAX_COMPONENT_TYPE_ROWS=5000

def capture_component_types(file_path,model,entity_class=None):
    import hashlib
    products=[p for p in model.by_type("IfcElement") if entity_class is None or p.is_a()==entity_class]
    if len(products)>MAX_COMPONENT_TYPE_ROWS:raise ValueError("Complete element type identity inventory exceeds bounded source review.")
    rows={};wanted=set()
    for p in products:
        guid=p.GlobalId;step=p.id()
        if not isinstance(guid,str) or not re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}",guid) or guid in rows:raise ValueError("Invalid or duplicate native element GUID.")
        rels=list(getattr(p,"IsTypedBy",[]) or [])+list(getattr(p,"IsDefinedBy",[]) or [])
        links=[]
        for r in {x.id():x for x in rels}.values():
            if r.is_a("IfcRelDefinesByType") and p in r.RelatedObjects:
                target=r.RelatingType
                if target is None or len(links)>=64:raise ValueError("Invalid or excessive native type relations.")
                links.append({"relationship_step":r.id(),"target_step":target.id(),"target_class":target.is_a(),"target_guid":target.GlobalId})
                wanted.update((r.id(),target.id()))
        wanted.add(step)
        rows[guid]={"guid":guid,"class":p.is_a(),"name":p.Name,"step_id":step,"type":sorted(links,key=lambda x:x["relationship_step"])}
    authored=_exact_step_statements(file_path,wanted)
    # Hash exact decoded original statement text (including STEP delimiter).
    # Full original archive and exact STEP identities remain authority.
    hs=lambda n:hashlib.sha256(authored[n].encode("utf-8")).hexdigest()
    for r in rows.values():
        r["component_statement_text_sha256"]=hs(r["step_id"])
        for t in r["type"]:
            t["relationship_statement_text_sha256"]=hs(t["relationship_step"])
            t["target_statement_text_sha256"]=hs(t["target_step"])
    if len(json.dumps(rows,ensure_ascii=False).encode())>8*1024*1024:raise ValueError("Component type source evidence exceeds bounded text inventory.")
    return rows

def _bind_exact_step_evidence(file_path, records):
    bindings = []
    def bind(obj, field, id_field):
        if field in obj and obj[field] is not None:
            step = obj.get(id_field)
            if type(step) is not int or step <= 0:
                raise ValueError("Invalid STEP source identity")
            bindings.append((obj, field, step))
    for record in records:
        data = record["data"]
        for quantity in data.get("NativeQuantityEvidence", {}).get("occurrence_quantities", []):
            bind(quantity, "raw_quantity", "quantity_step")
            bind(quantity, "unit_raw", "unit_step")
        space=data.get("NativeSpaceEvidence")
        if space:
            bind(space,"raw_space","step_id")
            for parent in space["parents"]:
                bind(parent,"relationship_raw","relationship_step")
                bind(parent,"parent_raw","parent_step")
        door=data.get("NativeDoorEvidence")
        if door:
            bind(door,"raw_door","step_id")
            for kind in ("type","container","boundary"):
                for link in door[kind]:
                    bind(link,"relationship_raw","relationship_step")
                    bind(link,"target_raw","target_step")
        geometry = data.get("NativeGeometryEvidence", {})
        bind(geometry, "profile_raw", "profile_step")
        bind(geometry, "solid_raw", "solid_step")
        bind(geometry, "unit_raw", "unit_step")
    authored = _exact_step_statements(file_path, {step for _, _, step in bindings})
    for obj, field, step in bindings:
        obj[field] = authored[step]


_GRAPH_TOKEN = re.compile(rb"''|'|\"|/\*|\*/|;|#([0-9]+)([ \t\r\n\f]*=)?")
_GRAPH_CLASS = re.compile(rb"#[0-9]+\s*=\s*(IFC[A-Z0-9_]+)\s*\(", re.I)
_IFC_GRAPH_SCHEMA = "ifc-authored-step-graph/v1"
_IFC_GRAPH_BYTES = 48 * 1024 * 1024
_IFC_GRAPH_CHUNK_BYTES = 1024 * 1024
_IFC_GRAPH_MAX_ENTITIES = 250_000


def _ifc_graph_canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",",":"), allow_nan=False)


def _authored_step_graph(file_path, model):
    """Retain explicit source statements plus typed forward attributes.

    No inverse or synthetic edges, bounding boxes, or quantities are computed.
    STEP IDs resolve only within the exact original SHA-256. All original
    literal spelling, byte locations, and repeated reference occurrences remain.
    Fail closed on malformed/unsupported/budget-exceeded source graph; existing
    bounded engineering projections remain distinct from this evidence.
    """
    import hashlib
    import mmap
    import math
    import ifcopenshell

    def encode(v,depth=0):
        if depth>32:
            raise ValueError("IFC attribute nesting exceeds limit")
        if v is None or type(v) in (bool,int,str):
            return v
        if type(v) is float:
            if not math.isfinite(v):raise ValueError("Nonfinite source IFC attribute")
            return v
        if isinstance(v,(tuple,list)):
            if len(v)>100_000:raise ValueError("IFC aggregate exceeds limit")
            return [encode(x,depth+1) for x in v]
        if isinstance(v,ifcopenshell.entity_instance):
            if v.id()>0:return {"step_ref":v.id()}
            return {"ifc_value_type":v.is_a(),"value":encode(v.wrappedValue,depth+1)}
        raise ValueError("Unsupported source IFC attribute type")

    entities={}
    for x in model:
        if len(entities)>=_IFC_GRAPH_MAX_ENTITIES or x.id()<=0 or x.id() in entities:
            raise ValueError("IFC entity budget or duplicate identity")
        entities[x.id()]=x
    found=set()
    records=[];packet=[];packet_size=0;total=0;refs_count=0
    with open(file_path,"rb") as stream:
        source_sha=hashlib.file_digest(stream,"sha256").hexdigest()
        with mmap.mmap(stream.fileno(),0,access=mmap.ACCESS_READ) as source:
            if len(source)>256*1024*1024:raise ValueError("IFC source size exceeds limit")
            def flush():
                nonlocal packet,packet_size,total
                if not packet:return
                raw={"schema":_IFC_GRAPH_SCHEMA,"source_sha256":source_sha,
                     "chunk":len(records),"use":"LITERAL_SOURCE_REVIEW_ONLY","records":packet}
                encoded=_ifc_graph_canonical(raw).encode("utf-8")
                if len(encoded)>_IFC_GRAPH_CHUNK_BYTES or total+len(encoded)>_IFC_GRAPH_BYTES:
                    raise ValueError("IFC source graph storage budget exceeded")
                total+=len(encoded)
                records.append({"type":"ifc_source_graph_chunk","data":{"raw":raw,"chunk_sha256":hashlib.sha256(encoded).hexdigest()},
                                "provenance":{"entity":"IFC_STEP_SOURCE_GRAPH"}})
                packet=[];packet_size=0
            quoted=binary=comment=False
            active=None;start=None;refs=[];header_end=None
            for token in _GRAPH_TOKEN.finditer(source):
                spelling=token.group(0)
                if comment:
                    if spelling==b"*/":comment=False
                    continue
                if quoted:
                    if spelling==b"'":quoted=False
                    continue
                if binary:
                    if spelling==b'"':binary=False
                    continue
                if spelling==b"/*":comment=True
                elif spelling==b"'":quoted=True
                elif spelling==b'"':binary=True
                elif token.group(1) is not None:
                    n=int(token.group(1))
                    if token.group(2):
                        if active is not None or n in found or n not in entities:
                            raise ValueError("STEP source/reader entity identity differs")
                        active=n;start=token.start();refs=[]
                        if header_end is None:header_end=start
                    elif active is not None:
                        refs.append(n)
                elif spelling==b";" and active is not None:
                    end=token.end()
                    if end-start>_IFC_GRAPH_CHUNK_BYTES:raise ValueError("STEP source statement exceeds graph limit")
                    native=source[start:end]
                    match=_GRAPH_CLASS.match(native)
                    entity=entities[active]
                    if not match or match.group(1).decode("ascii").upper()!=entity.is_a().upper():
                        raise ValueError("STEP source/reader entity class differs")
                    if any(n not in entities for n in refs):
                        raise ValueError("Unresolved authored STEP reference")
                    encoding="utf-8"
                    try:text=native.decode(encoding)
                    except UnicodeDecodeError:encoding="latin-1";text=native.decode(encoding)
                    attributes=[{"name":entity.attribute_name(i),"value":encode(v)} for i,v in enumerate(entity)]
                    def typed_refs(v):
                        if isinstance(v,list):
                            for item in v:yield from typed_refs(item)
                        elif isinstance(v,dict):
                            if "step_ref" in v:yield v["step_ref"]
                            else:
                                for item in v.values():yield from typed_refs(item)
                    if list(typed_refs(attributes))!=refs:
                        raise ValueError("Typed forward reference sequence differs from authored source")
                    row={"step_id":active,"entity_type":entity.is_a(),"byte_start":start,"byte_end":end,
                         "statement":text,"encoding":encoding,"references":refs,"attributes":attributes}
                    size=len(_ifc_graph_canonical(row).encode("utf-8"))+1
                    if len(packet)>=256 or packet_size+size>_IFC_GRAPH_CHUNK_BYTES-1024:flush()
                    if size>_IFC_GRAPH_CHUNK_BYTES-1024:raise ValueError("IFC source entry exceeds chunk limit")
                    packet.append(row);packet_size+=size;refs_count+=len(refs);found.add(active);active=None
            if active is not None or quoted or binary or comment or found!=entities.keys():
                raise ValueError("Incomplete IFC source graph; reader/source identities differ")
            flush()
            if header_end is None or header_end>64*1024:raise ValueError("IFC header extent unavailable or exceeds limit")
            header_bytes=source[:header_end]
            header_encoding="utf-8"
            try:header_text=header_bytes.decode(header_encoding)
            except UnicodeDecodeError:header_encoding="latin-1";header_text=header_bytes.decode(header_encoding)
            header={"byte_start":0,"byte_end":header_end,"encoding":header_encoding,"raw_prefix":header_text,
                    "sha256":hashlib.sha256(header_bytes).hexdigest(),
                    "authored_fields":{kind:getattr(model.header,kind).get_info() for kind in ("file_description","file_name","file_schema")}}
    return records,{"schema":_IFC_GRAPH_SCHEMA,"status":"LITERAL_SOURCE_GRAPH_RETAINED",
                    "source_sha256":source_sha,"entities":len(found),"references":refs_count,
                    "chunks":len(records),"encoded_bytes":total,"use":"SOURCE_REVIEW_ONLY","header":header}


def _ifc_os_isolation_required():
    return os.name=="nt"


class IFCExtractor(BaseExtractor):
    """
    Extracts deterministic engineering evidence from IFC files using the optional
    `ifcopenshell` package.

    There is no text/regex fallback in the current extractor. If `ifcopenshell`
    is unavailable, extraction fails honestly with diagnostics and emits no
    records.
    """
    maturity = "VERIFIED"

    @property
    def id(self) -> str:
        return "ifc-extractor-v1"
        
    @property
    def version(self) -> str:
        return "1.0.0"
        
    @property
    def supported_extensions(self) -> List[str]:
        return [".ifc"]

    def extract(self, file_path: str, context: Dict[str, Any] = None) -> ExtractionResult:
        # Native IFC calls have terminated the frozen GUI worker after open().
        # The portable app uses an independent, app-owned CPython reader. Source
        # executions retain the exact same parser, without a second implementation.
        if getattr(sys, "frozen", False):
            return self._extract_isolated(file_path, Path(sys.executable).resolve().parent)
        return self._extract_in_process(file_path, context)

    @staticmethod
    def _hold(reason):
        return ExtractionResult(success=False, diagnostics=[reason],
            metadata={"quantity_status":"RAW_SOURCE_NOT_VALIDATED","coverage_holds":[reason]})

    def _extract_isolated(self, file_path, app_root):
        base = (app_root / "native_readers" / "ifc").resolve()
        python = base / "python.exe"
        runner = base / "read_ifc.py"
        if not base.is_relative_to(app_root.resolve()) or not all(
            p.is_file() and p.resolve().is_relative_to(base) for p in (python,runner)
        ):
            return self._hold("App-local IFC reader missing; original retained for retry")
        source = Path(file_path).resolve()
        from src.infra.persistence.original_archive import sha256_file
        try:
            if source.stat().st_size > 256 * 1024 * 1024:
                return self._hold("IFC exceeds 256 MiB reader budget; original retained")
            digest = sha256_file(source)
            with tempfile.TemporaryDirectory(prefix="ifc-read-") as temp:
                isolated=_ifc_os_isolation_required()
                base_work=Path(temp)
                if isolated:
                    base_work=base_work/"work"
                    base_work.mkdir()
                output=base_work/"records.json"
                if isolated:
                    import shutil
                    from src.infra.services.windows_dwg_isolation import run_ifc
                    local_input=base_work/"source.ifc"
                    shutil.copyfile(source,local_input)
                    if sha256_file(local_input)!=digest:
                        return self._hold("IFC disposable source changed during staging")
                    try:
                        run_ifc(python,runner,local_input,output,sha256_file(python))
                    except Exception as exc:
                        return self._hold("Windows isolated IFC reader failed; no unrestricted fallback: "+type(exc).__name__+" "+str(exc)[:140])
                    if not local_input.is_file() or local_input.is_symlink() or (getattr(local_input.lstat(),"st_file_attributes",0)&0x400) or sha256_file(local_input)!=digest:
                        return self._hold("IFC disposable source changed during isolated read")
                else:
                    # Source test compatibility path only; this is not Windows OS isolation.
                    from src.infra.services.reader_process_environment import reader_environment
                    env=reader_environment(python,temp)
                    args = [str(python), "-I", str(runner), str(source), str(output)]
                    logger.info("IFC isolated reader starting (original SHA %s)", digest[:12])
                    # PyInstaller alters DLL lookup on Windows. The independent
                    # interpreter must not inherit the frozen app's native libraries.
                    if os.name == "nt" and getattr(sys,"frozen",False):
                        import ctypes
                        kernel = ctypes.windll.kernel32
                        kernel.SetDllDirectoryW(None)
                    try:
                        proc = subprocess.Popen(args, cwd=temp, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                    finally:
                        if os.name == "nt" and getattr(sys,"frozen",False) and getattr(sys,"_MEIPASS",None):
                            kernel.SetDllDirectoryW(sys._MEIPASS)
                    try:
                        proc.wait(timeout=120)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                        return self._hold("IFC isolated reader timed out; original retained")
                    if proc.returncode != 0:
                        return self._hold(f"IFC isolated reader exited {proc.returncode}; original retained")
                if not output.is_file() or output.is_symlink() or output.lstat().st_nlink!=1 or (getattr(output.lstat(),'st_file_attributes',0)&0x400) or output.stat().st_size > 128 * 1024 * 1024:
                    return self._hold("IFC reader returned no bounded evidence")
                if sha256_file(source) != digest:
                    return self._hold("IFC source changed during extraction")
                from src.workers.document_reader_worker import strict_json
                payload = strict_json(output.read_bytes())
                records = payload.get("records")
                meta = payload.get("metadata")
                if (not isinstance(records,list) or len(records)>100_000 or not isinstance(meta,dict)
                    or any(not isinstance(r,dict) or not isinstance(r.get("data"),dict)
                           or not str(r.get("type","")).startswith("ifc_") for r in records)):
                    return self._hold("IFC reader returned invalid evidence envelope")
                if not payload.get("success"):
                    return self._hold("IFC parser hold: "+str(payload.get("diagnostics",[]))[:240])
                if meta.get("ifc_reader_version") != "0.8.5" or not meta.get("ifc_schema"):
                    return self._hold("IFC reader version or schema not verified")
                meta.update({"ifc_execution":"ISOLATED_CPYTHON","original_sha256":digest,
                             "ifc_process_isolation":"WINDOWS_APPCONTAINER" if isolated else "MINIMAL_ENVIRONMENT_ONLY",
                             "quantity_status":"RAW_SOURCE_NOT_VALIDATED"})
                logger.info("IFC isolated reader %s schema %s returned %d records",
                    meta["ifc_reader_version"],meta["ifc_schema"],len(records))
                return ExtractionResult(records=records, diagnostics=payload.get("diagnostics",[]),
                                        metadata=meta,success=True)
        except Exception as exc:
            return self._hold("IFC isolated reader failed: "+type(exc).__name__+" "+str(exc)[:160])

    def _extract_in_process(self, file_path: str, context: Dict[str, Any] = None) -> ExtractionResult:
        records = []
        diagnostics = []
        
        try:
            import ifcopenshell
            import ifcopenshell.util.element
            
            logger.info("IFC reader %s opening archived extraction copy",getattr(ifcopenshell,"version","unknown"))
            f = ifcopenshell.open(file_path)
            logger.info("IFC reader opened source with schema %s",f.schema)
            
            # 1. Project-wide Metadata
            projects=f.by_type("IfcProject")
            for proj in projects:
                records.append({
                    "type": "ifc_project",
                    "data": {
                        "GlobalId": proj.GlobalId,
                        "Name": proj.Name or "Unnamed Project",
                        "Schema": f.schema,
                        "Units": [str(unit) for unit in getattr(getattr(proj,"UnitsInContext",None),"Units",[])],
                        "Phase": getattr(proj,"Phase",None)
                    },
                    "provenance": {"entity": "IfcProject"}
                })
            
            # 2. Spatial Structure (Hierarchical Mapping)
            # site -> building -> storey
            for site in f.by_type("IfcSite"):
                records.append({
                    "type": "ifc_spatial",
                    "data": {"EntityType": "IfcSite", "GlobalId": site.GlobalId, "Name": site.Name or "Unnamed Site"},
                    "provenance": {"entity": site.is_a()}
                })
                
                # Check Site -> Building (IsDecomposedBy)
                for rel_agg in getattr(site, "IsDecomposedBy", []):
                    if rel_agg.is_a("IfcRelAggregates"):
                        for building in rel_agg.RelatedObjects:
                            if building.is_a("IfcBuilding"):
                                records.append({
                                    "type": "ifc_spatial",
                                    "data": {"EntityType": "IfcBuilding", "GlobalId": building.GlobalId, "ParentId": site.GlobalId, "Name": building.Name or "Unnamed Building"},
                                    "provenance": {"entity": building.is_a()}
                                })
                                # Building -> Storey
                                for rel_agg_b in getattr(building, "IsDecomposedBy", []):
                                    if rel_agg_b.is_a("IfcRelAggregates"):
                                        for storey in rel_agg_b.RelatedObjects:
                                            if storey.is_a("IfcBuildingStorey"):
                                                records.append({
                                                    "type": "ifc_spatial",
                                                    "data": {"EntityType": "IfcBuildingStorey", "GlobalId": storey.GlobalId, "ParentId": building.GlobalId, "Name": storey.Name or "Unnamed Storey"},
                                                    "provenance": {"entity": storey.is_a()}
                                                })

            # Optional compact literal direct type association lane, separate
            # from the general STEP graph and all existing projections.
            component_type_index={};component_type_hold=None
            try:component_type_index=capture_component_types(file_path,f)
            except (ValueError,TypeError,AttributeError,RuntimeError,OSError,OverflowError) as exc:component_type_hold=str(exc)[:220]
            # 3. Product Extraction with PSet & QSet Resolution
            for product in f.by_type("IfcProduct"):
                psets = ifcopenshell.util.element.get_psets(product)
                # Every product is retained, including those without property sets.
                container = next((rel.RelatingStructure.GlobalId for rel in getattr(product,"ContainedInStructure",[])
                                  if getattr(rel,"RelatingStructure",None)),None)
                # Native IFC instance dimensions are not interchangeable with
                # authoring-software type properties (e.g. Revit Height/Width).
                # Preserve them as raw source attributes, in project length
                # units; do not infer or approve a quantity from them.
                native_attributes = {
                    name: getattr(product, name)
                    for name in ("OverallHeight", "OverallWidth")
                    if hasattr(product, name)
                }
                native_evidence = (
                    {"NativeAttributes": native_attributes,
                     "NativeAttributeSource": {
                         "step_id": product.id(),
                         "unit_basis": "IFC_PROJECT_LENGTH_UNIT",
                         "quantity_status": "RAW_SOURCE_NOT_VALIDATED"}}
                    if native_attributes else {}
                )
                native_quantities = _native_occurrence_quantities(product,projects)
                try:
                    native_geometry = _native_rectangular_solid(product,projects)
                except (AttributeError,TypeError,ValueError,ArithmeticError,RuntimeError):
                    native_geometry={"status":"GEOMETRY_HOLD","reason":"MALFORMED_NATIVE_GEOMETRY",
                                     "product_step":product.id() if hasattr(product,"id") else None}
                for pset_index,(pset_name, props) in enumerate((psets or {"_no_property_sets":{}}).items()):
                        records.append({
                            "type": "ifc_element_metadata",
                            "data": {
                                "EntityType": product.is_a(),
                                "ElementId": product.GlobalId,
                                "Name": getattr(product,"Name",None),
                                "Tag": getattr(product,"Tag",None),
                                "SpatialContainerId": container,
                                "PSetName": pset_name,
                                "Properties": props,
                                "IsQuantity": "Quantity" in pset_name or pset_name.startswith("Qto_"),
                                **native_evidence,
                                **({"NativeSpaceEvidence":_native_space_identity(product)} if pset_index==0 and product.is_a("IfcSpace") else {}),
                                **({"NativeDoorEvidence":_native_door_identity(product)} if pset_index==0 and product.is_a("IfcDoor") else {}),
                                **({"NativeComponentTypeEvidence":component_type_index[product.GlobalId]} if pset_index==0 and product.GlobalId in component_type_index else {}),
                                **({"NativeQuantityEvidence":{"product_step":product.id() if hasattr(product,"id") else None,
                                     "occurrence_quantities":native_quantities}, "NativeGeometryEvidence":native_geometry} if pset_index==0 else {})
                            },
                            "provenance": {"entity": product.is_a(), "pset": pset_name}
                        })
            
            # 4. Structural Connections
            for connect in f.by_type("IfcRelConnectsElements"):
                records.append({
                    "type": "ifc_connection",
                    "data": {
                        "RelType": "Connectivity",
                        "Element1Id": connect.RelatingElement.GlobalId,
                        "Element2Id": connect.RelatedElement.GlobalId,
                    },
                    "provenance": {"entity": connect.is_a()}
                })

            # 5. Entity Type Counts (for benchmark completeness comparison)
            entity_types = [
                "IfcSite", "IfcBuilding", "IfcBuildingStorey",
                "IfcWall", "IfcSlab", "IfcSpace", "IfcDoor", "IfcWindow",
                "IfcColumn", "IfcBeam", "IfcCovering", "IfcFurnishingElement",
                "IfcOpeningElement", "IfcStair", "IfcRamp",
                "IfcProject", "IfcElement", "IfcProduct",
                "IfcRelConnectsElements", "IfcRelFillsElement", "IfcRelVoidsElement",
            ]
            for entity_type in entity_types:
                count = len(f.by_type(entity_type))
                # Strip Ifc prefix for field name: "IfcBuilding" -> "building"
                short_name = entity_type[3:] if entity_type.startswith("Ifc") else entity_type
                records.append({
                    "type": "ifc_entity_count",
                    "data": {
                        "EntityType": entity_type,
                        "Count": count,
                        "FieldName": f"ifc_{short_name.lower()}__count"
                    },
                    "provenance": {"entity": entity_type}
                })

            _bind_exact_step_evidence(file_path, records)
            metadata={"ifc_reader_version":str(getattr(ifcopenshell,"version","unknown")),"ifc_schema":f.schema,"quantity_status":"RAW_SOURCE_NOT_VALIDATED","ifc_space_identity_evidence":{"status":"LITERAL_SPACE_IDENTITY_RETAINED","count":len(f.by_type("IfcSpace"))},"ifc_door_identity_evidence":{"status":"LITERAL_DOOR_RELATIONS_RETAINED","count":len(f.by_type("IfcDoor"))}}
            metadata["ifc_component_type_identity_evidence"]={"status":"HOLD" if component_type_hold else "LITERAL_DIRECT_TYPE_IDENTITIES_RETAINED","count":len(component_type_index),"reason":component_type_hold}
            if component_type_hold:metadata.update(partial=True,coverage_holds=[component_type_hold])
            try:
                graph,manifest=_authored_step_graph(file_path,f)
                if len(records)+len(graph)>100_000:raise ValueError("IFC total record budget")
                records.extend(graph)
                metadata["ifc_authored_source_graph"]=manifest
            except (ValueError,TypeError,AttributeError,RuntimeError,OSError,OverflowError) as exc:
                reason="IFC authored source graph held: "+str(exc)[:220]
                metadata.update(partial=True,ifc_authored_source_graph={"status":"HOLD","reason":reason},coverage_holds=[*metadata.get("coverage_holds",[]),reason])
            diagnostics.append(f"Successfully parsed {len(records)} Engineering-Scale IFC entities.")
            return ExtractionResult(records=records, diagnostics=diagnostics, metadata=metadata,success=True)
            
        except ImportError as e:
            diagnostic = (
                "IFC extraction unavailable: optional dependency ifcopenshell is missing. "
                "No fallback IFC parser is enabled in this build."
            )
            logger.error("%s Original import error: %s", diagnostic, e)
            return ExtractionResult(records=[], success=False, diagnostics=[diagnostic])
        except Exception as e:
            logger.error(f"IFC Extraction failed: {e}")
            return ExtractionResult(success=False, diagnostics=[str(e)])
