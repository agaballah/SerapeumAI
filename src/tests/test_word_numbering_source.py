"""Generated boundary controls, not independent natural corpus."""
import hashlib,zipfile,json
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from src.engine.extractors.word_numbering_source import capture
from src.engine.extractors.document_preflight import validate_office_package
from lxml import etree as ET
W="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

def make(path,numid="1"):
 d=Document();p=d.add_paragraph("Authored list paragraph")
 pp=p._p.get_or_add_pPr();np=OxmlElement("w:numPr");lev=OxmlElement("w:ilvl");lev.set(qn("w:val"),"0");np.append(lev);nid=OxmlElement("w:numId");nid.set(qn("w:val"),numid);np.append(nid);pp.append(np)
 d.add_paragraph("Style linked list",style="List Bullet");d.save(path)

def changed(src,dest,transform):
 with zipfile.ZipFile(src) as z,zipfile.ZipFile(dest,"w") as out:
  for f in z.infolist():
   b=z.read(f.filename)
   if f.filename=="word/numbering.xml":
    root=ET.fromstring(b);transform(root);b=ET.tostring(root,encoding="utf-8",xml_declaration=True)
   out.writestr(f,b)
 validate_office_package(dest)

def data(p):
 return capture(p,hashlib.sha256(p.read_bytes()).hexdigest())
def direct(rows):return next(r for r in rows if r.get("direct_link",{}).get("status") not in (None,"NO_DIRECT_NUMBERING_CONTROL"))
def test_native_direct_and_style_only(tmp_path):
 p=tmp_path/"source.docx";make(p)
 receipt,rows=data(p);assert receipt["status"]=="NATIVE_NUMBERING_SOURCE_RETAINED"
 assert direct(rows)["direct_link"]["status"]=="AUTHORED_DIRECT_DEFINITION_LINK"
 style=next(x for x in rows if x.get("literal")=="Style linked list")
 assert style["style_link"]["status"]=="AUTHORED_STYLE_LINK"
 assert style["direct_link"]["status"]=="NO_DIRECT_NUMBERING_CONTROL" and style["style_inheritance"]=="NOT_RESOLVED"
 assert receipt["style_numbering_controls"]>0 and direct(rows)["displayed_numbering"]=="NOT_RESOLVED"

def test_override_duplicate_and_zero_controls(tmp_path):
 p=tmp_path/"source.docx";make(p)
 q=tmp_path/"override.docx"
 def set_override(root):
  n=next(x for x in root if x.tag==W+"num" and x.get(W+"numId")=="1");o=ET.SubElement(n,W+"lvlOverride");o.set(W+"ilvl","0");s=ET.SubElement(o,W+"startOverride");s.set(W+"val","12")
 changed(p,q,set_override);receipt,rows=data(q);assert direct(rows)["direct_link"]["status"]=="AUTHORED_OVERRIDE_LINK_DISPLAY_HELD"
 assert direct(rows)["direct_link"]["override_paths"] and direct(rows)["displayed_numbering"]=="NOT_RESOLVED"
 q=tmp_path/"duplicate.docx"
 def duplicate(root):
  n=next(x for x in root if x.tag==W+"num" and x.get(W+"numId")=="1");root.append(ET.fromstring(ET.tostring(n)))
 changed(p,q,duplicate);receipt,rows=data(q);assert receipt["status"]=="HOLD_PARTIAL" and direct(rows)["direct_link"]["status"]=="HOLD_NUMBERING_REFERENCE"
 q=tmp_path/"suppressed.docx";make(q,"0");receipt,rows=data(q);assert direct(rows)["direct_link"]["status"]=="AUTHORED_NUMBERING_SUPPRESSION"

def test_missing_native_id_held(tmp_path):
 p=tmp_path/"bad.docx";make(p,"9876");receipt,rows=data(p)
 assert receipt["status"]=="HOLD_PARTIAL" and direct(rows)["direct_link"]["status"]=="HOLD_NUMBERING_REFERENCE"
