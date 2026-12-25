"""Native drawing markup source data is retained, not interpreted."""
import json
from reportlab.pdfgen import canvas
from pypdf import PdfReader,PdfWriter
from pypdf.generic import DictionaryObject,NameObject,TextStringObject,ArrayObject,NumberObject

from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
from src.engine.extractors.pdf_annotation_source import capture_annotation

def test_native_markup_review_no_quantity(tmp_path):
    base=tmp_path/"base.pdf";c=canvas.Canvas(str(base));c.drawString(40,750,"DRAWING A-01");c.showPage();c.save()
    writer=PdfWriter(clone_from=base)
    N=NameObject
    a=DictionaryObject({N("/Type"):N("/Annot"),N("/Subtype"):N("/Line"),
         N("/Contents"):TextStringObject("Check opening width 900 mm"),
         N("/Rect"):ArrayObject([NumberObject(n) for n in (10,20,100,80)]),
         N("/L"):ArrayObject([NumberObject(n) for n in (10,20,100,80)]),
         N("/LE"):ArrayObject([N("/OpenArrow"),N("/ClosedArrow")])})
    i=DictionaryObject({N("/Subtype"):N("/Ink"),N("/Rect"):ArrayObject([NumberObject(n) for n in (10,20,100,80)]),
         N("/InkList"):ArrayObject([ArrayObject([NumberObject(n) for n in (10,20,40,60)])])})
    writer.add_annotation(0,a);writer.add_annotation(0,i)
    target=tmp_path/"review.pdf";writer.write(target)
    result=UniversalPdfExtractor(page_backend="pdfium").extract(str(target))
    assert result.success and result.metadata["partial"]
    assert result.metadata["pdf_markup_source_fields_observed"]==2
    assert result.metadata["pdf_markup_source_fields_captured"]==2
    page=next(r for r in result.records if r["type"]=="pdf_page")
    meta=json.loads(page["data"]["metadata"])
    line,ink=meta["pdf_markup_source_fields"]
    assert line["fields"]["/Contents"]["value"]=="Check opening width 900 mm"
    assert [v["value"] for v in line["fields"]["/L"]["value"]]==[10,20,100,80]
    assert line["coordinate_space"]=="PDF_USER_SPACE_NOT_CALIBRATED"
    assert "Check opening width" not in page["data"]["text_content"]
    assert ink["fields"]["/InkList"]["value"][0]["kind"]=="array"
    assert line["appearance_interpretation"]=="NOT_EVALUATED"

def test_markup_complex_field_hold_retains_safe_fields():
    N=NameObject
    annotate=DictionaryObject({N("/Subtype"):N("/Line"),N("/Contents"):TextStringObject("Native comment"),
      N("/BS"):DictionaryObject({N("/Unknown"):NumberObject(7)}),
      N("/A"):DictionaryObject({N("/S"):N("/URI")})})
    r=capture_annotation(annotate,1,0)
    assert r["action_present"] and "/A" not in r["fields"]
    assert r["evidence_status"]=="PARTIAL_MARKUP_SOURCE_HOLD"
    assert "/BS" in r["field_holds"]
    assert r["fields"]["/Contents"]["value"]=="Native comment"

def test_link_literal_uri_retained_but_never_followed(tmp_path):
    base=tmp_path/"base.pdf";c=canvas.Canvas(str(base));c.drawString(40,750,"Native source")
    c.linkURL("https://example.invalid/source",(40,720,120,750),relative=0);c.showPage();c.save()
    r=UniversalPdfExtractor(page_backend="pdfium").extract(str(base))
    page=next(x for x in r.records if x["type"]=="pdf_page")
    link=json.loads(page["data"]["metadata"])["pdf_markup_source_fields"][0]
    assert link["fields"]["/Subtype"]["value"]=="/Link"
    assert link["source_link_action"]["uri"]["value"]=="https://example.invalid/source"
    assert link["action_present"] and link["appearance_interpretation"]=="NOT_EVALUATED"
