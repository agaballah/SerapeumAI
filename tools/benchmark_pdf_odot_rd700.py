"""Frozen ODOT diagnostic: original source mount, archive/restore and scoped relationship scoring. Download original RD700.pdf from the exact publisher URL in the expected manifest."""
import json,hashlib,sqlite3,sys,subprocess
from pathlib import Path
from types import SimpleNamespace
from tools.run_successor_operation import one
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page
from src.application.services.pdfium_dimension_relationships import attach_dimension_relationships
from tools.benchmark_pdf_dimension_relationships import score_relationships
r=Path(sys.argv[1]).resolve(); p=r/'RD700.pdf'; w=r/'mounted'; w.mkdir()
expected=Path(__file__).resolve().parents[1]/'benchmark/manifests/GENERAL_PDF_ODOT_RD700_EXPECTED.json'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
spec=json.loads((expected).read_text())
assert sha(p)==spec['source_sha256']
assert sha(expected)=='89f59f32c7f1283937ecb1ec915ede92863cc383142de69c100e856056d3a079'
op=one({'file':p.name,'bytes':p.stat().st_size,'sha256':sha(p)},r,w,'pdfium')
print(op,flush=True)
assert op['archive_exact'] and op['independent_restore_exact']
project=next(x for x in w.glob('project_*_'+p.stem) if not x.name.endswith('__original'))
dbpath=next(project.rglob('*.sqlite3'))
with sqlite3.connect(dbpath.resolve().as_uri()+'?mode=ro',uri=True) as c:
 c.row_factory=sqlite3.Row
 assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
 db=SimpleNamespace(execute=c.execute,root_dir=str(dbpath.parent),project_id=project.name)
 vid,rel=c.execute('select file_version_id,archive_relpath from file_versions').fetchone(); archive=project/'.serapeum'/rel
 assert sha(archive)==sha(p)
 data=attach_dimension_relationships(db,vid,1,read_pdfium_written_page(archive,sha(p),1))['source_dimension_relationships']
 assert data['status']=='SOURCE_RELATIONSHIPS_CAPTURED',data
 result=score_relationships(data,spec)
 print({k:v for k,v in result.items() if k not in ('checks','unscored_emitted','held_all')})
 for ch in result['checks']:
  print(ch['expected']['id'],ch['expected']['detail'],ch['matched'],ch['candidates'])
 result={'checkpoint':'EV249','status':'OPEN','source_commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),'oracle':spec,'oracle_sha256':sha(expected),'operation':op,'source_manifest_sha256':data['source_manifest_sha256'],'score':result,'note':'Frozen independent publisher diagnostic or regression retest. Scoped label-region precision only; unscored emitted candidates not assumed false or correct. Whole-sheet generalized accuracy not certified.'}
 (r/'receipt.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
