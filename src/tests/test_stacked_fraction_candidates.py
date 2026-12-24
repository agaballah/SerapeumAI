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


def test_broad_stack_requires_source_separator_and_retains_it():
    from src.engine.extractors.stacked_fraction_candidates import discover
    from PIL import Image,ImageDraw
    im=Image.new("RGB",(180,120),"white");d=ImageDraw.Draw(im)
    # One connected broad source stack; distinct short central bar.
    d.rectangle((80,15,92,43),fill="black")
    d.rectangle((70,44,103,47),fill="black")
    d.rectangle((72,48,81,75),fill="black")
    d.rectangle((90,48,101,75),fill="black")
    d.rectangle((44,32,62,60),fill="black")
    d.rectangle((110,32,119,43),fill="black")
    rows,_=discover(im)
    row,=[r for r in rows if r["geometry"]=="CONNECTED_STACK_EXPLICIT_BAR"]
    assert row["separator"]==[70,44,104,48]
    assert row["top"][3]==44 and row["bottom"][1]==48
    from unittest.mock import patch
    with patch("src.engine.extractors.stacked_fraction_candidates.discover",return_value=([row],None)):
        # For the rotated 120x180 frame the same region is still in bounds.
        vals=iter([("3",.99),("16",.99),("6",.99)]*3)
        out=extract_stacked_fractions(im,lambda crop:next(vals))
    validate_stacked_fractions(out,*im.size)
    assert out["rows"][0]["source_separator"]["oriented_box_px"]==row["separator"]
    bad=deepcopy(out);bad["rows"][0]["source_separator"]["oriented_box_px"][1]+=1
    with pytest.raises(ValueError):validate_stacked_fractions(bad,*im.size)
    # Narrow stem, not a broad horizontal separator, must not open the wide-stack lane.
    d.rectangle((70,44,103,47),fill="white");d.rectangle((84,44,88,47),fill="black")
    assert not any(r["geometry"]=="CONNECTED_STACK_EXPLICIT_BAR" for r in discover(im)[0])
