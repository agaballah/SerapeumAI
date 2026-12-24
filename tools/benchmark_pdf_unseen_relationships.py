"""Mount an exact frozen independent PDF and score its native dimension relationships."""
import json,hashlib,sqlite3,sys
from pathlib import Path
from types import SimpleNamespace
from tools.run_successor_operation import one
from src.engine.extractors.pdf_written_observation import read_pdfium_written_page,Hold
from src.application.services.pdfium_dimension_relationships import attach_dimension_relationships
from tools.benchmark_pdf_dimension_relationships import score_relationships
r=Path(sys.argv[1]).resolve();p=r/sys.argv[2];oracle=Path(sys.argv[3]).resolve();w=r/'mounted';w.mkdir();sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
spec=json.loads((oracle).read_text()); assert sha(p)==spec['source_sha256']
op=one({'file':p.name,'bytes':p.stat().st_size,'sha256':sha(p)},r,w,'pdfium');print(op,flush=True)
assert op['archive_exact'] and op['independent_restore_exact']
project=next(x for x in w.glob('project_*_'+p.stem) if not x.name.endswith('__original'));dbpath=next(project.rglob('*.sqlite3'))
with sqlite3.connect(dbpath.resolve().as_uri()+'?mode=ro',uri=True) as c:
 c.row_factory=sqlite3.Row
 assert c.execute('pragma integrity_check').fetchone()[0]=='ok' and not c.execute('pragma foreign_key_check').fetchall()
 db=SimpleNamespace(execute=c.execute,root_dir=str(dbpath.parent),project_id=project.name)
 vid,rel=c.execute('select file_version_id,archive_relpath from file_versions').fetchone();archive=project/'.serapeum'/rel;assert sha(archive)==sha(p)
 try:
  written=read_pdfium_written_page(archive,sha(p),1)
  data=attach_dimension_relationships(db,vid,1,written)['source_dimension_relationships']
  score=score_relationships(data,spec)
  result={'status':data['status'],'score':score,'native_candidate_count':len(written['candidates']),'native_candidates':written['candidates']}
 except Hold as exc:
  result={'status':'HOLD','reason':str(exc),'score':{'expected':len(spec['anchors']),'correct':0,'recall_pct':0,'emitted_in_regions':0,'scoped_precision_pct':None,'emitted_all':0,'missing':len(spec['anchors']),'held_scope':len(spec['anchors'])}}
 print(result['status'],result['score'].get('correct'),result['score'].get('expected'),result.get('reason'),flush=True)
 (r/'receipt.json').write_text(json.dumps({'oracle':spec,'oracle_sha256':sha(oracle),'operation':op,**result},indent=2,ensure_ascii=False)+'\n')
