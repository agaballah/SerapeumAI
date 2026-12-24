import hashlib,json,collections,sys,sqlite3,argparse,math
from pathlib import Path
import ifcopenshell,ifcopenshell.geom,ifcopenshell.util.element
import numpy as np
classes=['IfcWall','IfcColumn','IfcSlab','IfcDoor','IfcWindow','IfcCurtainWall','IfcPlate','IfcMember']
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def shape_values(e,settings):
 try:
  shape=ifcopenshell.geom.create_shape(settings,e)
  g=shape.geometry
  v=np.asarray(g.verts,dtype=float).reshape(-1,3)
  if not v.size: return {'hold':'empty shape'}
  d=np.ptp(v,axis=0)
  from ifcopenshell.util.shape import get_volume
  return {'bbox_axis_extents_m':[float(i) for i in d],'volume_m3':float(get_volume(g)),'representations':[r.RepresentationType for r in e.Representation.Representations]}
 except Exception as exc:return {'hold':str(exc)[:200]}
def freeze(source,reference,dest):
 m=ifcopenshell.open(reference)
 settings=ifcopenshell.geom.settings()
 settings.set(settings.USE_WORLD_COORDS,True)
 rows={};dup=[];excluded=[]
 for c in classes:
  ee=sorted(m.by_type(c,include_subtypes=True),key=lambda e:(str(e.Tag),e.id()))
  counts=collections.Counter(str(e.Tag) for e in ee if getattr(e,'Tag',None))
  unique=[e for e in ee if e.Tag and counts[str(e.Tag)]==1 and str(e.Tag).isdigit()]
  dup.extend((c,str(e.Tag),e.GlobalId) for e in ee if e.Tag and counts[str(e.Tag)]>1)
  excluded.extend((c,str(e.Tag),e.GlobalId) for e in ee if not e.Tag or not str(e.Tag).isdigit())
  # Deterministic evenly spaced IDs for source geometry, selected using only publisher output.
  n=min(12,len(unique));picked={str(unique[i].Tag) for i in sorted({int(i*(len(unique)-1)/max(n-1,1)) for i in range(n)})} if n else set()
  for e in unique:
   mats=sorted({v.Name for v in ifcopenshell.util.element.get_materials(e) if v is not None and v.Name is not None})
   row={'class':e.is_a(),'category':c,'global_id':e.GlobalId,'name':e.Name,'materials':mats}
   if str(e.Tag) in picked:row['geometry']=shape_values(e,settings)
   if str(e.Tag) in rows: raise ValueError('nonunique across classes')
   rows[str(e.Tag)]=row
 obj={'source_sha256':sha(source),'reference_sha256':sha(reference),'reference_file':Path(reference).name,'publisher_export_schema':m.schema,'classes':classes,'scope':'Frozen before fresh RVT decode: all unique numeric IFC Tag IDs in selected classes; separate per-element named and unnamed five/eight classification material pairs. Geometry: deterministic evenly spaced <=12 numeric Tag IDs per class, publisher mesh world-axis extents and enclosed volume from IFC; zero/failed or non-solid geometry is held, not discarded. Compare absent and incorrect fields, no equivalence/authority claimed. BBox absolute tolerance 0.005m or 1%, volume 0.001m3 or 2%.','duplicate_tag_records':dup,'excluded_missing_nonnumeric_tag_records':excluded,'elements':rows}
 Path(dest).write_text(json.dumps(obj,indent=2,ensure_ascii=False)+'\n')
 print('frozen',len(rows),'pairs',sum(len(v['materials']) for v in rows.values()),'geom',sum('geometry' in r for r in rows.values()),'dup',len(dup),'missing/non-num',len(excluded),'digest',sha(dest),flush=True)


def count_metric(expected,emitted):
 tp=len(expected&emitted)
 return {'expected':len(expected),'emitted':len(emitted),'correct':tp,'missing':len(expected-emitted),'unexpected':len(emitted-expected),
         'recall_pct':100*tp/len(expected) if expected else None,'precision_pct':100*tp/len(emitted) if emitted else None}

def material_names(records):
 """Return independent lanes, never a union of competing observations."""
 mats={int(r['id']):r['typed']['name'] for r in records if r.get('class_name')=='Material' and r.get('typed') and r['typed'].get('name')}
 out=collections.defaultdict(set)
 for r in records:
  id_=str(r['id'])
  for x in r.get('fields',[]):
   if 'material' in x.get('name','').casefold() and isinstance(x.get('value'),str):out[id_].add(x['value'])
  for x in r.get('parameters',[]):
   v=x.get('value')
   if (x.get('storage_type')=='ElementId' and isinstance(v,int) and v in mats
       and ('material' in str(x.get('spec_type_id','')).lower() or 'material' in str(x.get('name','')).lower())):
    out[id_].add(mats[v])
 return out

def persisted_associations(records):
 out=collections.defaultdict(set)
 for r in records:
  if r.get('use')!='RVT_SCAFFOLD_DERIVATIVE_REVIEW_ONLY':raise ValueError('Non-derivative association')
  names={g['attributes'].get('Name') for g in r['material_graph'].values() if g['type']=='IfcMaterial' and g['attributes'].get('Name') is not None}
  for obj in r['related_objects']:
   if obj.get('native_id_candidate'):out[str(obj['native_id_candidate'])].update(names)
 return out

def material_metric(ids,rows,observed):
 expected={(i,n) for i in ids for n in rows[i]['materials'] if n not in ('','<Unnamed>')}
 emitted={(i,n) for i in ids for n in observed.get(i,()) if n not in ('','<Unnamed>')}
 unnamed={(i,n) for i in ids for n in rows[i]['materials'] if n in ('','<Unnamed>')}
 seen_unnamed={(i,n) for i in ids for n in observed.get(i,()) if n in ('','<Unnamed>')}
 return {**count_metric(expected,emitted),'unnamed_expected_hold':len(unnamed),
    'unnamed_emitted_hold':len(seen_unnamed),'unnamed_literal_matches':len(unnamed&seen_unnamed),
    'missing_pairs_sha256':hashlib.sha256(json.dumps(sorted(expected-emitted),ensure_ascii=False).encode()).hexdigest(),
    'unexpected_pairs_sha256':hashlib.sha256(json.dumps(sorted(emitted-expected),ensure_ascii=False).encode()).hexdigest(),
    'missing_name_counts':dict(collections.Counter(n for _,n in expected-emitted)),
    'unexpected_name_counts':dict(collections.Counter(n for _,n in emitted-expected))}

def geometry_metric(rows,by_id,settings):
 tests=[]; counts=collections.Counter()
 for id_,r in rows.items():
  if 'geometry' not in r:continue
  expected=r['geometry'];out={'id':id_,'class':r['category'],'expected':expected}
  if 'hold' in expected:
   counts['reference_geometry_hold']+=1;out['status']='REFERENCE_HOLD';tests.append(out);continue
  counts['bbox_expected']+=1
  valid_volume=math.isfinite(expected['volume_m3']) and expected['volume_m3']>1e-9
  if valid_volume:counts['volume_expected']+=1
  else:counts['reference_volume_hold']+=1
  got=by_id.get(id_,[])
  if len(got)!=1:
   out['status']='ABSENT_OR_AMBIGUOUS_ID';counts['missing_or_ambiguous_id']+=1;tests.append(out);continue
  actual=shape_values(got[0],settings);out['observed']=actual
  if 'hold' in actual:
   counts['geometry_hold']+=1;out['status']='GEOMETRY_HOLD';tests.append(out);continue
  counts['bbox_emitted']+=1
  match=all(abs(a-b)<=max(.005,.01*abs(b)) for a,b in zip(actual['bbox_axis_extents_m'],expected['bbox_axis_extents_m']))
  counts['bbox_correct']+=int(match);out['bbox_match']=match
  if valid_volume and math.isfinite(actual['volume_m3']):
   counts['volume_emitted']+=1
   ok=abs(actual['volume_m3']-expected['volume_m3'])<=max(.001,.02*abs(expected['volume_m3']))
   counts['volume_correct']+=int(ok);out['volume_match']=ok
  elif valid_volume:counts['observed_volume_hold']+=1
  out['status']='OBSERVED_REVIEW_ONLY';tests.append(out)
 for k in ['bbox','volume']:
  for p,d in [('recall','expected'),('precision','emitted')]:
   counts[k+'_'+p+'_pct']=100*counts[k+'_correct']/counts[k+'_'+d] if counts[k+'_'+d] else None
 return dict(counts),tests

def score(oracle,records,associations,derived):
 rows=oracle['elements'];native={str(r['id']) for r in records};explicit=material_names(records);stored=persisted_associations(associations)
 model=ifcopenshell.open(str(derived));by_id=collections.defaultdict(list)
 for e in model.by_type('IfcElement'):
  if getattr(e,'Tag',None) and str(e.Tag).isdigit():by_id[str(e.Tag)].append(e)
 # A Revit opening can intentionally share its host/insert Tag. Require
 # the expected IFC category, not arbitrary first match, and hold duplicate
 # candidates within that category.
 typed_by_id={k:[e for e in by_id.get(k,[]) if e.is_a(v["category"])] for k,v in rows.items()}
 # Geometry and independent IFC material graph can be audited from archived derivative.
 # This is not the same thing as the material associations stored by the application.
 graph=collections.defaultdict(set)
 for k,v in typed_by_id.items():
  if len(v)==1:
   graph[k].update(x.Name for x in ifcopenshell.util.element.get_materials(v[0]) if x is not None and x.Name is not None)
 result={}
 for c in oracle['classes']:
  ids={k for k,v in rows.items() if v['category']==c}
  if not ids:continue
  derived_ids={k for k,v in by_id.items() if sum(e.is_a(c) for e in v)==1}
  result[c]={'expected_ids':len(ids),'native_ids_present':len(ids&native),'derived_typed_id':count_metric(ids,derived_ids),
    'native_explicit_material':material_metric(ids,rows,explicit),'persisted_derivative_material':material_metric(ids,rows,stored),
    'archived_ifc_material_graph':material_metric(ids,rows,graph)}
 ids=set(rows)
 settings=ifcopenshell.geom.settings();settings.set(settings.USE_WORLD_COORDS,True)
 g,tests=geometry_metric(rows,typed_by_id,settings)
 return {'scope':'No union between independent observation lanes. Material precision is scoped to expected numeric Tag identities only; mismatched names are false positives against publisher export, omitted names are missing, unnamed placeholders held. Extra/missing derivative typed IDs separately reported. Geometry is an archived derivative comparison against publisher IFC and not 3D source authority.',
     'classification_by_category':result,'native_ids_present':len(ids&native),'expected_native_ids':len(ids),
     'native_explicit_material':material_metric(ids,rows,explicit),'persisted_derivative_material':material_metric(ids,rows,stored),
     'archived_ifc_material_graph':material_metric(ids,rows,graph),'geometry':g,'geometry_checks':tests,'can_govern_quantity':False}

def main():
 a=argparse.ArgumentParser();sub=a.add_subparsers(dest='mode',required=True)
 f=sub.add_parser('freeze');f.add_argument('source');f.add_argument('reference');f.add_argument('output')
 d=sub.add_parser('direct');d.add_argument('oracle');d.add_argument('raw');d.add_argument('derived');d.add_argument('output')
 m=sub.add_parser('restored');m.add_argument('oracle');m.add_argument('work');m.add_argument('output')
 q=a.parse_args()
 if q.mode=='freeze':freeze(q.source,q.reference,q.output);return
 oracle=json.loads(Path(q.oracle).read_text())
 if q.mode=='direct':
  from src.engine.extractors.rvt_derivative_material_evidence import capture_associations
  raw=json.loads(Path(q.raw).read_text());records=raw['elements'];derived=Path(q.derived)
  assoc=[r for _,_,r in capture_associations(derived,{str(r['id']) for r in records},50000-len(records))]
  meta={'reader_version':raw['reader_version'],'raw_sha256':sha(q.raw),'derivative_sha256':sha(derived),
        'direct_only':True,'reader_exported_summary':raw['export_diagnostics']['exported'],'source_coverage':raw['export_diagnostics']['source_coverage']}
 else:
  work=Path(q.work);op=json.loads((work/'operation-results.json').read_text())[0]
  assert op['expected_sha256']==oracle['source_sha256'] and op['archive_exact'] and op['independent_restore_exact']
  project=next(p for p in work.glob('project_*') if not p.name.endswith('__original'))
  db=next(project.rglob('*.sqlite3'));c=sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True)
  assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
  info=json.loads(c.execute('select diagnostics_json from extraction_runs').fetchone()[0]);derived=db.parent/info['derivative_archive_relpath']
  assert sha(derived)==info['derivative_sha256']
  allrecords=[(kind,json.loads(raw)) for kind,raw in c.execute('select record_type,raw_json from native_reader_records order by ordinal')];c.close()
  records=[r for k,r in allrecords if 'id' in r and 'class_name' in r];assoc=[r for k,r in allrecords if k=='rvt_derivative_material_association']
  meta={'operation':op,'reader_version':info['reader_revision'],'derivative_sha256':sha(derived),
        'direct_only':False,'reader_exported_summary':info['reader_diagnostics']['export_diagnostics']['exported'],
        'source_coverage':info['reader_diagnostics']['export_diagnostics']['source_coverage']}
 out={'expected_oracle_sha256':sha(q.oracle),'source_sha256':oracle['source_sha256'],'reference_sha256':oracle['reference_sha256'],**meta,**score(oracle,records,assoc,derived)}
 Path(q.output).write_text(json.dumps(out,indent=2,ensure_ascii=False)+'\n')
 print({k:out[k] for k in ('reader_version','native_ids_present','expected_native_ids','native_explicit_material','persisted_derivative_material','archived_ifc_material_graph','geometry')})
if __name__=='__main__':main()
