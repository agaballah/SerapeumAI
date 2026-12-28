"""Original sheet-linked note source records; controls for invalid ownership."""
import hashlib,json,zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from openpyxl import Workbook
from openpyxl.comments import Comment
from src.engine.extractors.excel_note_source import capture_notes,needs_backfill
from src.application.services.file_inspector_presentation import build_file_inspector_payload
from src.tests.test_project_intake import mount
from src.tests.test_model_independent_sync import until

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def create(path):
 w=Workbook();s=w.active;s.title="BOQ";s["A1"]=7;s["B1"]="=A1*3";s["B1"].comment=Comment("Verify 40 mm\nمراجعة","Engineer")
 t=w.create_sheet("Spec");t["B1"].comment=Comment("Specified finish","Reviewer")
 w.save(path)
def mutate(path,transform):
 with zipfile.ZipFile(path) as z:parts={n:z.read(n) for n in z.namelist()}
 transform(parts)
 with zipfile.ZipFile(path,"w",zipfile.ZIP_DEFLATED) as z:
  for name,raw in parts.items():z.writestr(name,raw)
def test_note_on_blank_cell_and_same_anchor_different_sheet(tmp_path):
 p=tmp_path/"boq.xlsx";create(p);r,rows=capture_notes(p,sha(p))
 assert r["status"]=="CLASSIC_NOTE_SOURCE_RETAINED" and len(rows)==2
 assert {(x["fields"]["sheet_name"],x["fields"]["attributes"]["ref"],x["fields"]["author"],x["fields"]["text"]) for x in rows}=={("BOQ","B1","Engineer","Verify 40 mm\nمراجعة"),("Spec","B1","Reviewer","Specified finish")}
 assert all(not x["can_govern_truth"] for x in rows)
def test_note_invalid_author_is_held_without_other_sheet_loss(tmp_path):
 p=tmp_path/"boq.xlsx";create(p)
 def change(parts):
  k="xl/comments/comment1.xml";parts[k]=parts[k].replace(b'authorId="0"',b'authorId="9"')
 mutate(p,change);r,rows=capture_notes(p,sha(p))
 assert r["status"]=="PARTIAL_SOURCE_HOLD" and len(rows)==1 and rows[0]["fields"]["sheet_name"]=="Spec"
def test_external_comment_target_and_thread_fallback_hold(tmp_path):
 p=tmp_path/"boq.xlsx";create(p)
 def change(parts):
  k="xl/worksheets/_rels/sheet1.xml.rels";root=ET.fromstring(parts[k])
  for e in root:
   if e.get("Type","").endswith("/comments"):e.set("Target","https://invalid.example/comment.xml");e.set("TargetMode","External")
  parts[k]=ET.tostring(root)
  root=ET.fromstring(parts["[Content_Types].xml"])
  ET.SubElement(root,"{http://schemas.openxmlformats.org/package/2006/content-types}Override",{"PartName":"/xl/threadedComments/threadedComment1.xml","ContentType":"application/vnd.ms-excel.threadedcomments+xml"})
  parts["[Content_Types].xml"]=ET.tostring(root)
 mutate(p,change);r,rows=capture_notes(p,sha(p))
 assert r["status"]=="PARTIAL_SOURCE_HOLD" and len(rows)==1 and rows[0]["threaded_fallback_possible"]
 assert r["threaded_source_status"]=="THREAD_RELATIONSHIP_AND_PERSONS_NOT_QUALIFIED"
def test_note_budget_hold_preserves_other_source_lane(tmp_path):
 p=tmp_path/"boq.xlsx";create(p)
 with patch("src.engine.extractors.excel_note_source.MAX_NOTES",1):
  r,rows=capture_notes(p,sha(p))
 assert r["status"]=="PARTIAL_SOURCE_HOLD" and len(rows)==1
def test_mounted_old_receipt_backfill_and_exact_archive_tamper(tmp_path):
 root=tmp_path/"project";root.mkdir();p=root/"boq.xlsx";create(p);digest=sha(p)
 with patch("src.infra.persistence.global_db_initializer.global_db_path",return_value=str(tmp_path/"global.sqlite3")):
  db,manager,scanner=mount(root)
  try:
   assert scanner.scan()["queued"]==1
   until(lambda:db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status IN ('SUCCESS','PARTIAL')").fetchone()[0]>=1)
   run_id,raw=db.execute("SELECT run_id,diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone()
   info=json.loads(raw);assert info["excel_note_source"]["note_count"]==2
   info.pop("excel_note_source");info["coverage_holds"].append("Workbook comments not interpreted")
   assert needs_backfill(info)
   db.execute("UPDATE extraction_runs SET diagnostics_json=? WHERE run_id=?",(json.dumps(info),run_id));db.commit()
  finally:
   scanner.close();manager.stop();db.close_all_connections()
  db,manager,scanner=mount(root)
  try:
   assert scanner.scan()["queued"]==1
   until(lambda:db.execute("SELECT COUNT(*) FROM extraction_runs WHERE status IN ('SUCCESS','PARTIAL')").fetchone()[0]>=2)
   assert scanner.scan(manual=True)["queued"]==0 and sha(p)==digest
   run_id,raw=db.execute("SELECT run_id,diagnostics_json FROM extraction_runs ORDER BY rowid DESC LIMIT 1").fetchone();info=json.loads(raw)
   assert info["excel_note_source"]["note_count"]==2 and not needs_backfill(info)
   view=build_file_inspector_payload(db,file_version_id=digest)
   assert "Verified authored Excel cell notes: 2" in view["raw_deterministic_extraction"]
   row=db.execute("SELECT raw_json FROM native_reader_records WHERE record_type='excel_authored_cell_note' AND run_id=? ORDER BY ordinal LIMIT 1",(run_id,)).fetchone()
   data=json.loads(row[0]);data["fields"]["text"]="tampered"
   db.execute("UPDATE native_reader_records SET raw_json=? WHERE run_id=? AND record_type='excel_authored_cell_note' AND native_or_derivative_id=?",(json.dumps(data),run_id,"excel-note:"+data["id"]));db.commit()
   assert "SOURCE_NOTE_ARCHIVE_MISMATCH" in build_file_inspector_payload(db,file_version_id=digest)["raw_deterministic_extraction"]
  finally:
   scanner.close();manager.stop();db.close_all_connections()
