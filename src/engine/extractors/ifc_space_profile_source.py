"""Bounded exact native IFC space profile evidence, no computed measurement."""
import hashlib,json,re,math
from src.engine.extractors.ifc_extractor import _exact_step_statements
from src.engine.extractors.ifc_distribution_source import _val
SCHEMA='ifc-space-profile-source/v1'
MAX_ROWS=12000
MAX_PACKET_BYTES=3*1024*1024

def capture(path,model):
    if model.schema!='IFC2X3':raise ValueError('Only qualified IFC2X3 space profile source scope.')
    projects=model.by_type('IfcProject')
    spaces=model.by_type('IfcSpace',include_subtypes=False)
    if len(projects)!=1 or not 1<=len(spaces)<=1500:raise ValueError('Exact bounded project/space population required.')
    project=projects[0];units=project.UnitsInContext
    nodes={};rows=[]
    def add(e):
        if e is not None and e.id():nodes[e.id()]=e
    def follow(e):
        if e is not None:
            for x in model.traverse(e):
                add(x)
        if len(nodes)>MAX_ROWS:raise ValueError('Space profile source graph exceeds bounded row scope.')
    follow(units);add(project)
    for s in spaces:
        add(s);follow(s.ObjectPlacement);follow(s.Representation)
        quantities=[]
        for rel in s.IsDefinedBy:
            if rel.is_a('IfcRelDefinesByProperties') and rel.RelatingPropertyDefinition.is_a('IfcElementQuantity'):
                q=rel.RelatingPropertyDefinition
                add(rel);follow(q);quantities.append([rel.id(),q.id()])
        rows.append({'step':s.id(),'guid':s.GlobalId,'name':s.Name,'long_name':s.LongName,
                     'placement_step':s.ObjectPlacement.id() if s.ObjectPlacement else None,
                     'representation_step':s.Representation.id() if s.Representation else None,
                     'quantity_links':quantities})
    exact=_exact_step_statements(path,set(nodes))
    graph=[]
    for n,e in sorted(nodes.items()):
        graph.append([n,e.is_a().upper(),hashlib.sha256(exact[n].encode('utf-8')).hexdigest(),{e.attribute_name(i):_val(e[i]) for i in range(len(e))}])
    payload={'schema':SCHEMA,'ifc_schema':model.schema,'reader_version':'0.8.5','spaces':sorted(rows,key=lambda r:r['step']),
             'nodes':graph,'project_step':project.id(),'unit_step':units.id(),'can_govern_truth':False}
    validate(payload);return payload

def validate(p):
    if not isinstance(p,dict) or p.get('schema')!=SCHEMA or p.get('ifc_schema')!='IFC2X3' or p.get('reader_version')!='0.8.5' or p.get('can_govern_truth') is not False:raise ValueError('Invalid IFC space profile receipt.')
    nodes=p.get('nodes');rows=p.get('spaces')
    if not isinstance(nodes,list) or not 1<=len(nodes)<=MAX_ROWS or not isinstance(rows,list) or not 1<=len(rows)<=1500:raise ValueError('Space source scope invalid.')
    if len(json.dumps(nodes,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())>MAX_PACKET_BYTES or len(json.dumps(rows,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())>MAX_PACKET_BYTES:raise ValueError('Space source packet size exceeded.')
    ids={}
    for n in nodes:
        if not isinstance(n,list) or len(n)!=4 or type(n[0]) is not int or n[0]<=0 or n[0] in ids or not isinstance(n[1],str) or not re.fullmatch(r'IFC[A-Z0-9_]+',n[1]) or not isinstance(n[2],str) or not re.fullmatch(r'[0-9a-f]{64}',n[2]) or not isinstance(n[3],dict):raise ValueError('Invalid authored profile source node.')
        ids[n[0]]=n
    if list(ids)!=sorted(ids) or ids.get(p.get('project_step'),[0,None])[1]!='IFCPROJECT' or ids.get(p.get('unit_step'),[0,None])[1]!='IFCUNITASSIGNMENT':raise ValueError('Missing or unordered project/unit source evidence.')
    seen=set();steps=[]
    for r in rows:
        if set(r)!={'step','guid','name','long_name','placement_step','representation_step','quantity_links'} or ids.get(r['step'],[0,None])[1]!='IFCSPACE' or not isinstance(r['guid'],str) or not re.fullmatch(r'[0-3][0-9A-Za-z_$]{21}',r['guid']) or r['guid'] in seen:raise ValueError('Invalid space identity.')
        a=ids[r['step']][3]
        if (a['GlobalId'],a['Name'],a['LongName'],a['ObjectPlacement'],a['Representation'])!=(r['guid'],r['name'],r['long_name'],r['placement_step'],r['representation_step']):raise ValueError('Space source identity differs.')
        if any(x is not None and x not in ids for x in (r['placement_step'],r['representation_step'])):raise ValueError('Space source geometry pointer missing.')
        for link in r['quantity_links']:
            if len(link)!=2 or ids.get(link[0],[0,None])[1]!='IFCRELDEFINESBYPROPERTIES' or ids.get(link[1],[0,None])[1]!='IFCELEMENTQUANTITY' or r['step'] not in ids[link[0]][3]['RelatedObjects'] or ids[link[0]][3]['RelatingPropertyDefinition']!=link[1]:raise ValueError('Space quantity source relation differs.')
        seen.add(r['guid']);steps.append(r['step'])
    if steps!=sorted(set(steps)):raise ValueError('Space source order differs.')
    return True
