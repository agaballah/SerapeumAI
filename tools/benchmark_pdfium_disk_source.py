"""Independent PDF paint-operator inventory on restored PDFium raw chunks.

Use the exact public drawing, count original PDF path paint operators without
PDFium, then verify stored source-version manifests and chunk digests. This is
raw path-occurrence coverage, not calibrated geometry or engineering QTO.
"""
import argparse,collections,hashlib,json,sqlite3,sys
from pathlib import Path
from types import SimpleNamespace
from pypdf import PdfReader
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.application.services.pdfium_raw_vector_review import read_page
SHA="663e68922ae8d9566ade72a5e5acfa8609e809267ebbdf6f71b7735174df5ff2"
PAINT=(b"S",b"s",b"f",b"F",b"f*",b"B",b"B*",b"b",b"b*")
def main():
 p=argparse.ArgumentParser();p.add_argument('--corpus',type=Path,required=True);p.add_argument('--work',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 source=a.corpus/'Std601.pdf'
 assert hashlib.sha256(source.read_bytes()).hexdigest()==SHA
 op=json.loads((a.work/'operation-results.json').read_text())[0]
 assert op['expected_sha256']==SHA and op['archive_exact'] and op['independent_restore_exact']
 assert op['observations']['pdf_page_backend']=='pdfium' and op['observations']['raw_vector_storage_mode']=='BOUNDED_DISK_STAGING'
 proj=next(x for x in a.work.glob('project_*_pdf_*') if not x.name.endswith('__original'))
 dbpath=next(proj.rglob('*.sqlite3'));c=sqlite3.connect(dbpath);c.row_factory=sqlite3.Row
 db=SimpleNamespace(execute=c.execute,root_dir=str(dbpath.parent),project_id=proj.name)
 reader=PdfReader(source);rows=[]
 for n,page in enumerate(reader.pages,1):
  counts=collections.Counter(k for _,k in page.get_contents().operations)
  assert counts[b'Do']==0,"This fixed denominator expects no nested XObject paints"
  expected=sum(counts[x] for x in PAINT)
  value=read_page(db,SHA,n)
  assert value['status']=='RAW_VECTOR_CAPTURED',value
  m=value['manifest'];rows.append({'page':n,'expected_paint_occurrences':expected,'restored_path_occurrences':m['counts']['paths'],'exact_count_match':expected==m['counts']['paths'],'stored_source_chunk_bytes':m['bytes'],'chunks':m['chunks'],'chunk_set_sha256':m['chunk_set_sha256']})
 c.close()
 result={'scope':'Original PDF paint operators independently counted by pypdf, compared to PDFium path occurrence count; all archived/restored source manifests verified; no path coordinate or engineering interpretation certification.','file':source.name,'source_sha256':SHA,'page_count':len(rows),'pages_exact_count':sum(x['exact_count_match'] for x in rows),'expected_path_occurrences':sum(x['expected_paint_occurrences'] for x in rows),'restored_path_occurrences':sum(x['restored_path_occurrences'] for x in rows),'total_source_chunk_bytes':sum(x['stored_source_chunk_bytes'] for x in rows),'pages':rows}
 a.output.write_text(json.dumps(result,indent=2)+'\n')
 assert result['page_count']==16 and result['pages_exact_count']==16
if __name__=='__main__':main()
