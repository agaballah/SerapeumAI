import json,hashlib,sys
from pathlib import Path
from src.infra.adapters.pdfium_page_reader import PdfiumDocument
from src.engine.extractors.pdfium_vector_evidence import capture_page,MAX_PAGE_BYTES
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
from src.application.services.pdfium_path_coordinates import project_verified_page
from src.application.services.pdfium_dimension_relationships import discover_dimension_relationships
from tools.benchmark_pdf_dimension_relationships import score_relationships
base=Path('benchmark/manifests');root=Path(sys.argv[1]).resolve()
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
a=json.loads((base/'GENERAL_PDF_DIMENSION_RELATIONSHIPS_EV226_RESULT.json').read_text());b=json.loads((base/'GENERAL_PDF_DIMENSION_RELATIONSHIPS_EV230_RESULT.json').read_text());c=json.loads((base/'GENERAL_PDF_DIMENSION_RELATIONSHIPS_EV241_RESULT.json').read_text())
specs=[]
for v in a['fhwa']['pages']:
 n=v['original_page'];spec=a['fhwa_p16_oracle_correction'] if n==16 else {'source_sha256':a['fhwa']['source_slice_provenance']['original_source_sha256'],'page':n,'display_to_pdf_points':.8,'anchors':[q['expected'] for q in v['checks']]}
 specs.append(('fhwa.pdf',n,spec))
specs.append(('cook.pdf',27,a['cook_architectural']['predeclared_oracle']))
for x in b['pages']:specs.append(('farmhouse.pdf',x['original_page'],x['oracle']))
for x in c['pages']:specs.append(('cambridge.pdf',x['original_page'],x['oracle']))
out=[]
for filename,n,spec in specs:
 p=root/filename;digest=sha(p);assert digest==spec['source_sha256'],(filename,digest)
 doc=PdfiumDocument(p);page=doc[n-1]
 try:
  m,records,_=capture_page(page,digest,n,'direct-regression',0,MAX_PAGE_BYTES)
 finally:page.close();doc.close()
 assert m['status']=='RAW_VECTOR_CAPTURED',m
 geo=project_verified_page({'status':m['status'],'manifest':m,'chunks':[q['data']['raw'] for q in records]});written=read_pdfium_written_page(p,digest,n)
 result=discover_dimension_relationships(geo,written);score=score_relationships(result,spec)
 compact={k:v for k,v in score.items() if k not in ['checks','unscored_emitted','held_all']}
 out.append(dict(file=filename,page=n,sha256=digest,**compact,misses=[x for x in score['checks'] if not x['matched']]))
 print(filename,n,score['correct'],score['expected'],score['scoped_precision_pct'],flush=True)
(root/'regress.json').write_text(json.dumps(out,indent=2))
