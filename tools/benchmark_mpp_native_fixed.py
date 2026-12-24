"""Compare exact archived MPP native fixed-byte observations to publisher XML.
olefile is a development-only independent OLE oracle, never an app dependency.
"""
import argparse,hashlib,json,sqlite3,struct,collections
from pathlib import Path
from xml.etree import ElementTree as ET
import olefile
NS={'m':'http://schemas.microsoft.com/project'}
FIELDS={'free_slack':'FreeSlack','start_slack':'StartSlack','finish_slack':'FinishSlack',
        'total_slack':'TotalSlack','actual_duration_units_code':'DurationFormat'}
def sha_bytes(b):return hashlib.sha256(b).hexdigest()
def sha(p):return sha_bytes(Path(p).read_bytes())
def freeze(corpus,pairs):
 out={}
 for stem,refstem in pairs.items():
  f=corpus/(refstem+'.xml');src=corpus/(stem+'.mpp');r=ET.parse(f).getroot();rows={}
  for t in r.findall('m:Tasks/m:Task',NS):
   u=t.findtext('m:UID',namespaces=NS)
   if u in (None,'0'):continue
   if u in rows:raise ValueError('Duplicate publisher XML UID')
   rows[u]={k:t.findtext('m:'+k,namespaces=NS) for k in ('UID','ID','Name','Duration','DurationFormat','Manual','TotalSlack','FreeSlack','StartSlack','FinishSlack','EarlyStart','EarlyFinish','LateStart','LateFinish','ActualStart','ActualFinish','PercentComplete')}
  out[stem]={'source_sha256':sha(src),'reference_sha256':sha(f),'xml_author':r.findtext('m:Author',namespaces=NS),'save_version':r.findtext('m:SaveVersion',namespaces=NS),
    'minutes_per_day':r.findtext('m:MinutesPerDay',namespaces=NS),'minutes_per_week':r.findtext('m:MinutesPerWeek',namespaces=NS),'tasks':rows}
 return out
def metric(expected,emitted):
 matched=sum(expected[k]==emitted[k] for k in expected.keys()&emitted.keys())
 wrong={k:{'expected':expected[k],'observed':emitted[k]} for k in expected.keys()&emitted.keys() if expected[k]!=emitted[k]}
 return {'expected':len(expected),'emitted_in_reference_scope':len(emitted.keys()&expected.keys()),'correct':matched,'wrong':wrong,
     'missing':sorted(expected.keys()-emitted.keys()),'emitted_without_reference':sorted(emitted.keys()-expected.keys()),
     'recall_pct':100*matched/len(expected) if expected else None,
     'scoped_precision_pct':100*matched/len(emitted.keys()&expected.keys()) if emitted.keys()&expected.keys() else None}
def source_verify(src,summary,rows):
 def i32(b,i):return struct.unpack_from('<i',b,i)[0]
 def u16(b,i):return struct.unpack_from('<H',b,i)[0]
 with olefile.OleFileIO(src) as o:
  root=summary['project_storage'];props=o.openstream([root,'Props']).read()
  meta=o.openstream([root,'TBkndTask','FixedMeta']).read();data=o.openstream([root,'TBkndTask','FixedData']).read()
  assert sha_bytes(props)==summary['props_sha256'] and sha_bytes(meta)==summary['fixed_meta_sha256'] and sha_bytes(data)==summary['fixed_data_sha256']
  n=u16(props,12);at=16;maps={}
  for _ in range(n):
   size,key,_=struct.unpack_from('<III',props,at);at+=12
   assert size>0 and at+size<=len(props)
   if key in (131092,50331668):maps[key]=(at,props[at:at+size])
   at+=size+(size&1)
  map_at,m=maps[131092];assert map_at==summary['field_map_props_offset'] and sha_bytes(m)==summary['field_map_sha256']
  if 50331668 in maps:assert sha_bytes(maps[50331668][1])==summary['secondary_field_map_sha256']
  total_declared=any(i32(b,j+12)==188743702 for _,b in maps.values() for j in range(0,len(b),28))
  assert (summary['total_slack_map_status']=='NOT_DECLARED_IN_CAPTURED_TASK_MAPS')==(not total_declared)
  count=0
  for uid,r in rows.items():
   mp=r['fixed_meta_offset'];start=r['fixed_data_start'];end=r['fixed_data_end']
   assert i32(meta,mp+4)==start and not i32(meta,mp)&2
   for x in [r['native_uid'],r['native_id'],*r['fields'].values()]:
    if x is None:continue
    v=x['field_map'];off=x['offset'];width=x['size_bytes'];j=v['map_offset']
    assert m[j:j+28].hex()==v['map_record_hex']
    assert i32(m,j+12)==v['field_id'] and u16(m,j+4)==v['data_offset'] and u16(m,j+22)==width
    assert start+v['data_offset']==off and off+width<=end
    assert data[off:off+width].hex()==x['bytes_hex'] and int.from_bytes(data[off:off+width],'little',signed=width==4)==x['value']
    count+=1
 return count,total_declared
def score(corpus,work,oracle):
 out=[]
 for op in json.loads((work/'operation-results.json').read_text()):
  stem=Path(op['file']).stem;src=corpus/op['file'];spec=oracle.get(stem,oracle.get('task-links') if stem=='task-links-modern-variant' else None)
  assert sha(src)==op['expected_sha256'] and op['archive_exact'] and op['independent_restore_exact']
  if spec and stem!='task-links-modern-variant':assert sha(src)==spec['source_sha256']
  root=next(x for x in work.glob('project_'+op['expected_sha256'][:12]+'_mpp_*') if not x.name.endswith('__original'))
  db=next(root.rglob('*.sqlite3'));c=sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True)
  assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
  info=json.loads(c.execute('select diagnostics_json from extraction_runs').fetchone()[0]);assert sha(db.parent/info['mpp_cached_observations_archive_relpath'])==info['mpp_cached_observations_sha256']
  assert info['mpp_native_fixed_status']=='REVIEW_ONLY',info.get('coverage_holds')
  rows={u:json.loads(j) for u,j in c.execute("select source_uid,raw_json from mspdi_records where record_kind='mpp_native_fixed_field'")}
  converted={u:json.loads(j) for u,j in c.execute("select source_uid,raw_json from mspdi_records where record_kind='task'")}
  c.close()
  summary=info['mpp_native_fixed_summary'];assert len(rows)==info['mpp_native_fixed_count']
  byte_count,total_declared=source_verify(src,summary,rows)
  result={'source':stem,'operation':op,'native_record_count':len(rows),'raw_source_byte_observations_verified':byte_count,'total_slack_declared':total_declared,'source_stream_receipt':summary,'can_govern_schedule':False}
  if spec:
   ref=spec['tasks'];result['publisher_reference_sha256']=spec['reference_sha256'];result['expected_task_ids']=len(ref)
   result['identity_matches']=sum(u in rows and rows[u]['id']==int(t['ID']) for u,t in ref.items())
   result['fields']={}
   for key,tag in FIELDS.items():
    expected={u:int(t[tag]) for u,t in ref.items() if t[tag] not in (None,'')}
    emitted={u:x['fields'][key]['value'] for u,x in rows.items() if u!='0' and x['fields'][key] is not None}
    result['fields'][key]=metric(expected,emitted)
   expected={u:int(t['TotalSlack']) for u,t in ref.items() if t['TotalSlack'] not in (None,'')}
   observed={u:t['total_slack_tenths_minute'] for u,t in converted.items() if u!='0' and t.get('total_slack_tenths_minute') is not None}
   result['writer_total_slack_comparison_not_native']=metric(expected,observed)
   result['code_distribution']=dict(collections.Counter(x['fields']['actual_duration_units_code']['value'] for u,x in rows.items() if u!='0' and x['fields']['actual_duration_units_code'] is not None))
  out.append(result)
 return out
def main():
 p=argparse.ArgumentParser();p.add_argument('--corpus',type=Path,required=True);p.add_argument('--work',type=Path,required=True);p.add_argument('--oracle',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 data=score(a.corpus,a.work,json.loads(a.oracle.read_text()));a.output.write_text(json.dumps({'frozen_oracle_sha256':sha(a.oracle),'results':data},indent=2,ensure_ascii=False)+'\n')
 for r in data:
  print(r['source'],r['native_record_count'],r['raw_source_byte_observations_verified'],[(n,v['correct'],v['expected']) for n,v in r.get('fields',{}).items()],r.get('writer_total_slack_comparison_not_native',{}).get('correct'))
if __name__=='__main__':main()
