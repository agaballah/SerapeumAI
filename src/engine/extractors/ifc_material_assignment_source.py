"""Bounded literal native IFC material-assignment family, no effective-material inference."""
import hashlib,re,math
from src.engine.extractors.ifc_extractor import _exact_step_statements
from src.engine.extractors.ifc_distribution_source import _val
from src.engine.extractors.pdfium_vector_evidence import canonical
SCHEMA='ifc-authored-material-assignment/v1'
CATEGORIES=('occurrences','types','other_targets','material_associations','type_relations','material_nodes','material_reference_targets','unit_nodes')
MAX_ROWS=15000;MAX_PACKET_BYTES=3*1024*1024;MAX_TOTAL_BYTES=24*1024*1024
SUPPORTED_SCHEMAS={'IFC2X3','IFC4'}
QUALIFIED_MATERIAL_CLASSES={'IFCMATERIAL','IFCMATERIALLAYER','IFCMATERIALLAYERSET','IFCMATERIALLAYERSETUSAGE','IFCMATERIALDEFINITIONREPRESENTATION','IFCMATERIALCONSTITUENT','IFCMATERIALCONSTITUENTSET'}

def capture(path,model):
    if model.schema not in SUPPORTED_SCHEMAS:raise ValueError('Exact IFC2X3 or IFC4 source required; unsupported schema held.')
    nodes={k:{} for k in CATEGORIES};seen={}
    def add(k,e):
        if e is None or not e.id() or e.id()<=0:raise ValueError('Missing exact IFC source node.')
        n=e.id()
        if n in seen:
            if seen[n]!=k:raise ValueError('Ambiguous source node category.')
            return
        if len(seen)>=MAX_ROWS:raise ValueError('Material assignment source row budget exceeded.')
        seen[n]=k;nodes[k][n]=e
    def entity_refs(v):
        if hasattr(v,'id') and hasattr(v,'is_a'):
            if v.id():yield v
            else:yield from entity_refs(v.wrappedValue)
        elif isinstance(v,(list,tuple)):
            for x in v:yield from entity_refs(x)
    for e in model.by_type('IfcElement'):add('occurrences',e)
    for e in model.by_type('IfcTypeObject'):add('types',e)
    def endpoint(e):
        if e is None or not e.id():raise ValueError('Missing material or type relation endpoint.')
        if e.id() not in seen:add('other_targets',e)
    for e in model.by_type('IfcRelAssociatesMaterial',include_subtypes=False):
        add('material_associations',e)
        for p in e.RelatedObjects:endpoint(p)
    for e in model.by_type('IfcRelDefinesByType',include_subtypes=False):
        add('type_relations',e)
        for p in e.RelatedObjects:endpoint(p)
        endpoint(e.RelatingType)
    # All authored material definition/usage/representation/property records,
    # including those not referenced by a physical occurrence. Never traverse
    # the unrelated full model geometry/owner history.
    for e in model:
        if e.is_a().startswith('IfcMaterial'):add('material_nodes',e)
    projects=model.by_type('IfcProject',include_subtypes=False)
    if len(projects)!=1 or projects[0].UnitsInContext is None:raise ValueError('Unique explicit IFC project unit source required.')
    project=projects[0];unit=project.UnitsInContext;add('unit_nodes',project)
    for e in model.traverse(unit):
        # Inline typed measures have no STEP identity; their exact authored
        # values remain inside the parent attribute, never a fabricated node.
        if e.id():add('unit_nodes',e)
    for e in nodes['material_nodes'].values():
        for v in e:
            for r in entity_refs(v):
                if r.id() not in seen:add('material_reference_targets',r)
    raw=_exact_step_statements(path,set(seen))
    packets={k:[[n,e.is_a().upper(),hashlib.sha256(raw[n].encode('utf-8')).hexdigest(),raw[n],[[e.attribute_name(i),_val(e[i])] for i in range(len(e))]] for n,e in sorted(v.items())] for k,v in nodes.items()}
    payload={'schema':SCHEMA,'ifc_schema':model.schema,'reader_version':'0.8.5','categories':packets,'counts':{k:len(v) for k,v in packets.items()},'project_step':project.id(),'unit_step':unit.id(),'can_govern_truth':False}
    validate(payload);return payload

def fields(row):return dict(row[4])
def validate(p):
    if not isinstance(p,dict) or p.get('schema')!=SCHEMA or p.get('ifc_schema') not in SUPPORTED_SCHEMAS or p.get('reader_version')!='0.8.5' or p.get('can_govern_truth') is not False:raise ValueError('Invalid exact IFC material envelope.')
    cats=p.get('categories');counts=p.get('counts')
    if not isinstance(cats,dict) or set(cats)!=set(CATEGORIES) or not all(isinstance(v,list) for v in cats.values()) or counts!={k:len(v) for k,v in cats.items()}:raise ValueError('Invalid complete material source packet set.')
    ids={}
    for k,v in cats.items():
        if len(canonical(v).encode())>MAX_PACKET_BYTES:raise ValueError('Material source packet budget exceeded.')
        sequence=[]
        for r in v:
            if not isinstance(r,list) or len(r)!=5 or type(r[0]) is not int or r[0]<=0 or r[0] in ids or not isinstance(r[1],str) or not re.fullmatch(r'IFC[A-Z0-9_]+',r[1]) or not isinstance(r[2],str) or not re.fullmatch(r'[0-9a-f]{64}',r[2]) or not isinstance(r[3],str) or len(r[3].encode())>65536 or hashlib.sha256(r[3].encode()).hexdigest()!=r[2] or not re.match(r'#'+str(r[0])+r'\s*=\s*'+r[1]+r'\s*\(',r[3],re.I) or not r[3].endswith(';'):raise ValueError('Invalid original material source row identity.')
            f=r[4]
            if not isinstance(f,list) or len(f)>256 or any(not isinstance(a,list) or len(a)!=2 or not isinstance(a[0],str) or not a[0] for a in f) or len(dict(f))!=len(f):raise ValueError('Invalid original material attribute list.')
            ids[r[0]]=r;sequence.append(r[0])
        if sequence!=sorted(sequence):raise ValueError('Material source packet order changed.')
    if len(ids)>MAX_ROWS or len(canonical(p).encode())>MAX_TOTAL_BYTES:raise ValueError('Material source total receipt budget exceeded.')
    group=lambda k:{x[0] for x in cats[k]}
    endpoint=group('occurrences')|group('types')|group('other_targets');mat=group('material_nodes');types=group('types')
    if not endpoint or any(not r[1].startswith('IFCMATERIAL') for r in cats['material_nodes']):raise ValueError('Invalid material source population.')
    guids=[]
    for k in ('occurrences','types'):
        for r in cats[k]:
            g=fields(r).get('GlobalId')
            if not isinstance(g,str) or not re.fullmatch(r'[0-3][0-9A-Za-z_$]{21}',g):raise ValueError('Invalid authored occurrence/type GUID.')
            guids.append(g)
    if len(guids)!=len(set(guids)):raise ValueError('Duplicate original IFC occurrence/type GUID; review held.')
    for k,klass,key,targets in (('material_associations','IFCRELASSOCIATESMATERIAL','RelatingMaterial',mat),('type_relations','IFCRELDEFINESBYTYPE','RelatingType',types)):
        for r in cats[k]:
            d=fields(r);members=d.get('RelatedObjects');target=d.get(key)
            if r[1]!=klass or not isinstance(members,list) or not members or any(type(x) is not int or x not in endpoint for x in members) or type(target) is not int or target not in targets:raise ValueError('Exact material/type association endpoint missing or invalid.')
    project=ids.get(p.get('project_step'));unit=ids.get(p.get('unit_step'))
    if not project or project[1]!='IFCPROJECT' or not unit or unit[1]!='IFCUNITASSIGNMENT' or fields(project).get('UnitsInContext')!=unit[0] or project[0] not in group('unit_nodes') or unit[0] not in group('unit_nodes'):raise ValueError('Exact IFC project/unit record missing.')
    return True
