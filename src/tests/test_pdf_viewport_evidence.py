import json

import pytest

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, TextStringObject

from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
from src.engine.extractors.pdf_viewport_evidence import read_viewport_declarations


def _view(name, bbox, ratio, subtype="/RL"):
    return DictionaryObject({
        NameObject("/Name"): TextStringObject(name),
        NameObject("/BBox"): ArrayObject([NumberObject(x) for x in bbox]),
        NameObject("/Measure"): DictionaryObject({
            NameObject("/Subtype"): NameObject(subtype),
            NameObject("/R"): TextStringObject(ratio),
        }),
    })


def test_view_scales_enter_actual_pdf_record_without_pagewide_scale(tmp_path):
    fitz = pytest.importorskip("fitz")
    source = tmp_path / "initial.pdf"
    target = tmp_path / "views.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=500, height=300)
        page.insert_text((40,40), "WRITTEN DIMENSION 2000 mm")
        page.draw_line((20,70),(40,70))
        doc.save(source)
    out = PdfWriter(clone_from=str(source))
    out.pages[0][NameObject("/VP")] = ArrayObject([
        _view("Plan", (0,0,250,300), "1:50"),
        _view("Detail", (250,0,500,300), "1:20"),
        _view("Sketch N.T.S.", (10,10,30,30), "1:25"),
    ])
    out.write(str(target))
    rec = UniversalPdfExtractor(page_backend="pymupdf").extract(str(target))
    assert rec.success, rec.diagnostics
    row = next(r["data"] for r in rec.records if r["type"]=="pdf_page")
    assert "2000 mm" in row["text_content"]
    md = json.loads(row["metadata"])
    v = md["pdf_viewport_evidence"]
    assert v["coordinate_frame"]=="pdf_default_user_space"
    assert [(x["declared_ratio"],x["status"]) for x in v["viewports"]]==[
        ("1:50","DECLARED_UNVERIFIED"),("1:20","DECLARED_UNVERIFIED"),("1:25","HOLD")]
    assert v["viewports"][2]["reason"]=="EXPLICIT_NOT_TO_SCALE"
    assert md["native_vector_evidence"]["calibration"]=="UNVERIFIED"


def test_invalid_or_nonrectilinear_metadata_is_not_a_scale(tmp_path):
    out = PdfWriter()
    p = out.add_blank_page(width=100,height=100)
    assert read_viewport_declarations(p) is None
    p[NameObject("/VP")] = ArrayObject([
        _view("bad", (0,0,0,5), "1:50"),
        _view("geo", (0,0,25,25), "1:50", "/GEO"),
    ])
    path=tmp_path/"bad-meta.pdf"
    out.write(str(path))
    result=read_viewport_declarations(PdfReader(path).pages[0])
    assert [v["reason"] for v in result["viewports"]]==["INVALID_VIEWPORT","NON_RECTILINEAR_MEASURE"]
    assert all(v["status"]=="HOLD" for v in result["viewports"])
