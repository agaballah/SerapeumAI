"""Actual DWG reader and restore checks vs separately published DXF companions.

No original handle equivalence is assumed. Native GDAL CAD-line geometry
on the R2000 original is independently compared where supported.
"""
import hashlib,json,sqlite3,sys,re,os
from pathlib import Path
from collections import Counter
from tools.benchmark_new_native_corpus import cad_oracle,rounded
from tools.run_successor_operation import one

root=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();out.mkdir()
ac="https://raw.githubusercontent.com/DomCR/ACadSharp/7a10fa3516e88af79794a40c11a3e02b3eb7f549/samples/"
studio="https://raw.githubusercontent.com/haiha-ux/cad-sample-tests/150f4dce05a41a85d956189de8ded2cdd0d4a4d3/bai_b/CST-B-001_studio_plan."
sources={
 "ac1032":(ac+"sample_AC1032.dwg",ac+"sample_AC1032_ascii.dxf","4cfa790d6719acf3aad9818bacbd693ac3ab71b8","e4401ec6d62d940c11c9346a39a84887344797c9"),
 "studio-plan":(studio+"dwg",studio+"dxf","d0cb29d017b91d334554d4a44212059efc189b7a","1bff6656b27a6e79159457bf8a3f8b33652c2a14"),
 "ac1027":(ac+"sample_AC1027.dwg",ac+"sample_AC1027_ascii.dxf","9da27a51b0cbe743bf67b0f2ba61f1a4ea79d594","acf66fade8503d551b16242eea92a213c3d9ada4"),
 "ac1015":(ac+"sample_AC1015.dwg",ac+"sample_AC1015_ascii.dxf","24768ce675970ab1cf9ae4f3b84f6bf12b999c2e","47e909dec754db6fbd3f990af30672e7166a3c40"),
}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def canon(v):return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False)
def metric(e,a):
 a0=sum(a.values());e0=sum(e.values());m=sum((e&a).values())
 return {"expected":e0,"observed":a0,"matching":m,"recall_pct":100*m/e0 if e0 else None,"precision_pct":100*m/a0 if a0 else None}
def oracle(p):
 ei,ef,_,_=cad_oracle(p)
 raw=p.read_bytes()
 try:lines=raw.decode("utf-8-sig").splitlines()
 except UnicodeDecodeError:lines=raw.decode("cp1252").splitlines()
 # Context fix for embedded MTEXT objects and explicit paper viewports.
 records=[];section=None;cur=None;block=None
 for i in range(0,len(lines),2):
  k=int(lines[i]);v=lines[i+1]
  if k==0:
   if cur:
    if cur[0][1]=="BLOCK":block=next((v for c,v in cur if c==2),None)
    if cur[0][1]=="ENDBLK":block=None
    records.append((section,block,cur))
   cur=[(k,v.strip())]
   if v.strip()=="ENDSEC":section=None
  elif k==2 and cur and cur[0]==(0,"SECTION"):section=v.strip()
  elif cur:cur.append((k,v))
 for sec,block,t in records:
  typ=t[0][1];h=next((v.strip() for k,v in t if k==5),None)
  if typ=="VIEWPORT" and sec=="BLOCKS" and block and block.casefold().startswith("*paper_space") and h not in ei:
   ei[h]=(typ,next(v.strip().casefold() for k,v in t if k==8))
  if typ=="MTEXT" and sec=="ENTITIES" and (h,"height") in ef:
   end=next((j for j,(k,v) in enumerate(t) if k==101 and v.strip()=="Embedded Object"),None)
   if end is not None:
    vals=[float(v) for k,v in t[:end] if k==40]
    if len(vals)==1:ef[h,"height"]=round(vals[0],8)
 return ei,ef
def native_gdal(p):
 text=p.read_text();layer=None;kind=None;out=[]
 for line in text.splitlines():
  if line.startswith("Layer name: "):layer=line[12:].casefold()
  elif line.startswith("OGRFeature("):kind=None
  elif "cadgeom_type (String) = " in line:kind=line.split(" = ",1)[1]
  elif kind=="CADLine" and line.strip().startswith("LINESTRING Z ("):
   coords=line.strip().removeprefix("LINESTRING Z (").removesuffix(")")
   points=[[round(float(n),6) for n in point.split()] for point in coords.split(",")]
   assert len(points)==2;out.append((layer,sorted(points)))
 return out
def line_signature(v):
 a=[round(float(v["start_"+k]),6) for k in "xyz"];b=[round(float(v["end_"+k]),6) for k in "xyz"]
 return canon((str(v["layer"]).casefold(),sorted([a,b])))
frozen=[]
for stem,(url,refurl,blob,rblob) in sources.items():
 p=root/(stem+".dwg");ref=root/(stem+".dxf")
 for path,b in [(p,blob),(ref,rblob)]:
  raw=path.read_bytes();assert hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()==b
 ei,ef=oracle(ref)
 frozen.append({"file":p.name,"sha256":sha(p),"bytes":p.stat().st_size,"source_url":url,"source_git_blob":blob,
                "reference_url":refurl,"reference_sha256":sha(ref),"reference_git_blob":rblob,
                "source_companion_identity_rows":[[h,*v] for h,v in sorted(ei.items())],
                "source_companion_fields":[[h,k,v] for (h,k),v in sorted(ef.items())],
                "independent_gdal_native_line_signatures":native_gdal(root/"ac1015-ogr.txt") if stem=="ac1015" else None})
(out/"expected.json").write_text(json.dumps({"scope":"Published source companion DXF raw field multisets and independent native GDAL CAD lines on R2000 only. Native handle equivalence not assumed.","sources":frozen},indent=2)+"\n")
work=out/"mounted";work.mkdir();results=[]
for s in frozen:
 p=root/s["file"];ref=p.with_suffix(".dxf");ei,ef=oracle(ref)
 assert sha(p)==s["sha256"] and sha(ref)==s["reference_sha256"]
 op=one(s,root,work,"pdfium");assert op["archive_exact"] and op["independent_restore_exact"],op
 project=next(q for q in work.glob("project_"+s["sha256"][:12]+"_*") if not q.name.endswith("__original"))
 with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as c:
  assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
  assert c.execute("select count(*) from facts").fetchone()[0]==0
  meta=json.loads(c.execute("select diagnostics_json from extraction_runs order by rowid desc limit 1").fetchone()[0])
  records=[json.loads(raw) for raw, in c.execute("select raw_json from native_reader_records order by ordinal")]
  assert meta["native_reader_status"]=="DERIVATIVE_REVIEW_ONLY" and meta["reader_revision"]=="efa49d8054bc5de81ad7d025b8f2bba7351def23"
  assert meta["original_sha256"]==s["sha256"] and meta["identity_kind"]=="DERIVATIVE_HANDLE"
  derivative=project/".serapeum"/meta["derivative_archive_relpath"]
  assert sha(derivative)==meta["derivative_sha256"]
  assert all(x[0]==meta["derivative_sha256"] for x in c.execute("select derivative_sha256 from native_reader_records"))
 actual=[r for r in records if r.get("handle") and r.get("entity_type") and r.get("entity_type") not in ("VERTEX","SEQEND","ATTRIB") and r.get("layout")!="summary"]
 expected_ids=Counter(ei.values())
 actual_ids=Counter((r["entity_type"],str(r.get("layer","")).casefold()) for r in actual)
 # Compare exact source fields as per-entity-type/layer/value multisets, not
 # original handles. Report observed excess and missing, not blanket claims.
 schemas={}
 exp=Counter()
 for (h,k),v in ef.items():
  typ,layer=ei[h];schemas.setdefault(typ,set()).add(k)
  exp[typ,layer,k,canon(v)]+=1
 act=Counter()
 for r in actual:
  typ=r["entity_type"];layer=str(r.get("layer","")).casefold()
  for k in schemas.get(typ,[]):
   if k not in r:continue
   v=r[k]
   if k=="vertices" and isinstance(v,list):v=[{kk:rounded(float(vv)) for kk,vv in pt.items()} for pt in v]
   elif isinstance(v,float):v=rounded(v)
   act[typ,layer,k,canon(v)]+=1
 gdal=None
 if s["independent_gdal_native_line_signatures"] is not None:
  e=Counter(canon(v) for v in s["independent_gdal_native_line_signatures"])
  # GDAL CAD driver only reports a subset of native features; don't claim
  # full precision. Verify exact covered line coordinates without matching IDs.
  a=Counter(line_signature(r) for r in actual if r["entity_type"]=="LINE" and all("start_"+k in r and "end_"+k in r for k in "xyz"))
  gdal={"expected_native_lines":sum(e.values()),"native_lines_exact":sum((a&e).values()),"scope":"Independent GDAL R2000 CADLine subset only; other derived lines not scored by GDAL"}
 r={"file":p.name,"operation":op,"native_helper_sha256":meta["helper_sha256"],"derivative_sha256":meta["derivative_sha256"],
    "identity_type_layer_multiset":metric(expected_ids,actual_ids),"selected_companion_field_multiset":metric(exp,act),
    "native_gdal_line_subset":gdal,
    "missing_identity_counts":[[list(k),v] for k,v in (expected_ids-actual_ids).most_common(25)],
    "extra_identity_counts":[[list(k),v] for k,v in (actual_ids-expected_ids).most_common(25)],
    "missing_field_groups":dict(Counter(k[2] for k,v in (exp-act).items())),"raw_review_records":len(records)}
 results.append(r)
 (out/"result.json").write_text(json.dumps({"oracle_sha256":sha(out/"expected.json"),"results":results},indent=2)+"\n")
 print(p.name,r["identity_type_layer_multiset"],r["selected_companion_field_multiset"],gdal,flush=True)
