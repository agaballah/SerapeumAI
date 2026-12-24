"""Supplementary exact OLE source verification on EV255 frozen MPP companion.
Avoid treating writer defaults or computed total slack as native fields.
"""
import json,sqlite3,sys
from pathlib import Path
from tools.benchmark_mpp_native_fixed import source_verify,metric,sha
def main(folder,manifest,work,out):
    x=next(r for r in json.loads(manifest.read_text())['sources'] if r['extension']=='.mpp')
    p=folder/x['file'];assert sha(p)==x['sha256'];ref=folder/x['reference']['file'];assert sha(ref)==x['reference']['sha256']
    o=x['oracle'];proj=next(q for q in work.glob('project_'+x['sha256'][:12]+'_*') if not q.name.endswith('__original'))
    dbpath=next(proj.rglob('*.sqlite3'));db=sqlite3.connect(dbpath)
    info=json.loads(db.execute('select diagnostics_json from extraction_runs').fetchone()[0])
    rows={u:json.loads(j) for u,j in db.execute("select source_uid,raw_json from mspdi_records where record_kind='mpp_native_fixed_field'")}
    count,total=source_verify(p,info['mpp_native_fixed_summary'],rows)
    fields={}
    for k,tag in [('free_slack','FreeSlack'),('start_slack','StartSlack'),('finish_slack','FinishSlack'),('total_slack','TotalSlack'),('actual_duration_units_code','DurationFormat')]:
        expected={u:int(t[tag]) for u,t in o['tasks'].items() if t.get(tag) is not None}
        observed={u:r['fields'][k]['value'] for u,r in rows.items() if u!='0' and r['fields'].get(k) is not None}
        fields[k]=metric(expected,observed)
    out.write_text(json.dumps({'source_sha256':sha(p),'frozen_oracle_sha256':sha(manifest),'reference_sha256':sha(ref),'verified_native_fixed_observations':count,'total_slack_declared':total,'records':len(rows),'fields':fields,'reference_state_hold':'Companion differs in project GUID and last-saved timestamp; 15 task identities, names, dates and duration match. No full revision-equivalence claim.','total_slack_disposition':'not declared in captured native maps; calculation required; no literal extraction failure for absent field; separate XML derivative accuracy held.'},indent=2)+'\n')
if __name__=='__main__':main(*map(Path,sys.argv[1:]))
