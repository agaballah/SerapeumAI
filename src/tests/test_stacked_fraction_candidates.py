"""Only source-local stacked glyph observations, never authoritative units."""
from copy import deepcopy
from PIL import Image,ImageDraw
import pytest
from src.engine.extractors.stacked_fraction_candidates import extract_stacked_fractions,validate_stacked_fractions,_map

def test_source_quarter_rotation():
    assert _map((10,20,30,40),100,80,90)==([60,10,80,30],[[80,10],[80,30],[60,30],[60,10]])
    assert _map((10,20,30,40),100,80,-90)==([20,50,40,70],[[20,70],[20,50],[40,50],[40,70]])

def test_blank_image():
    im=Image.new("RGB",(240,300),"white")
    out=extract_stacked_fractions(im,lambda crop:pytest.fail("no source glyphs"))
    assert out["status"]=="NO_CANDIDATES" and not out["rows"]
    validate_stacked_fractions(out,*im.size)

def test_stacked_geometry_retains_components_and_mark(monkeypatch):
    from src.engine.extractors import stacked_fraction_candidates as mod
    im=Image.new("RGB",(100,100),"white")
    draw=ImageDraw.Draw(im)
    draw.rectangle((40,20,49,29),fill="black");draw.rectangle((40,31,49,41),fill="black")
    draw.rectangle((26,25,35,38),fill="black");draw.rectangle((53,23,58,29),fill="black")
    row={"geometry":"SEPARATE_STACK","stack_box":[40,20,50,42],"top":[40,20,50,30],"bottom":[40,31,50,42],"adjacent_left":[26,25,36,39],"adjacent_right_mark":[53,23,59,30]}
    monkeypatch.setattr(mod,"discover",lambda im:([row],None))
    vals=iter([("1",.99),("2",.99),("4",.99)]*3)
    out=extract_stacked_fractions(im,lambda crop:next(vals))
    assert len(out["rows"])==3 and all(q["status"]=="MIXED_FRACTION_GLYPHS_REVIEW_ONLY" and not q["can_govern_truth"] for q in out["rows"])
    assert all(q["parts"]["adjacent_right_mark"]["literal"]=="" for q in out["rows"])
    validate_stacked_fractions(out,*im.size)
    bad=deepcopy(out);bad["rows"][0]["parts"]["top"]["bbox_px"][0]+=1
    with pytest.raises(ValueError,match="mapping"):validate_stacked_fractions(bad,*im.size)
    bad=deepcopy(out);bad["rows"][0]["units"]="inch"
    with pytest.raises(ValueError,match="authority"):validate_stacked_fractions(bad,*im.size)
    bad=deepcopy(out);bad["rows"][0]["parts"]["top"]["literal"]="7"
    with pytest.raises(ValueError,match="status"):validate_stacked_fractions(bad,*im.size)
