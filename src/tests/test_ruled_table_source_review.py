import hashlib
import math
import numpy as np
from contextlib import contextmanager

@contextmanager
def raises(error,match):
    try:yield
    except error as exc:assert match in str(exc)
    else:raise AssertionError("Expected explicit review hold.")
from src.application.services.ruled_table_source_review import (
    discover_selected_grid, native_cells, review_cell_readings, deskew_ruled_scan,
)

def table():
    a=np.full((140,260),255,dtype=np.uint8)
    for y in (5,35,65,95,125):a[y:y+2,5:255]=0
    for x in (5,253):a[5:127,x:x+2]=0
    for x in (70,190):
        a[35:127,x:x+2]=0
    # A centered aligned glyph stem in each row is not a table axis.
    for y in (35,65,95):a[y+4:y+26,35:36]=0
    return a

def test_merged_rows_and_aligned_glyphs():
    a=table();g=discover_selected_grid(a)
    assert len(g["vertical_bands"])==4
    assert [c["column_span"] for c in g["rows"][0]["cells"]]==[3]
    assert all([c["column_span"] for c in r["cells"]]==[1,1,1] for r in g["rows"][1:])
    assert g["can_govern_truth"] is False

def test_changed_pixels_and_ocr_disagreement_never_authority():
    a=table();g=discover_selected_grid(a)
    b=a.copy();b[15,25]=0
    with raises(ValueError,match="pixels changed"):review_cell_readings(b,g,lambda _:["1","2"])
    rr=review_cell_readings(a,g,lambda _:["1","2"])
    held=[c for r in rr["rows"] for c in r["cells"] if c["reading_status"].startswith("HOLD")]
    assert held and all(c["can_govern_truth"] is False for c in held)

def test_exact_native_descender_baseline_and_map_hold():
    a=table();g=discover_selected_grid(a);h,w=a.shape
    # Source display y=50, bottom descender crosses the row at 65.
    # Actual baseline remains in that row; glyph must not be discarded.
    def ch(i,text,y0,y1,baseline,err=0):
        return {"char_index":i,"text":text,"bbox_user_points":[80,h-y1,88,h-y0],
                "origin_user_points":[80,h-baseline],"pdfium_generated_flag":0,"unicode_map_error_flag":err}
    chars=[ch(0,"g",56,67,60),ch(1,"Q",72,80,78,1),ch(2,"X",77,82,97)]
    r=native_cells(g,{"status":"NATIVE_TEXT_CAPTURED","manifest":{"page_bbox":[0,0,w,h],"rotation":0},
                      "characters":chars},crop_origin_display_points=[0,0],pixels_per_point=1)
    row=r["rows"][1]["cells"][1]
    assert row["native_literal"]=="g" and row["native_glyphs"][0]["extends_beyond_cell"]
    hrow=r["rows"][2]["cells"][1]
    assert hrow["native_reading_status"]=="HOLD_NATIVE_CELL"
    assert {q["reason"] for q in hrow["native_holds"]}=={"NATIVE_UNICODE_MAPPING_UNVERIFIED","CENTER_AND_BASELINE_DIFFERENT_ROW"}
    assert r["can_govern_truth"] is False

def test_scan_deskew_invertible_source_shifts():
    a=np.full((240,420),255,dtype=np.uint8)
    for y in range(15,226,20):a[y:y+2,12:408]=0
    for x in (12,130,260,407):a[15:217,x:x+2]=0
    # Generate integer shear with enough margin so no original ink is lost.
    tilt=.014;offsets=np.rint((np.arange(a.shape[1])-(a.shape[1]-1)/2)*tilt).astype(int)
    skew=np.full_like(a,255)
    for x,k in enumerate(offsets):
        if k>=0:skew[k:,x]=a[:a.shape[0]-k,x]
        else:skew[:a.shape[0]+k,x]=a[-k:,x]
    b,r=deskew_ruled_scan(skew)
    assert r["lost_source_ink"]==0 and abs(r["slope"]-tilt)<.003
    assert r["original_pixels_sha256"]==hashlib.sha256(skew.tobytes()).hexdigest()
    assert r["analysis_pixels_sha256"]==hashlib.sha256(b.tobytes()).hexdigest()
    assert r["corrected_projection_score"]>r["baseline_projection_score"]
    assert r["original_y_equals_analysis_y_plus_column_shift"]

if __name__=="__main__":
    for test in (test_merged_rows_and_aligned_glyphs,test_changed_pixels_and_ocr_disagreement_never_authority,test_exact_native_descender_baseline_and_map_hold,test_scan_deskew_invertible_source_shifts):
        test(); print(test.__name__,"PASS")
