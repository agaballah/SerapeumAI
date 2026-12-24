"""Source site frame retest across 2025–2027, pinned rvt-info and Revit IFC.

Actual project mount/archive/restore. Independently read original CFB gzip
members to verify all retained byte spans, and compare site observations to
official source reader and publisher IFC. No absolute survey authority.
"""
import hashlib,json,math,sqlite3,struct,sys,zlib
from pathlib import Path
import olefile,ifcopenshell
from tools.run_successor_operation import one

root=Path(sys.argv[1]).resolve();out=Path(sys.argv[2]).resolve();out.mkdir()
prior=json.loads(Path("benchmark/manifests/GENERAL_RVT_CROSS_RELEASE_EV242_RESULT.json").read_text())
pinned={Path(s.split("  ")[1]).name:s.split("  ")[0] for s in prior["sha_manifest"].splitlines()}
pinned.update({"20_T_U_Roof.rvt":"206ae9dff395a2cb76bb8e23302d5b71928534ab294eaa6d22f1e72b6f6a7ddc","20_T_U_Roof.ifc":"b99fd9a7cbffc5c024f9e368574f6a1550033f150ff2920e6dbcae523fece473"})
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def dms(value):return sum(v/k for v,k in zip(value,(1,60,3600,3600*1e6))) if value else None
expected=[]
for p in sorted(root.glob("*.rvt")):
 ref=p.with_suffix(".ifc");assert sha(p)==pinned[p.name] and sha(ref)==pinned[ref.name]
 cli=json.loads(p.with_suffix(".site.json").read_text())["site"]
 assert cli is not None
 site,=ifcopenshell.open(str(ref)).by_type("IfcSite")
 expected.append({"file":p.name,"bytes":p.stat().st_size,"sha256":sha(p),"reference_sha256":sha(ref),
                  "source_cli_site":cli,"source_cli_report_sha256":sha(p.with_suffix(".site.json")),
                  "publisher_ifc_latitude":dms(site.RefLatitude),"publisher_ifc_longitude":dms(site.RefLongitude),
                  "publisher_ifc_elevation":site.RefElevation})
(out/"expected.json").write_text(json.dumps({"scope":"Pinned rvt-info --json --site and independent author IFC angular fields, frozen before actual mounts.","sources":expected},indent=2)+"\n")
work=out/"mounted";work.mkdir()
def independent_windows(raw,spans):
 # Independent bounded source decompression; verify zlib member integrity.
 framed=b"".join(raw[i:i+64896] for i in range(0,len(raw),65249))
 pos=base=0;found={i:bytearray() for i,_ in spans}
 while (at:=framed.find(b"\x1f\x8b\x08",pos))>=0:
  d=zlib.decompressobj(31);member=d.decompress(framed[at:],32*1024*1024)
  assert d.eof
  pos=len(framed)-len(d.unused_data)
  for off,n in spans:
   a,b=max(base,off),min(base+len(member),off+n)
   if a<b:found[off].extend(member[a-base:b-base])
  base+=len(member)
  assert base<=512*1024*1024
 return found
results=[]
for e in expected:
 p=root/e["file"];op=one(e,root,work,"pdfium");assert op["archive_exact"] and op["independent_restore_exact"],op
 project=next(q for q in work.glob("project_"+e["sha256"][:12]+"_*") if not q.name.endswith("__original"))
 with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as db:
  assert db.execute("pragma integrity_check").fetchone()[0]=="ok" and not db.execute("pragma foreign_key_check").fetchall()
  rows=db.execute("select record_type,raw_json from native_reader_records where record_type like 'rvt_native_site_%' order by ordinal").fetchall()
  assert db.execute("select count(*) from facts").fetchone()[0]==0
  summary,=[json.loads(x) for k,x in rows if k=="rvt_native_site_summary"]
  records=[json.loads(x) for k,x in rows if k=="rvt_native_site_record"]
  assert summary["status"]=="NATIVE_SOURCE_FRAME_REVIEW_ONLY",summary.get("hold")
  site=summary["site"];assert not site["can_govern_absolute_placement"] and len(records)==summary["record_count"]
  meta=json.loads(db.execute("select diagnostics_json from extraction_runs order by rowid desc limit 1").fetchone()[0])
  assert sha(project/".serapeum"/meta["derivative_archive_relpath"])==meta["derivative_sha256"]
 spans_checked=0
 with olefile.OleFileIO(str(p)) as ole:
  for stream in {r["stream"] for r in records}:
   raw=ole.openstream(stream).read()
   expected_spans={r["inflated_record_offset"]:bytes.fromhex(r["record_bytes_hex"]) for r in records if r["stream"]==stream}
   for v in [*site["source_fields"].values(),site["site_angle_prefix_observation"]]:
    if v["stream"]==stream:expected_spans[v["inflated_offset"]]=bytes.fromhex(v["bytes_hex"])
   observed=independent_windows(raw,[(k,len(v)) for k,v in expected_spans.items()])
   assert all(bytes(observed[k])==v for k,v in expected_spans.items())
   spans_checked+=len(expected_spans)
 cli=e["source_cli_site"]
 exact=all(math.isclose(site[k],cli[k],rel_tol=0,abs_tol=1e-9) for k in ("latitude_degrees","longitude_degrees","internal_x_axis_turn_degrees"))
 exact=exact and all(math.isclose(a,b,rel_tol=0,abs_tol=1e-9) for a,b in zip(site["internal_origin_in_shared_feet"],cli["internal_origin_in_shared_feet"]))
 assert exact
 pair=e["publisher_ifc_latitude"] is not None and e["publisher_ifc_longitude"] is not None and abs(e["publisher_ifc_latitude"]-site["latitude_degrees"])<1e-7 and abs(e["publisher_ifc_longitude"]-site["longitude_degrees"])<1e-7
 results.append({"file":p.name,"operation":op,"native_site_record_count":len(records),"verified_source_spans":spans_checked,
                 "site_matches_pinned_source_cli":exact,"publisher_ifc_lat_long_match":pair,"source_site":site,
                 "absolute_survey_authority":False})
 (out/"result.json").write_text(json.dumps({"oracle_sha256":sha(out/"expected.json"),"results":results},indent=2)+"\n")
 print(p.name,len(records),spans_checked,exact,pair,flush=True)
