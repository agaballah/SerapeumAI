"""Native drawing-marker observations, including exact positioning and holds."""
import json
import os
from pathlib import Path

import pytest
from pypdf import PdfWriter
from reportlab.pdfgen import canvas
from src.engine.extractors.pdf_extractor import UniversalPdfExtractor
from src.infra.persistence.original_archive import sha256_file

pytest.importorskip("pypdfium2")


def extract(path):
    result=UniversalPdfExtractor(page_backend="pdfium").extract(str(path))
    assert result.success,result.diagnostics
    return [json.loads(r["data"]["metadata"])["pdf_drawing_markers"]
            for r in result.records if r["type"]=="pdf_page"]


def test_located_distinct_view_and_scale_labels(tmp_path):
    p=tmp_path/"drawing.pdf"
    c=canvas.Canvas(str(p),pagesize=(500,400))
    labels=["DRAWING TITLE: SAMPLE","FLOOR PLAN","SCALE 1:100","SECTION A-A","1:20",
            "DETAIL","NOT TO SCALE","ELEVATION","NO SCALE", '1/4" = 1\'-0"']
    for i,label in enumerate(labels): c.drawString(40,370-i*31,label)
    c.save()
    rotated=tmp_path/"rotated.pdf"
    writer=PdfWriter(clone_from=str(p));writer.pages[0].rotate(90);writer.write(rotated)
    frame,=extract(rotated)
    assert frame["status"]=="CAPTURED" and frame["rotation_degrees"]==90
    assert frame["source_sha"]==sha256_file(rotated) and frame["page_no"]==1
    assert frame["use"]=="SOURCE_REVIEW_ONLY"
    got={r["literal"]:r for r in frame["markers"]}
    for label in ("DRAWING TITLE","FLOOR PLAN","1:100","SECTION","1:20","DETAIL","NOT TO SCALE","ELEVATION","NO SCALE",'1/4" = 1\'-0"'):
        row=got[label]
        assert row["source_char_range"][1]-row["source_char_range"][0]==len(label)
        assert 39<=row["bbox"][0]<100
        assert row["bbox"][2]>row["bbox"][0] and row["bbox"][3]>row["bbox"][1]
    assert got["1:100"]["bbox"][1]<got["1:20"]["bbox"][1]
    assert got["NO SCALE"]["kind"]=="NO_SCALE_DECLARATION"
    assert got["NOT TO SCALE"]["kind"]=="NOT_TO_SCALE"


@pytest.mark.skipif(not os.environ.get("SERAPEUM_FHWA_WRITTEN_PDF"),reason="Optional independently published drawing")
def test_fhwa_actual_no_scale_and_view_labels():
    p=Path(os.environ["SERAPEUM_FHWA_WRITTEN_PDF"])
    assert sha256_file(p)=="10bff2699c4d2c6f717dba629e19b359044ee3479b51d7898f15365ab5f4365e"
    for frame in extract(p):
        labels=[r["literal"] for r in frame["markers"]]
        assert labels.count("PLAN")==2 and labels.count("PROFILE")==2
        assert "NO SCALE" in labels

def test_curly_prime_scale_expression_and_axis_context(tmp_path):
    from src.engine.extractors.pdf_drawing_markers import SCALE_EXPRESSION,scale_text_context
    # Direct authored typographic punctuation must survive unchanged.
    src='Note: 1" = 50’ must be checked.\r\nSCALE: 1" = 50’\r\nHoriz 1" = 50’\r\nVert 1" = 5’\r\n'
    matches=list(SCALE_EXPRESSION.finditer(src))
    assert [m[0] for m in matches]==['1" = 50’','1" = 50’','1" = 50’','1" = 5’']
    assert [scale_text_context(src,m.start()) for m in matches]==['UNSCOPED_SOURCE_EXPRESSION','SCALE_LABEL_DECLARED','HORIZONTAL_AXIS_DECLARED','VERTICAL_AXIS_DECLARED']
    assert SCALE_EXPRESSION.fullmatch('1½" = 1’-0”')
