"""Source points and nested transforms are not automatically measurements."""
from copy import deepcopy
from types import SimpleNamespace
import hashlib
import pytest
from reportlab.pdfgen import canvas
from pypdf import PdfReader

from src.application.services.pdfium_path_coordinates import project_verified_page,compose,transform
from src.engine.extractors.pdfium_vector_evidence import capture_page
from tools.benchmark_pdf_source_coordinates import original_paths,compare


def raw(path):
    import pypdfium2
    with pypdfium2.PdfDocument(path) as d:
        p=d[0]
        try:m,records,_=capture_page(SimpleNamespace(_page=p),hashlib.sha256(path.read_bytes()).hexdigest(),1,"test",0,96*1024*1024)
        finally:p.close()
    return {"status":m["status"],"manifest":m,"chunks":[q["data"]["raw"] for q in records]}


def test_affine_order():
    m=compose((2,0,0,3,10,20),(0,1,-1,0,4,5))
    assert transform(m,2,3)==[12.,41.]


def test_actual_native_curve_and_repeated_nested_form(tmp_path):
    path=tmp_path/"nested.pdf"
    c=canvas.Canvas(str(path),pagesize=(400,300))
    c.beginForm("inner")
    c.line(1,2,11,2)
    c.endForm()
    c.beginForm("outer")
    c.translate(10,20);c.scale(2,3);c.doForm("inner")
    c.endForm()
    c.saveState();c.translate(35,45);c.doForm("outer");c.restoreState()
    c.saveState();c.translate(100,60);c.doForm("outer");c.restoreState()
    p=c.beginPath();p.moveTo(10,12);p.curveTo(20,30,40,50,60,70);c.drawPath(p)
    c.showPage();c.save()
    r=project_verified_page(raw(path))
    assert r["status"]=="PROJECTED_SOURCE_PATHS",r
    assert r["path_count"]==3
    assert r["paths"][0]["points"]==[[0,2,47.,71.,False],[1,0,67.,71.,False]]
    assert r["paths"][1]["points"]==[[0,2,112.,86.,False],[1,0,132.,86.,False]]
    assert r["paths"][0]["source_occurrence"]!=r["paths"][1]["source_occurrence"]
    assert r["visibility"]=="NOT_CERTIFIED" and r["calibration"]=="UNVERIFIED"


def test_source_oracle_for_curves_rectangles_and_tamper(tmp_path):
    path=tmp_path/"curves.pdf";c=canvas.Canvas(str(path),pagesize=(400,300))
    c.translate(10,20);c.scale(1.1,.75);c.line(20,40,60,80);c.rect(3,4,7,9,stroke=1,fill=1)
    p=c.beginPath();p.moveTo(10,12);p.curveTo(20,30,40,50,60,70);c.drawPath(p);c.showPage();c.save()
    native=raw(path);r=project_verified_page(native)
    s=compare(original_paths(PdfReader(path).pages[0]),r)
    assert s["correct_paths"]==s["expected_paths"]==3 and not s["issues"],s
    bad=deepcopy(native)
    seg=next(q for ch in bad["chunks"] for q in ch["records"] if q["kind"]=="path_segments")
    seg["segments"][0][0]=42
    assert project_verified_page(bad)["status"]=="HOLD"
