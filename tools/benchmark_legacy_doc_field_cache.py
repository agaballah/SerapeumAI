"""Verify source field bytes independently from olefile, and compare Apache POI
frozen saved-field oracle. Both are development-only, no production dependency.
"""
import argparse,hashlib,json,sqlite3,struct
from pathlib import Path
import olefile
from tools.benchmark_successor_legacy_office import token_counts,compare
STORY={"MAIN":"main","HEADER":"header","FOOTNOTES":"footnote","ENDNOTES":"endnote",
       "ANNOTATIONS":"comment","TEXTBOX":"textbox","HEADER_TEXTBOX":"header_textbox"}
def sha(b):return hashlib.sha256(b).hexdigest()
def verify_row(row,word,table,digest):
 assert row["source_sha256"]==digest and row["word_document_sha256"]==sha(word) and row["table_sha256"]==sha(table)
 for m in ("begin","separator","end"):
  v=row[m]
  if v is not None:
   assert table[v["plcfld_table_offset"]:v["plcfld_table_offset"]+2].hex()==v["fld_bytes_hex"]
 count=0
 for key in ("instruction_spans","cached_spans"):
  for sp in row[key]:
   b=word[sp["byte_offset"]:sp["byte_offset"]+sp["byte_count"]]
   assert b.hex()==sp["bytes_hex"]
   pcd=table[sp["pcd_table_offset"]:sp["pcd_table_offset"]+8]
   fc=struct.unpack_from("<I",pcd,2)[0]
   assert bool(fc&0x40000000)==(sp["encoding"]=="fc_compressed")
   count+=1
 return count
def score(root,work,oracle):
 out=[]
 for op in json.loads((work/"operation-results.json").read_text()):
  name=op["file"];source=root/name;digest=sha(source.read_bytes())
  assert op["expected_sha256"]==digest and op["archive_exact"] and op["independent_restore_exact"]
  p=next(x for x in work.glob("project_"+digest[:12]+"*") if not x.name.endswith("__original"))
  db=next(p.rglob("*.sqlite3"));c=sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)
  assert c.execute("pragma integrity_check").fetchone()[0]=="ok" and not c.execute("pragma foreign_key_check").fetchall()
  info=json.loads(c.execute("select diagnostics_json from extraction_runs").fetchone()[0]);rows=[json.loads(r[0]) for r in c.execute("select raw_json from native_reader_records where record_type='legacy_doc_field_cache'")]
  fields=oracle[name]
  assert not isinstance(fields,dict),fields
  exp={(STORY[r["part"]],r["begin"]):(r["type"],r["separator"],r["end"],r["instruction"],r["cached_display"]) for r in fields}
  obs={(r["story"],r["begin"]["story_cp"]):(r["field_type_code"],r["separator"]["story_cp"] if r["separator"] else None,r["end"]["story_cp"],r["instruction"],r["cached_display"]) for r in rows}
  correct=sum(obs[k]==v for k,v in exp.items() if k in obs)
  byte_count=0
  for r in rows:
   with olefile.OleFileIO(source) as o:
    word=o.openstream("WordDocument").read();table=o.openstream(r["table_stream"]).read()
   byte_count+=verify_row(r,word,table,digest)
  result={"file":name,"source_sha256":digest,"native_status":info.get("native_doc_field_status"),"expected":len(exp),"emitted":len(obs),"correct":correct,
          "recall_pct":100*correct/len(exp) if exp else None,"precision_pct":100*correct/len(obs) if obs else None,
          "missing":[list(k) for k in exp.keys()-obs.keys()],"unexpected":[list(k) for k in obs.keys()-exp.keys()],
          "wrong":[{"identity":k,"expected":exp[k],"observed":obs[k]} for k in exp.keys()&obs.keys() if obs[k]!=exp[k]],
          "source_byte_spans_verified":byte_count,"negative_clean":not exp and not obs and info.get("native_doc_field_status")=="NATIVE_DOC_FIELD_CACHE_REVIEW_ONLY",
          "native_cache_text_recovered_count":info.get("native_doc_field_text_recovered_count"),"field_receipts":rows,"operation":{**op,"holds":{"partial":op.get("holds",{}).get("partial"),"legacy_conversion_pending":op.get("holds",{}).get("legacy_conversion_pending")}}}
  if name=="InputOutputReference.doc":
   ref=(root/"input-ant.txt").read_text();actual="\n".join(r[0] or "" for r in c.execute("select text_content from pdf_pages order by page_no"))
   result["antiword_token_multiset"]=compare(token_counts(ref),token_counts(actual))
   result["converted_dynamic_fields"]=[v for m, in c.execute("select metadata_json from pdf_pages") for v in json.loads(m or "{}").get("converted_dynamic_field_observations",[])]
  c.close();out.append(result)
 return out
if __name__=="__main__":
 a=argparse.ArgumentParser()
 for key in ("corpus","oracle","engineering","poi","output"):a.add_argument("--"+key,type=Path,required=True)
 q=a.parse_args()
 oracle=json.loads(q.oracle.read_text());rows=score(q.corpus,q.engineering,oracle)+score(q.corpus,q.poi,oracle)
 q.output.write_text(json.dumps({"oracle_sha256":sha(q.oracle.read_bytes()),"results":rows},indent=2,ensure_ascii=False)+"\n")
 print([(r["file"],r["native_status"],r["expected"],r["emitted"],r["correct"],r["negative_clean"]) for r in rows]);print(rows[0]["antiword_token_multiset"])
