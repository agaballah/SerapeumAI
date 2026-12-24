"""Mount exact Cambridge pages and compare native split-tick associations against frozen visual oracles. The work directory contains the source PDF, prior direct relationship JSON and independent oracle JSON; see EV241 receipt."""
import json,hashlib,sqlite3,sys
from pathlib import Path
from types import SimpleNamespace
from pypdf import PdfReader,PdfWriter
from src.infra.adapters.pdfium_page_reader import PdfiumDocument
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
from src.application.services.pdfium_dimension_relationships import attach_dimension_relationships
from tools.run_successor_operation import one
from tools.benchmark_pdf_dimension_relationships import score_relationships
r=Path(sys.argv[1]).resolve();p=r/'cambridge.pdf';q=r/'cambridge-p10-11.pdf';work=r/'mounted-ev241';work.mkdir()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
reader=PdfReader(p)
with PdfWriter() as w:
 for i in (9,10):w.add_page(reader.pages[i])
 w.write(q)
d=PdfiumDocument(p);d2=PdfiumDocument(q);read2=PdfReader(q);checks=[]
def pixels(page):
 rgb=page.get_pixmap(dpi=90).image
 return (rgb.size,hashlib.sha256(rgb.tobytes()).hexdigest())
for i,j in ((9,0),(10,1)):
 a,b=d[i],d2[j];pix=pixels(a);assert pix==pixels(b)
 assert reader.pages[i].get_contents().get_data()==read2.pages[j].get_contents().get_data()
 assert list(reader.pages[i].cropbox)==list(read2.pages[j].cropbox) and reader.pages[i].rotation==read2.pages[j].rotation
 checks.append({'original_page':i+1,'derivative_page':j+1,'pixel_sha':pix[1],'size':pix[0],'content_sha':hashlib.sha256(reader.pages[i].get_contents().get_data()).hexdigest()})
 a.close();b.close()
d.close();d2.close()
op=one({'file':q.name,'bytes':q.stat().st_size,'sha256':sha(q)},r,work,'pdfium');print(op['operation'],op.get('independent_restore_exact'),flush=True)
assert op['archive_exact'] and op['independent_restore_exact']
project=next(x for x in work.glob('project_*_'+q.stem) if not x.name.endswith('__original'))
dbpath=next(project.rglob('*.sqlite3'))
with sqlite3.connect(dbpath.resolve().as_uri()+'?mode=ro',uri=True) as c:
 c.row_factory=sqlite3.Row
 assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
 db=SimpleNamespace(execute=c.execute,root_dir=str(dbpath.parent),project_id=project.name)
 vid,rel=c.execute('select file_version_id,archive_relpath from file_versions').fetchone();archive=project/'.serapeum'/rel;assert sha(archive)==sha(q)
 results=[]
 for check in checks:
  old,new=check['original_page'],check['derivative_page']
  spec=json.loads((r/('cambridge-p10-oracle.json' if old==10 else 'cambridge-oracle.json')).read_text())
  direct=json.loads((r/('p10-result.json' if old==10 else 'result1.json')).read_text())
  written=read_pdfium_written_page(archive,sha(q),new)
  data=attach_dimension_relationships(db,vid,new,written)['source_dimension_relationships']
  assert data['status']=='SOURCE_RELATIONSHIPS_CAPTURED' and data['relationships']==direct['relationships']
  result=score_relationships(data,spec);print(old,result['correct'],result['expected'],result['scoped_precision_pct'],flush=True)
  results.append({**check,"oracle":spec,"oracle_sha256":sha(r/('cambridge-p10-oracle.json' if old==10 else 'cambridge-oracle.json')),"source_manifest_sha256":data['source_manifest_sha256'],"original_direct_relationship_parity":True,**result})
out={"checkpoint":"EV241","status":"OPEN","scope":"Native source dimension relationship candidates, no calibrated measurement or engineering quantity authority. Cambridge A101 11/11 development; A100 previously unseen whole five-label same-document holdout 5/5. Regression selected 106/106 across FHWA/Cook/Farmhouse. Scoped precision only.",
"root_cause":"Architectural CAD painted thin solid shaft with short overshoot and two separately stroked thick oblique halves at each crossing, not filled arrow or bar. Existing oblique tick detection was used only for filled-bar geometry. Link consecutive actual observed crossings on same thin stroke and require same-width perpendicular source extensions plus a unique nearby native label, correct for overshoot. Exact effective width computed only for uniform orthogonal object transform; no color or literal inference. Preserve all source path occurrences, not a reconstructed design entity.",
"operation":op,"original_sha256":sha(p),"derivative_sha256":sha(q),"pages":results,"prior_regression":json.loads((r/'regression.json').read_text()),
"remaining":"No general vector PDF certification or quantities; A101 one unscored extra, broader holdouts and non-axis/annotation variants remain open."}
(r/'receipt.json').write_text(json.dumps(out,ensure_ascii=False,indent=2))
