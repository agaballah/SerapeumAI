"""Independent original CFB stream and source-font reference oracle.

ezdgn supplies framing locators; olefile plus zlib re-open original stream
bytes independently and verify all source spans, not application output.
Pinned cadkit 0.5.8 supplies the independently documented field layout.
Font names do not establish glyph maps, rendered dimension values or geometry.
"""
import hashlib,json,sqlite3,struct,sys,zlib
from pathlib import Path
from collections import Counter
import olefile,ezdgn
from tools.run_successor_operation import one

root=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();out.mkdir()
sources={
 "RD701.dgn":("https://www.oregon.gov/ODOT/Engineering/202601/RD701.dgn","e773b1e1c168a6eb682e893c5c2d4853210db4fed0e348a906b631e9ba1f9c4f"),
 "RD702.dgn":("https://www.oregon.gov/ODOT/Engineering/202601/RD702.dgn","c895cb4f2d819db246be653e78b953611bc2e99a2a32393a124897d5cab73bc7"),
 "txdot-bb-afl-24.dgn":("https://raw.githubusercontent.com/flywave/go-dgn/main/dgn/testdata/txdot-bb-afl-24.dgn","8c25816f5c665ea0428747ed4f059e78837d54ecc86f21ce3cb09f99b4ed7dc0"),
 "safe-dimension.dgn":("https://support.safe.com/hc/en-us/article_attachments/25435870937741","c5b3eea567bc0f2b17d03f4c4275304f4779c7ba2d36a57e0b549c602cbe630a"),
}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def oracle(p):
 d=ezdgn.open_document(str(p));font={};bindings={};cache={}
 with olefile.OleFileIO(str(p)) as ole:
  def original(r):
   if r.stream_path not in cache:
    packed=ole.openstream(r.stream_path.strip("/").split("/")).read()
    # DGN named/graphical streams: 16-byte frame then zlib, independently
    # tested from the literal stream rather than reusing reader data.
    inflated=zlib.decompress(packed[16:])
    cache[r.stream_path]=inflated
   b=cache[r.stream_path][r.inflated_offset:r.inflated_offset+len(r.raw_bytes)]
   assert b==r.raw_bytes
   return b
  for page in d.raw.named_pages:
   for r in page.objects:
    if r.element_type!=95 or len(r.raw_bytes)<46:continue
    b=original(r)
    if int.from_bytes(b[12:16],"little")!=2:continue
    number=int.from_bytes(b[40:44],"little");n=int.from_bytes(b[44:46],"little")
    literal=b[46:46+n];assert len(literal)==n and n%2==0
    key=f"dgn_raw_named:{r.stream_path}:{r.inflated_offset}:{r.index}"
    font[key]={"font_number":number,"font_name":literal.decode("utf-16le").rstrip("\0"),
               "name_hex":literal.hex(),"raw_sha256":hashlib.sha256(b).hexdigest()}
  numbers={}
  for k,v in font.items():numbers.setdefault(v["font_number"],[]).append(k)
  for m in d.models:
   for e in m.elements:
    if not getattr(e.data,"text",None):continue
    r=e.raw;b=original(r);assert r.element_type==17
    number=int.from_bytes(b[104:108],"little")
    length=int.from_bytes(b[110:112],"little")
    off=0xca if m.metadata.dimension==3 else 0xaa
    literal=b[off:off+length]
    assert literal==e.data.text_bytes
    candidates=numbers.get(number,[])
    assert number==e.data.font_id
    key=f"{m.metadata.storage_path}:{r.index}"
    # For the actual escaped 8-bit records, independently find non-ASCII
    # byte values in the source payload, not the encoded marker prefix.
    encoding=e.data.encoding
    held=literal.startswith(b"\xff\xfe\x01\x00") and any(x>127 or (x<32 and x not in (9,10,13)) for x in literal[4:])
    bindings[key]={"font_number":number,"font_record_id":candidates[0] if len(candidates)==1 else None,
                   "font_name":font[candidates[0]]["font_name"] if len(candidates)==1 else None,
                   "literal_sha256":hashlib.sha256(literal).hexdigest(),"raw_sha256":hashlib.sha256(b).hexdigest(),
                   "escaped_non_ascii_hold":held}
 return font,bindings

frozen=[]
for file,(url,checksum) in sources.items():
 p=root/file;assert sha(p)==checksum
 fonts,bindings=oracle(p)
 frozen.append({"file":file,"source_url":url,"sha256":checksum,"bytes":p.stat().st_size,
                "font_entries":fonts,"text_bindings":bindings})
(out/"expected.json").write_text(json.dumps({"scope":"Source font table entries and native text font IDs, independent original CFB/zlib byte reread, pinned Cadkit layout; no glyph certification.","sources":frozen},ensure_ascii=False,indent=2)+"\n")
work=out/"mounted";work.mkdir();results=[]
for s in frozen:
 p=root/s["file"];assert sha(p)==s["sha256"]
 op=one(s,root,work,"pdfium");assert op["archive_exact"] and op["independent_restore_exact"],op
 project=next(q for q in work.glob("project_"+s["sha256"][:12]+"_*") if not q.name.endswith("__original"))
 with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as c:
  assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
  assert c.execute("select count(*) from facts").fetchone()[0]==0
  fonts={};texts={};holds=0;raw_count=0
  for key,kind,raw,source_sha in c.execute("select native_or_derivative_id,record_type,raw_json,derivative_sha256 from native_reader_records"):
   assert source_sha==s["sha256"]
   row=json.loads(raw);font=row.get("font_entry_source_observation");bind=row.get("source_font_binding")
   if font:
    assert font["status"]=="SOURCE_FONT_ENTRY_REVIEW_ONLY" and not font["can_govern_glyph_mapping"]
    e=s["font_entries"][key];b=bytes.fromhex(row["raw"]["raw_bytes"]["data"])
    assert hashlib.sha256(b).hexdigest()==e["raw_sha256"] and font["font_name"]==e["font_name"] and font["font_number"]==e["font_number"] and font["font_name_bytes_hex"]==e["name_hex"]
    fonts[key]=True
   if bind:
    e=s["text_bindings"][key];b=bytes.fromhex(row["raw"]["raw_bytes"]["data"])
    assert hashlib.sha256(b).hexdigest()==e["raw_sha256"] and bind["font_number"]==e["font_number"] and not bind["can_govern_glyph_mapping"]
    if e["font_record_id"]:
     assert bind["status"]=="SOURCE_FONT_BINDING_REVIEW_ONLY" and bind["font_record_id"]==e["font_record_id"] and bind["font_name"]==e["font_name"]
    else:assert bind["status"]=="SOURCE_FONT_BINDING_HELD"
    if e["escaped_non_ascii_hold"]:
     assert row["glyph_mapping_status"]=="LEGACY_NON_ASCII_FONT_MAPPING_UNVERIFIED";holds+=1
    texts[key]=True
   raw_count+=1
  assert set(fonts)==set(s["font_entries"]) and set(texts)==set(s["text_bindings"])
  assert all(e["font_record_id"] is None or e["font_record_id"] in fonts for e in s["text_bindings"].values())
 result={"file":p.name,"operation":op,"font_entries_exact":len(fonts),"font_bindings_exact":len(texts),"escaped_non_ascii_holds":holds,"all_raw_records":raw_count,"engineering_display_accuracy":None}
 results.append(result)
 (out/"result.json").write_text(json.dumps({"oracle_sha256":sha(out/"expected.json"),"results":results},indent=2)+"\n")
 print(p.name,len(fonts),len(texts),holds,flush=True)
