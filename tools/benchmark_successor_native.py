"""Independent publisher paired-reference observations after actual worker restore.
Document derivative geometry and raw-record coverage separately. No certified QTO.
"""
import argparse,collections,hashlib,json,math,re,sqlite3,sys
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts/reader_qualification'))
from probe import dxf_fingerprint
import ezdxf
import ifcopenshell
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def counter_metric(e,a):
    return {'expected':sum(e.values()),'observed':sum(a.values()),'matching':sum((e&a).values())}
def n(x):return round(float(x),6)
def v3(x):return tuple(n(y) for y in x)
def geom_source(e):
    t=e.dxftype();p=e.dxf
    if t=='LINE':return (v3(p.start),v3(p.end))
    if t=='ARC':return (v3(p.center),n(p.radius),n(p.start_angle),n(p.end_angle))
    if t=='CIRCLE':return (v3(p.center),n(p.radius))
    if t=='LWPOLYLINE':return (bool(e.closed),tuple(v3(x) for x in e.get_points('xyseb')))
    if t=='TEXT':return (str(p.text),v3(p.insert),n(p.height),n(p.rotation))
    if t=='MTEXT':return (e.plain_text(),v3(p.insert))
    if t=='INSERT':return (str(p.name).casefold(),v3(p.insert),n(p.rotation))
def geom_raw(r):
    t=r.get('entity_type')
    def coord(p):return tuple(n(r[p+'_'+k]) for k in ('x','y','z'))
    def num(k):return n(r[k])
    if t=='LINE':return(coord('start'),coord('end'))
    if t=='ARC':return(coord('center'),num('radius'),num('start_angle_deg'),num('end_angle_deg'))
    if t=='CIRCLE':return(coord('center'),num('radius'))
    if t=='LWPOLYLINE':return(bool(r['closed']),tuple(tuple(n(p[k]) for k in ('x','y','start_width','end_width','bulge')) for p in r['vertices']))
    if t=='TEXT':return(str(r['text']),tuple(num(k) for k in ('x','y','z')),num('height'),num('rotation_deg'))
    if t=='MTEXT':
        from ezdxf.tools.text import plain_mtext
        return(plain_mtext(r['text']),tuple(num(k) for k in ('x','y','z')))
    if t=='INSERT':return(str(r['block_name']).casefold(),coord('insert'),num('rotation_deg'))
def db_data(work,case):
    ext=case['extension'];sha_=case['expected_sha256']
    proj=next(q for q in work.glob('project_'+sha_[:12]+'_'+ext[1:]+'_*') if not q.name.endswith('__original'))
    path=next(proj.rglob('*.sqlite3'));c=sqlite3.connect(path)
    info=json.loads(c.execute('select diagnostics_json from extraction_runs order by rowid desc limit 1').fetchone()[0])
    raw=[json.loads(x[0]) for x in c.execute('select raw_json from native_reader_records order by ordinal')]
    mpp=[(k,uid,json.loads(j)) for k,uid,j in c.execute('select record_kind,source_uid,raw_json from mspdi_records order by ordinal')]
    c.close()
    assert case['archive_exact'] and case['independent_restore_exact']
    derived=path.parent/info['derivative_archive_relpath']
    assert sha(derived)==info['derivative_sha256']
    return raw,mpp,derived,info
def detailed_dwg_metrics(stem,raw,corpus):
    """Reference ASCII source tags vs persisted DWG derivative observations.
    Handle equality is deliberately not asserted; compare field multisets.
    Original and derivative authorities remain separate.
    """
    from tools.verify_public_dxf_corpus import source_entities,source_blocks
    from ezdxf.tools.text import plain_mtext
    ref=source_entities(corpus/(stem+".dxf"))
    exp=collections.defaultdict(collections.Counter)
    obs=collections.defaultdict(collections.Counter)
    for typ,values in ref:
        tags=dict(values);layer=tags.get(8,"0").casefold()
        if typ=="DIMENSION":
            kind=int(tags[70])&15
            if 42 in tags:
                exp["dimension_recorded_values"][(layer,kind,n(tags[42]))]+=1
                exp["dimension_geometry_values"][(layer,kind,n(tags[42]))]+=1
            if 1 in tags:exp["dimension_text_override"][(layer,kind,tags[1])]+=1
        elif typ=="MTEXT":
            literal="".join(v for c,v in values if c in (3,1))
            exp["mtext_raw_controls"][(layer,literal)]+=1
            exp["mtext_readable_text"][(layer,plain_mtext(literal))]+=1
            exp["mtext_character_height"][(layer,n(tags[40]))]+=1
        elif typ=="HATCH":
            if int(tags.get(91,0))!=1 or not int(tags.get(92,0))&2:continue
            start=next(i for i,(c,v) in enumerate(values) if c==93);pts=[]
            for code,v in values[start+1:]:
                if code==97:break
                if code==10:pts.append([n(v),0.,0.])
                elif code in (20,42):pts[-1][{20:1,42:2}[code]]=n(v)
            exp["hatch_boundaries"][(layer,tags[2],bool(int(tags[73])),tuple(tuple(x) for x in pts))]+=1
            exp["hatch_pattern_lines"][(layer,tags[2],n(tags[53]),n(tags[43]),n(tags[44]),n(tags[45]),n(tags[46]))]+=1
    for r in raw:
        if r.get("record_type")=="dxf_block":continue
        layer=str(r.get("layer","0")).casefold()
        kind=r.get("dimension_kind_code")
        if r.get("entity_type")=="DIMENSION":
            if r.get("source_recorded_measurement") is not None:obs["dimension_recorded_values"][(layer,kind,n(r["source_recorded_measurement"]))]+=1
            if r.get("geometry_derived_measurement") is not None:obs["dimension_geometry_values"][(layer,kind,n(r["geometry_derived_measurement"]))]+=1
            if r.get("text_override") not in (None,"<>"):obs["dimension_text_override"][(layer,kind,r["text_override"])]+=1
        elif r.get("entity_type")=="MTEXT":
            if r.get("raw_text") is not None:obs["mtext_raw_controls"][(layer,r["raw_text"])]+=1
            if r.get("plain_text") is not None:obs["mtext_readable_text"][(layer,r["plain_text"])]+=1
            if r.get("height") is not None:obs["mtext_character_height"][(layer,n(r["height"]))]+=1
        elif r.get("entity_type")=="HATCH":
            for p in r.get("boundary_paths",[]):
                if p.get("path_type")=="POLYLINE":
                    obs["hatch_boundaries"][(layer,r.get("pattern_name"),p.get("closed"),tuple(v3(x) for x in p["vertices"]))]+=1
            for pa in r.get("pattern_lines",[]):
                obs["hatch_pattern_lines"][(layer,r.get("pattern_name"),n(pa[0]),n(pa[1][0]),n(pa[1][1]),n(pa[2][0]),n(pa[2][1]))]+=1
    blocks=source_blocks(corpus/(stem+".dxf"))
    for block in blocks.values():
        exp["block_definition_entity_types"][tuple(sorted(x[1] for x in block["entities"]))]+=1
    for r in raw:
        if "definition_entities" in r:
            obs["block_definition_entity_types"][tuple(sorted(x["entity_type"] for x in r["definition_entities"]))]+=1
    return {key:counter_metric(exp[key],obs[key]) for key in sorted(set(exp)|set(obs))}

def dwg(case,raw,derived,corpus):
    name=case['file'];stem=Path(name).stem;actual=ezdxf.readfile(derived)
    results={'file':name,'source_sha256':case['expected_sha256'],'persisted_raw_records':len(raw)}
    if stem in ('sample-bracket','sample-floorplan'):
        source=ezdxf.readfile(corpus/(stem+'.dxf'));ref=dxf_fingerprint(source);got=dxf_fingerprint(actual)
        results['derived_modelspace_identity']=counter_metric(ref[0],got[0]);results['derived_geometry']=counter_metric(ref[1],got[1])
        results['units_match']=ref[2]==got[2]
        keys=lambda e:(e.dxftype(),str(e.dxf.layer).casefold(),geom_source(e))
        es=collections.Counter(keys(e) for e in source.modelspace() if geom_source(e) is not None)
        ast=collections.Counter()
        for r in raw:
            if str(r.get('layout','')).casefold() not in ('model','modelspace'):continue
            try:g=geom_raw(r)
            except (KeyError,TypeError,ValueError):g=None
            if g is not None:ast[(r.get('entity_type'),str(r.get('layer')).casefold(),g)]+=1
        results['persisted_modelspace_supported_geometry']=counter_metric(es,ast)
        results['detailed_source_field_metrics']=detailed_dwg_metrics(stem,raw,corpus)
        results['scope']='paired DXF geometry, derivative and independently restored raw fields, detailed native dimension/HATCH/MTEXT/block comparisons; not original DWG source equivalence'
    else:
        oracle=(corpus/(stem+'.txt')).read_text(encoding='utf-8')
        def coordinate(field):return tuple(float(x) for x in re.search(r'; +'+re.escape(field)+r' = \(([^)]+)\)',oracle).group(1).split())
        def number(field):return float(re.search(r'; +'+re.escape(field)+r' = ([\d.+-]+)',oracle).group(1))
        close=lambda a,b:math.isclose(a,b,abs_tol=.001,rel_tol=0)
        vc=lambda a,b:len(a)==len(b) and all(close(x,y) for x,y in zip(a,b))
        t={'Line':'LINE','Arc':'ARC','Text':'MTEXT'}[stem]
        ents=[r for r in raw if r.get('entity_type')==t and str(r.get('layout','')).casefold() in ('model','modelspace')]
        checks={'one_entity':len(ents)==1}
        if len(ents)==1:
            r=ents[0];g=geom_raw(r)
            if t=='LINE':checks.update(start=vc(g[0],coordinate('StartPoint')),end=vc(g[1],coordinate('EndPoint')))
            elif t=='ARC':checks.update(center=vc(g[0],coordinate('Center')),radius=close(g[1],number('Radius')),start_angle=close(math.radians(g[2]),number('StartAngle')),end_angle=close(math.radians(g[3]),number('EndAngle')))
            else:
                expected=re.search(r'; +TextString = "([^"]+)"',oracle).group(1)
                checks.update(text=g[0]==expected,insertion=vc(g[1],coordinate('InsertionPoint')))
        results['publisher_property_checks']=checks
        results['scope']='independent AutoCAD property dump, exact selected text and geometry with 0.001 tolerance'
    return results
def rvt(case,raw,derived,corpus):
    source=ifcopenshell.open(str(corpus/'reference.ifc'));model=ifcopenshell.file.from_string(derived.read_text(encoding='utf-8'))
    cats=('IfcBuildingStorey','IfcWall','IfcSlab','IfcDoor','IfcWindow','IfcColumn','IfcBeam','IfcRoof','IfcSpace','IfcMaterial','IfcUnitAssignment')
    count=[{'category':k,'expected':len(source.by_type(k,include_subtypes=False)),'observed':len(model.by_type(k,include_subtypes=False))} for k in cats]
    return {'file':case['file'],'source_sha256':case['expected_sha256'],'paired_ifc_category_counts':count,
            'persisted_raw_records':len(raw),'unique_native_ids':len({str(r['id']) for r in raw if r.get('id') is not None}),
            'scope':'publisher companion IFC categorical counts only, not element-ID equivalence, material or geometry qualification'}
def mpp(case,records,corpus):
    stem=Path(case['file']).stem;ref=corpus/('task-links.xml' if stem=='task-links-modern-variant' else stem+'.xml')
    root=ET.parse(ref).getroot();ns={'m':'http://schemas.microsoft.com/project'}
    def xmlscalar(x,key):return x.findtext('m:'+key,default=None,namespaces=ns)
    def duration(x):
        if not x:return x
        m=re.fullmatch(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?',x)
        if not m:return x
        h,mi,s=m.groups();return Decimal(h or '0')*3600+Decimal(mi or '0')*60+Decimal(s or '0')
    e={xmlscalar(t,'UID'):t for t in root.findall('m:Tasks/m:Task',ns) if xmlscalar(t,'UID')!='0'}
    a={uid:r for k,uid,r in records if k=='task' and uid!='0'}
    mapping={'name':'Name','wbs':'WBS','outline_level':'OutlineLevel','start':'Start','finish':'Finish','duration_iso':'Duration','duration_format_code':'DurationFormat','total_slack_tenths_minute':'TotalSlack','free_slack_tenths_minute':'FreeSlack'}
    def normalize(key,val):
        if key=='duration_iso':return duration(val)
        if key in ('outline_level','duration_format_code','total_slack_tenths_minute','free_slack_tenths_minute'):return int(val) if val not in ('',None) else None
        return val or None
    fields=[]
    for k,xml in mapping.items():
        exp={uid:normalize(k,xmlscalar(t,xml)) for uid,t in e.items()}
        obs={uid:normalize(k,r.get(k)) for uid,r in a.items()}
        fields.append({'field':k,'expected':len(exp),'observed':len(obs),'matching':sum(exp[x]==obs[x] for x in exp.keys()&obs.keys())})
    expected_rel=collections.Counter((xmlscalar(t,'UID'),xmlscalar(l,'PredecessorUID'),xmlscalar(l,'Type'),xmlscalar(l,'LinkLag'),xmlscalar(l,'LagFormat')) for t in root.findall('m:Tasks/m:Task',ns) for l in t.findall('m:PredecessorLink',ns))
    f=lambda v:str(v) if v is not None else None
    actual_rel=collections.Counter((r['successor_uid'],r['predecessor_uid'],f(r['type_code']),f(r['lag_raw']),f(r['lag_format_code'])) for k,_,r in records if k=='relation')
    expected_cals=collections.Counter(xmlscalar(x,'Name') for x in root.findall('m:Calendars/m:Calendar',ns))
    actual_cals=collections.Counter(r['fields'].get('Name') for k,_,r in records if k=='calendar')
    return {'file':case['file'],'source_sha256':case['expected_sha256'],'paired_xml':ref.name,'task_identity':counter_metric(collections.Counter(e.keys()),collections.Counter(a.keys())),
            'task_fields':fields,'relation_signatures':counter_metric(expected_rel,actual_rel),'calendar_names':counter_metric(expected_cals,actual_cals),
            'raw_xml_sections':sum(k=='raw_xml_section' for k,_,_ in records),'scope':'publisher companion MSPDI fields and relation/calendar names; modern binary variant uses original source XML as comparison only; no independently computed CPM'}
def main():
    p=argparse.ArgumentParser();p.add_argument('--corpus',type=Path,required=True);p.add_argument('--work',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--dwg-only',action='store_true');p.add_argument('--mpp-only',action='store_true');a=p.parse_args()
    manifest=json.loads((ROOT/'benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json').read_text(encoding="utf-8"))['artifacts']
    for x in manifest:
        f=a.corpus/x['file']
        if f.is_file():assert sha(f)==x['sha256'],f.name
    results=[]
    for case in json.loads((a.work/'operation-results.json').read_text(encoding="utf-8")):
        ext=case['extension'];raw,sched,derived,info=db_data(a.work,case)
        if ext=='.dwg':m=dwg(case,raw,derived,a.corpus)
        elif ext=='.rvt':m=rvt(case,raw,derived,a.corpus)
        elif ext=='.mpp':m=mpp(case,sched,a.corpus)
        else:raise ValueError(ext)
        m['extension']=ext;results.append(m)
    assert len(results)==(4 if a.mpp_only else 5 if a.dwg_only else 10)
    if a.mpp_only:assert all(r['extension']=='.mpp' for r in results)
    a.output.write_text(json.dumps({'scope':'independent scoped source comparisons on restored review-only native pipeline, no geometry/takeoff certification','results':results},indent=2)+'\n',encoding='utf-8')
if __name__=='__main__':main()

