"""Compare independent publisher IFC material associations by native ElementId.
Keep native decoded material fields and scaffold derivative links separate.
"""
import argparse,collections,hashlib,json,sqlite3
from pathlib import Path
import ifcopenshell
import ifcopenshell.util.element as util
SRC_SHA='c805df445d613b408e37337765572021265e3f5dfdc7d1fa53b22ba1600b8014'
REF_SHA='bfdf36ffb0bb768f3409d818403990e64d4c262c6780603be87f8077387ad86d'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 p=argparse.ArgumentParser();p.add_argument('--corpus',type=Path,required=True);p.add_argument('--work',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 assert sha(a.corpus/'2024_Core_Interior.rvt')==SRC_SHA and sha(a.corpus/'reference.ifc')==REF_SHA
 op=next(x for x in json.loads((a.work/'operation-results.json').read_text(encoding="utf-8")) if x['expected_sha256']==SRC_SHA);assert op['archive_exact'] and op['independent_restore_exact']
 root=next(x for x in a.work.glob('project_*_rvt_*') if not x.name.endswith('__original'))
 db=next(root.rglob('*.sqlite3'));c=sqlite3.connect(db)
 info=json.loads(c.execute('select diagnostics_json from extraction_runs').fetchone()[0])
 assert sha(db.parent/info['derivative_archive_relpath'])==info['derivative_sha256']
 records=[(k,json.loads(raw)) for k,raw in c.execute('select record_type,raw_json from native_reader_records order by ordinal')];c.close()
 native={str(r['id']):r for k,r in records if 'id' in r and 'class_name' in r}
 mats={int(r['id']):r['typed']['name'] for r in native.values() if r['class_name']=='Material' and r.get('typed')}
 derivative=collections.defaultdict(set)
 for k,r in records:
  if k!='rvt_derivative_material_association':continue
  assert r['use']=='RVT_SCAFFOLD_DERIVATIVE_REVIEW_ONLY'
  names={g['attributes'].get('Name') for g in r['material_graph'].values() if g['type']=='IfcMaterial' and g['attributes'].get('Name')}
  for obj in r['related_objects']:
   if obj['native_id_candidate']:derivative[obj['native_id_candidate']].update(names)
 ref=ifcopenshell.open(str(a.corpus/'reference.ifc'))
 refnames={m.Name for m in ref.by_type('IfcMaterial') if m.Name}
 named=refnames-{'<Unnamed>'}
 result=[]
 for typ in ('IfcWall','IfcColumn','IfcSlab','IfcDoor','IfcWindow'):
  es=ref.by_type(typ,include_subtypes=False)
  row={'category':typ,'expected_elements':len(es),'native_id_matches':0,'expected_material_pairs':0,'native_explicit_material_matches':0,'derivative_material_matches':0,'combined_candidate_matches':0}
  missing=collections.Counter();extra=collections.Counter()
  for e in es:
   id_=str(e.Tag)
   names={m.Name for m in util.get_materials(e) if m.Name}
   row['expected_material_pairs']+=len(names)
   item=native.get(id_)
   if item:row['native_id_matches']+=1
   explicit=set()
   if item:
    explicit={x['value'] for x in item['fields'] if 'material' in x.get('name','').casefold() and isinstance(x.get('value'),str)}
    for x in item['parameters']:
     if x.get('storage_type')=='ElementId' and x.get('value') in mats and ('material' in str(x.get('spec_type_id','')).lower() or 'material' in str(x.get('name','')).lower()):
      explicit.add(mats[x['value']])
   d=derivative[id_]
   row['native_explicit_material_matches']+=len(names&explicit)
   row['derivative_material_matches']+=len(names&d)
   row['combined_candidate_matches']+=len(names&(explicit|d))
   missing.update(names-(explicit|d));extra.update((explicit|d)-names)
  row['combined_missing_names']=dict(missing);row['combined_additional_names']=dict(extra);result.append(row)
 fields=['expected_elements','native_id_matches','expected_material_pairs','native_explicit_material_matches','derivative_material_matches','combined_candidate_matches']
 total={k:sum(x[k] for x in result) for k in fields}
 out={'scope':'Publisher IFC Tag compared with native Revit ElementId; named material inventory and per-element association observations. Raw decoder material fields and scaffold IFC derivative links separately counted. Candidate union is not certified precision, true native material completeness or measured QTO. Unnamed source references explicitly unqualified.','source_sha256':SRC_SHA,'reference_sha256':REF_SHA,'native_material_definition_count':len(mats),'reference_material_names':len(refnames),'reference_named_materials':len(named),'native_named_material_matches':len(set(mats.values())&named),'persisted_native_element_records':len(native),'persisted_derivative_material_association_records':sum(k=='rvt_derivative_material_association' for k,_ in records),'total':total,'by_category':result}
 a.output.write_text(json.dumps(out,indent=2)+'\n',encoding='utf-8')
if __name__=='__main__':main()
