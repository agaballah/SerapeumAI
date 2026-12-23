"""Compare restored PDF widget field observations to independent MuPDF inventory.
MuPDF is a source-only test oracle, not added to the product distribution.
"""
import argparse,collections,hashlib,json,sqlite3,sys
from pathlib import Path
import fitz
ROOT=Path(__file__).resolve().parents[1]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 p=argparse.ArgumentParser();p.add_argument('--corpus',type=Path,required=True);p.add_argument('--work',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 md={x['file']:x['sha256'] for x in json.loads((ROOT/'benchmark/manifests/PUBLIC_CORPUS_ACQUISITIONS.json').read_text())['artifacts']}
 results=[]
 for op in json.loads((a.work/'operation-results.json').read_text()):
  name=op['file'];assert sha(a.corpus/name)==md[name] and op['archive_exact'] and op['independent_restore_exact']
  root=next(x for x in a.work.glob('project_'+md[name][:12]+'_pdf_*') if not x.name.endswith('__original'))
  c=sqlite3.connect(next(root.rglob('*.sqlite3')))
  pages={n:json.loads(s).get('pdf_widget_source_fields',[]) for n,s in c.execute('select page_no,metadata_json from pdf_pages')};c.close()
  obs=[];expected=0;miss=[]
  with fitz.open(a.corpus/name) as d:
   for i,page in enumerate(d,1):
    widgets=list(page.widgets() or []);expected+=len(widgets)
    for w in widgets:
     match=[r for r in pages[i] if r.get('qualified_field_name')==w.field_name and r.get('evidence_status')=='FORM_FIELD_REVIEW_ONLY']
     if len(match)!=1:
      miss.append({'page':i,'name':w.field_name,'reason':'source widget identity not unique'});continue
     r=match[0];rect=fitz.Rect(r['rectangle_pdf_user_points'])*page.transformation_matrix
     rect_match=all(abs(a-b)<0.001 for a,b in zip(rect,w.rect))
     ft={'Text':'/Tx','CheckBox':'/Btn','RadioButton':'/Btn','ComboBox':'/Ch','ListBox':'/Ch','Signature':'/Sig'}.get(w.field_type_string)
     obs.append({'page':i,'name':w.field_name,'name_match':True,'type_match':r['fields']['/FT'].get('value')==ft,'rectangle_match':rect_match,'source_explicit_value_present':r['fields']['/V']['present'],'independent_display_blank':w.field_value in ('',None)})
  results.append({'file':name,'source_sha256':md[name],'independent_widget_count':expected,'source_widget_count':sum(len(x) for x in pages.values()),'matching_names':len(obs),'matching_types':sum(x['type_match'] for x in obs),'matching_rectangles':sum(x['rectangle_match'] for x in obs),'explicit_value_count':sum(x['source_explicit_value_present'] for x in obs),'independent_display_blank_count':sum(x['independent_display_blank'] for x in obs),'holds':miss,'observations':obs})
 a.output.write_text(json.dumps({'scope':'Independent original PDF widget inventory versus restored PDFium extraction metadata; exact field name/type/rectangles, source literal value presence distinct from displayed blank, no appearance/JavaScript evaluation.','results':results},indent=2)+'\n')
 assert sum(x['independent_widget_count'] for x in results)==54
 assert all(x['independent_widget_count']==x['matching_names']==x['matching_types']==x['matching_rectangles'] for x in results)
if __name__=='__main__':main()
