"""Generated bounded native source controls; no independent publisher claim."""
from pathlib import Path
import zipfile,hashlib
from lxml import etree as E
from pptx import Presentation
from pptx.util import Inches
from pptx.enum.shapes import MSO_SHAPE,MSO_CONNECTOR
from src.engine.extractors.pptx_native_source import capture
from src.engine.extractors.document_preflight import validate_office_package
from unittest.mock import patch
P="{http://schemas.openxmlformats.org/presentationml/2006/main}"
R="{http://schemas.openxmlformats.org/package/2006/relationships}"

def make(path):
 prs=Presentation();s=prs.slides.add_slide(prs.slide_layouts[6]);g=s.shapes.add_group_shape()
 g.shapes.add_shape(MSO_SHAPE.RECTANGLE,Inches(1),Inches(1),Inches(2),Inches(2)).text="Group source"
 g.shapes.add_connector(MSO_CONNECTOR.STRAIGHT,Inches(1),Inches(1),Inches(2),Inches(3))
 t=s.shapes.add_table(1,2,Inches(1),Inches(4),Inches(4),Inches(1));t.table.cell(0,0).text="Native cell";t.table.cell(0,1).text="23"
 s.notes_slide.notes_text_frame.text="Native notes"
 prs.slides.add_slide(prs.slide_layouts[6]);prs.save(path)

def mutate(src,dest,name,fn):
 with zipfile.ZipFile(src) as z,zipfile.ZipFile(dest,"w") as out:
  for f in z.infolist():
   b=z.read(f.filename)
   if f.filename==name:
    r=E.fromstring(b);fn(r);b=E.tostring(r,encoding="utf-8",xml_declaration=True)
   out.writestr(f,b)
 validate_office_package(dest)

def read(p):return capture(p,hashlib.sha256(p.read_bytes()).hexdigest())
def orders(rows):return next(r for r in rows if r["kind"]=="SLIDE_ORDER")["slides"]

def test_real_native_group_table_notes_and_nonphysical_order(tmp_path):
 p=tmp_path/"source.pptx";make(p);receipt,rows=read(p)
 assert receipt["status"]=="NATIVE_PRESENTATION_SOURCE_RETAINED"
 slide=next(r for r in rows if r["kind"]=="COMPONENT" and r["part"]=="ppt/slides/slide1.xml")
 assert [x["tag"] for x in slide["shapes"]]==[P+"grpSp",P+"sp",P+"cxnSp",P+"graphicFrame"]
 assert all(x["transforms"] for x in slide["shapes"])
 assert "Native cell" in [n["text"] for n in slide["nodes"]]
 assert any(n["text"]=="Native notes" for r in rows if r.get("role")=="NOTES" for n in r["nodes"])
 original=orders(rows)
 q=tmp_path/"reordered.pptx"
 def reverse(r):
  lst=r.find(P+"sldIdLst");lst.append(lst[0])
 mutate(p,q,"ppt/presentation.xml",reverse)
 r,rows=read(q);assert [x["target_part"] for x in orders(rows)]==list(reversed([x["target_part"] for x in original]))
 assert r["status"]=="NATIVE_PRESENTATION_SOURCE_RETAINED"

def test_duplicate_order_and_external_target_held(tmp_path):
 p=tmp_path/"source.pptx";make(p);q=tmp_path/"dup.pptx"
 def duplicate(r):
  lst=r.find(P+"sldIdLst");lst[1].set("id",lst[0].get("id"))
 mutate(p,q,"ppt/presentation.xml",duplicate)
 r,rows=read(q);assert r["status"]=="HOLD_PARTIAL" and orders(rows)[1]["status"]=="HOLD_SLIDE_REFERENCE"
 q=tmp_path/"external.pptx"
 def external(r):
  rel=next(x for x in r if x.get("Type","").endswith("/slide"))
  rel.set("Target","https://example.invalid/slide.xml");rel.set("TargetMode","External")
 mutate(p,q,"ppt/_rels/presentation.xml.rels",external)
 r,rows=read(q);assert r["status"]=="HOLD_PARTIAL" and orders(rows)[0]["status"]=="HOLD_SLIDE_REFERENCE"
 assert any(x["status"]=="EXTERNAL_NOT_FOLLOWED" for r in rows if r["kind"]=="RELATIONSHIPS" for x in r["relationships"])

def test_native_component_budget_hold(tmp_path):
 p=tmp_path/"source.pptx";make(p)
 # Content-types/relationship source too small budget must raise, appender
 # converts this into explicit hold rather than silent empty success.
 from src.engine.extractors.pptx_native_source import append_pptx_source
 from src.engine.extractors.base import ExtractionResult
 r=ExtractionResult(records=[],metadata={},success=True)
 with patch("src.engine.extractors.pptx_native_source.MAX_PART",100):
  append_pptx_source(r,p,{"source_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"run_id":"sample"})
 assert r.metadata["partial"] and r.metadata["pptx_native_source"]["status"]=="HOLD_PARTIAL"
