"""Independent ASCII DXF common entity layer and scoped geometry retest.

Original group 8 is read only within the AcDbEntity subclass. The production
reader's namespace defaults/exports are not used as an oracle.
"""
import hashlib,json,sqlite3,sys
from pathlib import Path
from tools.benchmark_new_native_corpus import cad_oracle,score,digest,serial_map
from tools.run_successor_operation import one

root=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();out.mkdir()
ac="https://raw.githubusercontent.com/DomCR/ACadSharp/7a10fa3516e88af79794a40c11a3e02b3eb7f549/samples/"
ez="https://raw.githubusercontent.com/mozman/ezdxf/19d6560111c9f3edb255643e6951e7a90b0c21d3/examples_dxf/"
sources={
 "ac1032.dxf":(ac+"sample_AC1032_ascii.dxf","e4401ec6d62d940c11c9346a39a84887344797c9"),
 "studio-plan.dxf":("https://raw.githubusercontent.com/haiha-ux/cad-sample-tests/150f4dce05a41a85d956189de8ded2cdd0d4a4d3/bai_b/CST-B-001_studio_plan.dxf","1bff6656b27a6e79159457bf8a3f8b33652c2a14"),
 "ac1021.dxf":(ac+"sample_AC1021_ascii.dxf","83b0f48d55a5872ad65630e56c9bbc3e728852c2"),
 "ac1027.dxf":(ac+"sample_AC1027_ascii.dxf","acf66fade8503d551b16242eea92a213c3d9ada4"),
 "ezdxf-table-simple.dxf":(ez+"acad_table_simple.dxf","a846939a8935f7f24aa0389d2a0578b26813ccb1"),
 "ezdxf-table-block.dxf":(ez+"acad_table_with_blk_ref.dxf","46e01119a9888dd715fb567f0159f96302a20fae")
}
def oracle(p):
 raw=p.read_bytes()
 try:lines=raw.decode("utf-8-sig").splitlines()
 except UnicodeDecodeError:lines=raw.decode("cp1252").splitlines()
 ei,ef,_,_=cad_oracle(p)
 records=[];section=None;cur=None;block=None
 for i in range(0,len(lines),2):
  k=int(lines[i]);v=lines[i+1]
  if k==0:
   if cur:
    if cur[0][1]=="BLOCK":block=next((v for c,v,_ in cur if c==2),None)
    if cur[0][1]=="ENDBLK":block=None
    records.append((section,block,cur))
   cur=[(k,v.strip(),i+1)]
   if v.strip()=="ENDSEC":section=None
  elif k==2 and cur and cur[0][:2]==(0,"SECTION"):section=v.strip()
  elif cur:cur.append((k,v,i+1))
 expected={};context=[]
 for sec,block,t in records:
  typ=t[0][1];h=next((v.strip() for k,v,_ in t if k==5),None)
  if typ=="VIEWPORT" and sec=="BLOCKS" and block and block.casefold().startswith("*paper_space") and h not in ei:
   ei[h]=(typ,next(v.strip().casefold() for k,v,_ in t if k==8))
  if typ=="MTEXT" and sec=="ENTITIES" and (h,"height") in ef:
   end=next((j for j,(k,v,_) in enumerate(t) if k==101 and v.strip()=="Embedded Object"),None)
   if end is not None:
    vals=[float(v) for k,v,_ in t[:end] if k==40]
    if len(vals)==1:
     old=ef[h,"height"];ef[h,"height"]=round(vals[0],8)
     if old!=ef[h,"height"]:context.append(h)
  if typ!="ACAD_TABLE" or sec not in ("ENTITIES","BLOCKS"):continue
  subclass=None;values=[]
  for k,v,line in t:
   if k==100:subclass=v.strip()
   elif k==8 and subclass=="AcDbEntity":values.append((v,line))
  assert len(values)==1,(p,h,values)
  expected[h]={"source_layer":values[0][0],"source_group_code_line":values[0][1],"section":sec,"block":block}
 return expected,ei,ef,context
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
frozen=[]
for file,(url,blob) in sources.items():
 p=root/file;raw=p.read_bytes();assert hashlib.sha1(f"blob {len(raw)}\0".encode()+raw).hexdigest()==blob
 e,ei,ef,context=oracle(p)
 frozen.append({"file":file,"source_url":url,"git_blob":blob,"sha256":sha(p),"bytes":len(raw),"table_source_layers":e,
                "identities_digest":digest(serial_map(ei)),"fields_digest":digest(serial_map(ef)),"mtext_context_corrected":context})
(out/"expected.json").write_text(json.dumps({"scope":"Native table source AcDbEntity group 8; selected identity and geometry scopes preserve EV254 contextual oracle distinctions.","sources":frozen},indent=2)+"\n")
work=out/"mounted";work.mkdir();results=[]
for s in frozen:
 p=root/s["file"];e,ei,ef,context=oracle(p)
 assert e==s["table_source_layers"] and digest(serial_map(ei))==s["identities_digest"] and digest(serial_map(ef))==s["fields_digest"]
 op=one(s,root,work,"pdfium");assert op["archive_exact"] and op["independent_restore_exact"],op
 proj=next(q for q in work.glob("project_"+s["sha256"][:12]+"_*") if not q.name.endswith("__original"))
 with sqlite3.connect(next(proj.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as c:
  assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
  a={}
  for table in ("cad_entities","cad_dimensions","cad_text_annotations"):
   for h,j in c.execute(f"select handle,raw_json from {table}"+(" where layout!='summary'" if table=="cad_entities" else "")):
    v=json.loads(j);a[h]=(v.get("entity_type","DIMENSION"),(v.get("layer") or "").casefold(),v)
  at={h:v[2] for h,v in a.items() if v[0]=="ACAD_TABLE"}
  for (raw,) in c.execute("select raw_json from cad_blocks"):
   for v in json.loads(raw).get("definition_entities",[]):
    if v.get("entity_type")=="ACAD_TABLE":at[v["handle"]]=v
 checks={}
 for h,v in at.items():
  layer=v.get("source_layer_observation",{})
  assert layer.get("status")=="SOURCE_COMMON_ENTITY_LAYER" and layer.get("engineering_authority")=="NONE"
  assert v["coverage_status"]=="NATIVE_GEOMETRY_UNINTERPRETED" and layer["source_layer"]==v["layer"]
  checks[h]=v["layer"]
 table_metric=score({h:v["source_layer"] for h,v in e.items()},checks)
 ai={h:(v[0],v[1]) for h,v in a.items() if v[0] not in ("VERTEX","SEQEND","ATTRIB")}
 af={}
 for h,k in ef:
  if h not in a or k not in a[h][2]:continue
  v=a[h][2][k]
  if k=="vertices":v=[{kk:round(float(vv),8) for kk,vv in pt.items()} for pt in v]
  elif isinstance(v,float):v=round(v,8)
  af[h,k]=v
 r={"file":p.name,"operation":op,"table_layers":table_metric,"observed_table_layers":checks,"identities":score(ei,ai),
    "selected_fields":score(ef,af),"table_geometry":"UNINTERPRETED"}
 results.append(r)
 (out/"result.json").write_text(json.dumps({"oracle_sha256":sha(out/"expected.json"),"results":results},indent=2)+"\n")
 print(p.name,"table",table_metric["correct"],"/",table_metric["expected"],"identities",r["identities"]["correct"],"/",r["identities"]["expected"],"fields",r["selected_fields"]["correct"],"/",r["selected_fields"]["expected"],flush=True)
