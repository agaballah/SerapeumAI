"""Independent Apache POI original-story and byte-span validation.

Use frozen POI TSV generated before application intake. Invalid source boundaries
are holds, not silently clipped. Dynamic controls are never ordinary text.
"""
import base64,hashlib,json,sqlite3,sys
from pathlib import Path
import olefile
from tools.run_successor_operation import one

root=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();out.mkdir()
commit="fbc525241500155221aab68dbf33749f6874372c"
sources={
 "POI-HeaderFooterUnicode.doc":"1b517f6a2e08e4584351708a950ea1234bed7b50",
 "POI-header_footer_replace.doc":"029ccb56f29eba5236d63234edeb6370a5baf9cd",
 "POI-HeaderFooterProblematic.doc":"a4d9d303d2ae59d1b5bdd470f520956673abbd0c",
 "POI-Bug53453Section.doc":"23275b6d878fac7d28f6fc631b2595778b240646",
 "POI-HeaderWithMacros.doc":"934970f58b3d0d2de6caa560b182f2879acb4d3c",
 "InputOutputReference.doc":None,
}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
norm=lambda s:" ".join(s.split())
old=json.loads(Path("benchmark/manifests/NEW_CORPUS_LEGACY_EV255_EXPECTED.json").read_text())["sources"][0]["oracle_rows"]
expected=[]
for name,blob in sources.items():
 p=root/name;raw=p.read_bytes()
 if blob:assert hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()==blob
 else:assert sha(p)=="73bf09e56b312e13d4f88207f952ba2d87b2f56d78dd9615f32f180ada2aac45"
 tsv=p.with_suffix(".tsv");log=p.with_suffix(".java.log")
 oracle_hold="Exception in thread" in log.read_text()
 rows=[]
 for line in tsv.read_text().splitlines():
  fields=line.split("\t")
  if len(fields)!=5:continue
  kind,i,a,b,encoded=fields
  if kind=="header_story":
   s=base64.b64decode(encoded).decode()
   rows.append({"story_index":int(i),"story_cp_start":int(a),"story_cp_end":int(b),"raw_with_guard":s})
 expected.append({"file":name,"source_sha256":sha(p),"bytes":len(raw),"git_blob":blob,
  "source_url":"https://raw.githubusercontent.com/apache/poi/"+commit+"/test-data/document/"+name.removeprefix("POI-") if blob else "https://raw.githubusercontent.com/NatLabRockies/OpenStudio/5ef5f6027c087d0237874555255f0113b015d937/developer/doc/InputOutputReference.doc",
  "oracle_tsv_sha256":sha(tsv),"oracle_story_hold":oracle_hold,"source_stories":rows if not oracle_hold else [],
  "partial_oracle_rows_discarded":len(rows) if oracle_hold else 0})
(out/"expected.json").write_text(json.dumps({"oracle":"Apache POI 5.5.1 independently decoded header range and original PLC slots; no printed-page assignment.","sources":expected},ensure_ascii=False,indent=2)+"\n")
work=out/"mounted";work.mkdir();results=[]
for s in expected:
 p=root/s["file"];op=one({"file":p.name,"sha256":s["source_sha256"],"bytes":s["bytes"]},root,work,"pdfium")
 assert op["archive_exact"] and op["independent_restore_exact"],op
 project=next(d for d in work.glob("project_"+s["source_sha256"][:12]+"_*") if not d.name.endswith("__original"))
 with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as db:
  assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
  records=[json.loads(raw) for raw, in db.execute("select raw_json from native_reader_records where record_type='legacy_doc_header_story' order by ordinal")]
  pages=[(t,json.loads(m)) for t,m in db.execute("select text_content,metadata_json from pdf_pages order by page_no")]
  meta=json.loads(db.execute("select diagnostics_json from extraction_runs order by rowid desc limit 1").fetchone()[0])
  fields=[json.loads(raw) for raw, in db.execute("select raw_json from native_reader_records where record_type='legacy_doc_field_cache' order by ordinal")]
 observed={r["story_index"]:r for r in records}
 oracle=s["source_stories"]
 checks=[]
 bytes_verified=0
 with olefile.OleFileIO(str(p)) as ole:
  for e in oracle:
   r=observed.get(e["story_index"])
   if not r:
    checks.append(False);continue
   raw=e["raw_with_guard"]
   expected_content=raw[:-1] if raw.endswith("\r") else raw
   checks.append(r["story_cp_start"]==e["story_cp_start"] and r["story_cp_end"]==e["story_cp_end"] and r["raw_content"]==expected_content and r["guard_paragraph_present"]==bool(raw))
   table=ole.openstream(r["table_stream"]).read();off=r["plcfhdd_table_offset"]
   assert table[off:off+8].hex()==r["plcfhdd_boundary_bytes_hex"]
   for span in r["source_spans"]:
    blob=ole.openstream(span["stream"]).read()
    off,n=span["byte_offset"],span["byte_count"]
    assert blob[off:off+n].hex()==span["bytes_hex"]
    bytes_verified+=1
   assert r["source_sha256"]==s["source_sha256"] and not r["can_govern_project_fact"]
 if s["oracle_story_hold"]:
  assert not records and meta.get("native_doc_header_story_status")=="HOLD"
 else:
  assert all(checks) and len(records)==len(oracle),(p.name,checks,len(records),len(oracle))
 textrows=[(t,m) for t,m in pages if m.get("location_kind")=="native_doc_header_story"]
 assert all(m["evidence_quality"]=="NATIVE_DOC_HEADER_STORY_REVIEW_ONLY" and not m["can_govern_project_fact"] for t,m in textrows)
 old_recall=None
 if p.name=="POI-HeaderFooterUnicode.doc":
  alltext=norm(" ".join(t or "" for t,m in pages))
  old_recall={"expected":len(old),"matched":sum(norm(r["source_text"]) in alltext for r in old)}
  assert old_recall["matched"]==len(old)
 results.append({"file":p.name,"operation":op,"story_status":meta.get("native_doc_header_story_status"),
  "expected_story_slots":None if s["oracle_story_hold"] else len(oracle),
  "matched_story_slots":None if s["oracle_story_hold"] else sum(checks),"emitted_story_slots":len(records),
  "source_byte_spans_verified":bytes_verified,"literal_header_footer_records":len(textrows),
  "control_field_story_holds":sum(not r["simple_literal"] for r in records if r["section_ordinal"] is not None),
  "original_date_field_cache_count":len(fields),"original_ev255_text_recall":old_recall})
 (out/"result.json").write_text(json.dumps({"oracle_sha256":sha(out/"expected.json"),"results":results},indent=2,ensure_ascii=False)+"\n")
 print(p.name,results[-1]["story_status"],results[-1]["matched_story_slots"],"text",len(textrows),"dates",len(fields),flush=True)
