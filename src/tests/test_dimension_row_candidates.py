"""Source-region dimension OCR must not become engineering truth."""
from copy import deepcopy
from PIL import Image,ImageDraw
import pytest
from src.engine.extractors.dimension_row_candidates import extract_dimension_rows, validate_dimension_rows, _map_deskewed_crop

def test_quarter_turn_maps_back_to_source():
    assert _map_deskewed_crop((10,20,30,40),(100,80),(80,100),(80,100),90,0)==([60.0,10.0,80.0,30.0],[[80.0,10.0],[80.0,30.0],[60.0,30.0],[60.0,10.0]])
    assert _map_deskewed_crop((10,20,30,40),(100,80),(80,100),(80,100),-90,0)==([20.0,50.0,40.0,70.0],[[20.0,70.0],[20.0,50.0],[40.0,50.0],[40.0,70.0]])

def test_actual_pixel_geometry_and_no_authority():
    image=Image.new("RGB",(400,150),"white");draw=ImageDraw.Draw(image)
    draw.line((30,70,330,70),fill="black",width=1)
    for x in range(30,331,50):
        draw.line((x,64,x,76),fill="black",width=1)
    out=extract_dimension_rows(image,lambda im:("2.5",0.99))
    validate_dimension_rows(out,*image.size)
    assert any(r["status"]=="NUMERIC_ROW_CANDIDATES_REVIEW_ONLY" for r in out["rows"])
    assert all(c["can_govern_truth"] is False for c in out["cells"])
    bad=deepcopy(out);bad["cells"][0]["can_govern_truth"]=True
    with pytest.raises(ValueError,match="authority"):validate_dimension_rows(bad,*image.size)
    bad=deepcopy(out);bad["cells"][0]["oriented_crop_box_px"][0]+=1
    with pytest.raises(ValueError,match="polygon mismatch"):validate_dimension_rows(bad,*image.size)
    bad=deepcopy(out);bad["rows"][0]["numeric_candidate_count"]+=1
    with pytest.raises(ValueError,match="status mismatch"):validate_dimension_rows(bad,*image.size)

def test_blank_image_does_not_generate_labels():
    out=extract_dimension_rows(Image.new("RGB",(400,150),"white"),lambda im:pytest.fail("Blank source has no dimension crops"))
    assert out["status"]=="NO_DIMENSION_ROWS" and out["cells"]==[]
    validate_dimension_rows(out,400,150)

def test_faint_line_short_gaps_are_detection_only_and_source_support_required():
    im=Image.new("RGB",(400,150),"white");d=ImageDraw.Draw(im)
    for x in range(30,331,45):
        d.line((x,64,x,76),fill="black",width=1)
    for x in range(30,331,15):
        d.line((x,70,min(330,x+10),70),fill="black",width=1)
    out=extract_dimension_rows(im,lambda crop:("2.5",0.99))
    validate_dimension_rows(out,*im.size)
    assert out["schema"]=="dimension-row-review/v2"
    assert any(r["detected_line"][2]-r["detected_line"][0]>250 for r in out["rows"])
    bad=deepcopy(out);bad["rows"][0]["original_line_column_support"]=0.5
    with pytest.raises(ValueError,match="source support"):validate_dimension_rows(bad,*im.size)
    old=deepcopy(out);old["schema"]="dimension-row-review/v1"
    for row in old["rows"]:
        row.pop("original_line_column_support");row.pop("max_gap_bridge_detection_pixels")
    validate_dimension_rows(old,*im.size)
