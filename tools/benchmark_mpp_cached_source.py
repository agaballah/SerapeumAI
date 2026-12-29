"""Measure actual restored MPXJ pre-writer cache separately from XML derivatives.
The cache is a reader observation, not proof of raw native-field provenance.
"""
import argparse,hashlib,json,sqlite3
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 p=argparse.ArgumentParser();p.add_argument('--corpus',type=Path,required=True);p.add_argument('--work',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 ns={'m':'http://schemas.microsoft.com/project'}
 manifest=json.loads((Path(__file__).resolve().parents[1]/'benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json').read_text(encoding="utf-8"))['artifacts']
 receipts={x['file']:x['sha256'] for x in manifest}
 results=[]
 for r in json.loads((a.work/'operation-results.json').read_text(encoding="utf-8")):
  if r['extension']!='.mpp':continue
  name=r['file'];src=a.corpus/name; ref=a.corpus/('task-links.xml' if name=='task-links-modern-variant.mpp' else Path(name).stem+'.xml')
  assert sha(src)==receipts[name] and sha(ref)==receipts[ref.name] and r['independent_restore_exact']
  q=next(q for q in a.work.glob('project_'+receipts[name][:12]+'_mpp_*') if not q.name.endswith('__original'))
  db=next(q.rglob('*.sqlite3')); c=sqlite3.connect(db)
  info=json.loads(c.execute('select diagnostics_json from extraction_runs order by rowid desc limit 1').fetchone()[0])
  assert sha(db.parent/info['mpp_cached_observations_archive_relpath'])==info['mpp_cached_observations_sha256']
  rows={uid:json.loads(j) for uid,j in c.execute("select source_uid,raw_json from mspdi_records where record_kind='mpp_cached_field'")}
  c.close()
  root=ET.parse(ref).getroot()
  refrows={t.findtext('m:UID',namespaces=ns):t for t in root.findall('m:Tasks/m:Task',ns) if t.findtext('m:UID',namespaces=ns)!='0'}
  metric={}
  for field,xmlfield in [('total_slack','TotalSlack'),('free_slack','FreeSlack'),('start_slack','StartSlack'),('finish_slack','FinishSlack')]:
   expected={uid:Decimal(t.findtext('m:'+xmlfield,namespaces=ns)) for uid,t in refrows.items() if t.findtext('m:'+xmlfield,namespaces=ns) not in (None,'')}
   observed={}
   for uid,t in rows.items():
    if uid=='0':continue
    v=t['fields'][field]
    if v is None:continue
    units=v['units']; factor={'MINUTES':1,'HOURS':60,'DAYS':t['minutes_per_day'],'WEEKS':t['minutes_per_week']}.get(units)
    if factor is None:continue
    observed[uid]=Decimal(str(v['value']))*Decimal(factor)*10
   metric[field]={'expected':len(expected),'observed':len(observed),'matching':sum(observed[x]==expected[x] for x in observed.keys()&expected.keys()),'unknown':len(expected.keys()-observed.keys())}
  null_formats=sum(t.findtext('m:DurationFormat',namespaces=ns) in ('21','53',None,'') for t in refrows.values())
  results.append({'file':name,'source_sha256':receipts[name],'reference':ref.name,'reference_sha256':receipts[ref.name],
                  'cache_record_count':len(rows),'cache_archive_sha256':info['mpp_cached_observations_sha256'],
                  'slack_fields':metric,'companion_duration_format_null_count':null_formats,
                  'companion_duration_format_task_count':len(refrows),
                  'cached_duration_observations':sum(bool(t['fields']['duration']) for uid,t in rows.items() if uid!='0'),
                  'scope':'MSPDI companion explicit numeric slack versus MPXJ pre-writer cached reader values converted using recorded project default minutes/day/week; not source certification or CPM.'})
 assert len(results)==4
 a.output.write_text(json.dumps({'scope':'Pinned MPXJ pre-writer cache; restored sidecar hashes verified. Explicit zero cache values retained. Current MPXJ total slack not stored in cache, do not promote computed getter. Original companion DurationFormat 53 is null per Microsoft specification; writer display choices are not original format equality.','results':results},indent=2)+'\n',encoding='utf-8')
if __name__=='__main__':main()
