"""Independent printed label/dimension anchors from matching publisher DGN/PDF.
Cross-format selected text recall is not a native geometry or QTO accuracy score.
"""
import argparse,hashlib,json,re,sqlite3,subprocess
from pathlib import Path
ANCHORS=[
 ('joint_transverse','Transverse contraction joint'),('joint_longitudinal','Longitudinal joint'),
 ('tie_bar','Tie bar'),('dowel_bar','Dowel bar'),('plan','PLAN'),('profile','PROFILE'),
 ('reinforced','REINFORCED MINOR CONCRETE PAVEMENT'),('plain','PLAIN MINOR CONCRETE PAVEMENT'),
 ('see_note','See Note 2'),('scale','NO SCALE'),('joint_spacing','JOINT SPACING'),
 ('note_imperial','See Standard 501-2 for joint and joint sealing details.'),
 ('note_metric','See Standard M501-2 for joint and joint sealing details.'),
 ('lap_imperial','less than 15 inches.'),('lap_metric','less than 380 mm.'),
 ('imperial_thickness','6 ≤ T <12'),('metric_thickness','150 ≤ T < 300'),
 ('clear_imperial','2" clear'),('nominal_12_inches','12"'),('nominal_2_feet','2\'-0"'),
 ('metric_clear','51 clear'),('nominal_305_mm','305'),('nominal_610_mm','610')]
def norm(s):return ' '.join(s.casefold().split())
def main():
 p=argparse.ArgumentParser();p.add_argument('--corpus',type=Path,required=True);p.add_argument('--work',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 dgn=a.corpus/'Std501-1.dgn';pdf=a.corpus/'Std501-1.pdf'
 def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
 assert sha(dgn)=='45fb1dd2aa878354776a3eb9e892c4f4352e095dd2c64242e15b0189cd1462b9'
 assert sha(pdf)=='10bff2699c4d2c6f717dba629e19b359044ee3479b51d7898f15365ab5f4365e'
 printed=subprocess.run(['pdftotext','-layout',str(pdf),'-'],check=True,capture_output=True,text=True,encoding='utf-8').stdout
 # Do not use substring numeric matches: split printed layout columns first.
 columns=[norm(x) for line in printed.splitlines() for x in re.split(r'\s{2,}',line) if x.strip()]
 q=next(q for q in a.work.glob('project_*_dgn_*') if not q.name.endswith('__original'))
 c=sqlite3.connect(next(q.rglob('*.sqlite3')))
 rows=[(i,json.loads(raw)) for i,raw in c.execute("select native_or_derivative_id,raw_json from native_reader_records where record_type='dgn_native_entity'")]
 models=c.execute("select count(*) from native_reader_records where record_type='dgn_native_model'").fetchone()[0]
 unknown=[json.loads(x[0]) for x in c.execute("select raw_json from native_reader_records where record_type='dgn_native_unknown'")]
 c.close()
 observed=[(i,norm(r['data']['text'])) for i,r in rows if r['data'].get('text') and r['data']['text'].strip()]
 matches=[]
 for name,label in ANCHORS:
  expected=norm(label)
  assert expected in columns or any(re.sub(r"^\d+\.\s+","",v)==expected for v in columns),(name,label)
  found=[i for i,v in observed if v==expected]
  matches.append({'id':name,'expected_printed_label':label,'native_entity_ids':found,'exact_native_text_match':bool(found)})
 count=sum(x['exact_native_text_match'] for x in matches)
 d={'scope':'Independent publisher PDF exact selected printed labels; DGN native reader raw entity preservation distinct from engineering accuracy. Missing printed dimension labels explicitly held.','dgn_sha256':sha(dgn),'pdf_sha256':sha(pdf),'native_entity_records':len(rows),'native_model_records':models,'unknown_raw_object_records':len(unknown),'unknown_type_counts':dict(__import__('collections').Counter(str(r['raw']['element_type']) for r in unknown)),'printed_labels_expected':len(matches),'exact_source_text_matches':count,'recall_pct':round(100*count/len(matches),2),'anchors':matches,'geometry_accuracy':None}
 a.output.write_text(json.dumps(d,indent=2)+'\n')
if __name__=='__main__':main()
