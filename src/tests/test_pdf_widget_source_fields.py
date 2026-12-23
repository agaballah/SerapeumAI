import json
from reportlab.pdfgen import canvas
from src.engine.extractors.pdf_extractor import UniversalPdfExtractor

def test_widget_values_remain_source_review_only(tmp_path):
    p=tmp_path/"form.pdf"
    c=canvas.Canvas(str(p))
    c.drawString(10,800,"Source form")
    c.acroForm.textfield(name="filled",value="A-123",x=40,y=720,width=120,height=20)
    c.acroForm.textfield(name="empty",value="",x=40,y=680,width=120,height=20)
    c.showPage();c.save()
    result=UniversalPdfExtractor(page_backend="pdfium").extract(str(p))
    assert result.success and result.metadata["partial"]
    assert result.metadata["pdf_widget_source_fields_observed"]==2
    assert result.metadata["pdf_widget_source_fields_captured"]==2
    page=next(r for r in result.records if r["type"]=="pdf_page")
    fields={w["qualified_field_name"]:w for w in json.loads(page["data"]["metadata"])["pdf_widget_source_fields"]}
    assert fields["filled"]["fields"]["/V"]["value"]=="A-123"
    assert fields["empty"]["fields"]["/V"]["present"] and fields["empty"]["fields"]["/V"]["value"]==""
    assert fields["filled"]["use"]=="SOURCE_REVIEW_ONLY"
    assert fields["empty"]["appearance_interpretation"]=="NOT_EVALUATED"
    assert result.metadata["pdf_annotation_holds"]

def test_widget_source_missing_not_invented():
    from pypdf.generic import DictionaryObject, NameObject, ArrayObject, NumberObject, TextStringObject
    from src.engine.extractors.pdf_widget_evidence import capture_widget
    parent=DictionaryObject({NameObject("/T"):TextStringObject("Project"),NameObject("/FT"):NameObject("/Tx")})
    widget=DictionaryObject({NameObject("/Rect"):ArrayObject([NumberObject(x) for x in (1,2,3,4)]),NameObject("/Parent"):parent})
    r=capture_widget(widget,1,0)
    assert r["fields"]["/FT"]["value"]=="/Tx" and r["fields"]["/FT"]["source_depth"]==1
    assert r["fields"]["/V"]=={"present":False}
    assert r["value_status"]=="NO_EXPLICIT_SOURCE_VALUE"
