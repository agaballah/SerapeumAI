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
    discover_selected_grid, native_cells, review_cell_readings, deskew_ruled_scan, discover_scan_grid,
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


def test_scan_two_axis_grid_preserves_every_pixel_and_row():
    original=np.full((600,1100),255,dtype=np.uint8)
    for y in range(20,581,20):original[y:y+2,20:1080]=0
    for x in (20,205,650,850,1078):original[20:582,x:x+2]=0
    for y in range(20,561,20):original[y+5:y+14,70:74]=0
    def shear(a,slope):
        h,w=a.shape;out=np.full_like(a,255)
        for x,k in enumerate(np.rint((np.arange(w)-(w-1)/2)*slope).astype(int)):
            if k>=0:out[k:,x]=a[:h-k,x]
            else:out[:h+k,x]=a[-k:,x]
        return out
    # Both axes are slightly skewed in the original. Boundary margin
    # correction must not manufacture any missing rule or lose source ink.
    skew=shear(shear(original,.009).T,-.009).T.copy()
    analysis,grid,receipt=discover_scan_grid(skew)
    assert receipt["schema"]=="scan-ruled-table-two-shear/v1"
    assert receipt["all_original_pixels_round_trip"] and receipt["lost_source_ink"]==0
    assert np.count_nonzero(analysis<170)==np.count_nonzero(skew<170)
    assert len(grid["rows"])==28 and all(len(r["cells"])==4 for r in grid["rows"])
    pad=receipt["padding"];dy=receipt["row_shear"]["column_y_shifts"];dx=receipt["column_shear_transposed"]["column_y_shifts"]
    for y,x in ((0,0),(10,100),(300,500),(599,1099)):
        X=x+pad;Y=y+pad-dy[X];xx=X-dx[Y]
        assert analysis[Y,xx]==skew[y,x]


def test_native_scan_receipt_rejects_wrong_crop_and_authority():
    from copy import deepcopy
    from src.engine.extractors.pdf_ruled_table import validate_table_receipt
    a=table();h,w=a.shape;sha=hashlib.sha256(a.tobytes()).hexdigest()
    op={"page":1,"region":[0,0,w/2,h/2],"language":"eng"}
    receipt={"schema":"pdf-selected-ruled-table/v1","source_sha256":sha,"physical_page":1,
             "region_user_points":op["region"],"display_crop_points":[0,0,w/2,h/2],
             "source_page_bbox":op["region"],"language":"eng","pixels_per_display_point":4.0,
             "source_pixels_sha256":sha,"analysis_pixels_sha256":sha,"deskew":None,
             "native_text_manifest":{"source_sha256":sha,"page_no":1,"characters":0},
             "native_scan_image_frame":{"schema":"pdf-single-native-bilevel-image/v1",
                 "image_width":w,"image_height":h,"image_bounds_user_points":op["region"],
                 "original_image_pixels_sha256":sha,"source_crop_pixels":[0,0,w,h],
                 "source_crop_pixels_sha256":sha,"source_pixel_origin":"TOP_LEFT","native_image_only":True},
             "status":"TABLE_OCR_HELD","ocr_hold":"Synthetic test","native":None,"ocr":None,
             "grid":discover_selected_grid(a),"can_govern_truth":False}
    validate_table_receipt(receipt,op,sha)
    bad=deepcopy(receipt);bad["native_scan_image_frame"]["source_crop_pixels"][0]=1
    with raises(ValueError,match="does not bind"):validate_table_receipt(bad,op,sha)
    bad=deepcopy(receipt);bad["can_govern_truth"]=True
    with raises(ValueError,match="receipt invalid"):validate_table_receipt(bad,op,sha)
    bad=deepcopy(receipt);bad["native_scan_image_frame"]["image_width"]=10000;bad["native_scan_image_frame"]["image_height"]=10000
    with raises(ValueError,match="Invalid embedded scan geometry"):validate_table_receipt(bad,op,sha)


def test_independent_table_cell_receipt_never_promotes_candidate():
    # Optional reviewer dependency is already source-only. Skip importing it
    # when OpenCV is unavailable, but exercise the exact receipt validation
    # itself with a fake recognition callback and deterministic line stub.
    import copy
    from unittest.mock import patch
    from src.engine.extractors import ruled_cell_ocr_review as rr
    a=table();g=discover_selected_grid(a)
    e=[]
    for row in g["rows"]:
        for c in row["cells"]:
            x,y,X,Y=c["bbox"];e.append({"row":row["row"],"column":c["column"],"bbox":c["bbox"],
                "source_crop_sha256":hashlib.sha256(a[y:Y,x:X].tobytes()).hexdigest()})
    with patch.object(rr,"_line_boxes",lambda q:([[0,0,q.shape[1],q.shape[0]]],"WHOLE_CELL_REVIEW")):
        review=rr.review_cells(a,e,lambda _:("candidate",.99))
    rr.validate_receipt(review,e,a)
    assert not review["can_govern_truth"] and all(r["authority"]=="OCR_REVIEW_ONLY" for r in review["rows"])
    bad=copy.deepcopy(review);bad["rows"][0]["lines"][0]["bbox"][0]-=1
    with raises(ValueError,match="source receipt mismatch"):rr.validate_receipt(bad,e,a)
    bad=copy.deepcopy(review);bad["rows"][0]["can_govern_truth"]=True
    with raises(ValueError,match="identity or authority"):rr.validate_receipt(bad,e,a)
    bad=copy.deepcopy(review);bad["rows"][0]["source_crop_sha256"]="0"*64
    with raises(ValueError,match="identity or authority"):rr.validate_receipt(bad,e,a)
    from src.engine.extractors.pdf_ruled_table import validate_table_receipt
    from src.engine.extractors.rapid_ocr_worker import PINS,VERSIONS
    h,w=a.shape;sha=hashlib.sha256(a.tobytes()).hexdigest()
    op={"page":1,"region":[0,0,w/2,h/2],"language":"eng"}
    receipt={"schema":"pdf-selected-ruled-table/v1","source_sha256":sha,"physical_page":1,
             "region_user_points":op["region"],"display_crop_points":[0,0,w/2,h/2],
             "source_page_bbox":op["region"],"language":"eng","pixels_per_display_point":4.0,
             "source_pixels_sha256":sha,"analysis_pixels_sha256":sha,"deskew":None,
             "native_text_manifest":{"source_sha256":sha,"page_no":1,"characters":0},
             "native_scan_image_frame":{"schema":"pdf-single-native-bilevel-image/v1",
                 "image_width":w,"image_height":h,"image_bounds_user_points":op["region"],
                 "original_image_pixels_sha256":sha,"source_crop_pixels":[0,0,w,h],
                 "source_crop_pixels_sha256":sha,"source_pixel_origin":"TOP_LEFT","native_image_only":True},
             "status":"TABLE_OCR_REVIEW_ONLY","native":None,"ocr":review_cell_readings(a,g,lambda _:["a","b"]),
             "independent_cell_review":{**review,"status":"UNVERIFIED_SOURCE_REVIEW","model_sha256":PINS,"engine_versions":VERSIONS},
             "can_govern_truth":False}
    validate_table_receipt(receipt,op,sha)
    bad=copy.deepcopy(receipt);bad["independent_cell_review"]["model_sha256"]={}
    with raises(ValueError,match="provenance mismatch"):validate_table_receipt(bad,op,sha)
    bad=copy.deepcopy(receipt);bad["independent_cell_review"]["rows"][0]["lines"][0]["bbox"][0]-=1
    with raises(ValueError,match="outside exact source cell"):validate_table_receipt(bad,op,sha)

def test_faint_neutral_rule_geometry_preserves_source_and_rejects_color_only():
    from PIL import Image
    a=np.full((160,600,3),255,dtype=np.uint8)
    for y in (8,56,104,152):
        for x in range(8,592,5):
            a[y:y+2,x:x+5]=220
            a[y+1,x:x+2]=255
            a[y,x+2:x+5]=255
    for x in (8,200,400,590):
        a[8:154,x:x+2]=0
    gray=np.asarray(Image.fromarray(a).convert("L"))
    original=a.copy()
    g=discover_selected_grid(gray,scan_rules=True,faint_scan_rgb=a)
    assert len(g["rows"])==3 and all(len(r["cells"])==3 for r in g["rows"])
    assert np.array_equal(a,original) and g["faint_rule_evidence"]["source_rgb_sha256"]==hashlib.sha256(original.tobytes()).hexdigest()
    bad=a.copy()
    # A red revision stroke is not a neutral source rule.
    bad[56:58,11:590]=[180,0,0]
    bg=np.asarray(Image.fromarray(bad).convert("L"))
    altered=discover_selected_grid(bg,scan_rules=True,faint_scan_rgb=bad)
    assert len(altered["rows"])<len(g["rows"]) and altered["faint_rule_evidence"]["chromatic_pixels_excluded_from_grid"]>0
    assert any(r["status"]=="CHROMATIC_SOURCE_MARK_REVIEW_REQUIRED" and not r["cells"] for r in altered["rows"])
    with raises(ValueError,match="Exact corresponding RGB"):discover_selected_grid(gray,scan_rules=True,faint_scan_rgb=bad)

def test_native_rgb_rotation_receipt_rejects_wrong_source_frame():
    from PIL import Image
    from copy import deepcopy
    from src.engine.extractors.pdf_ruled_table import validate_table_receipt,_rotated_source_box
    a=table()
    rgb=np.asarray(Image.fromarray(a).convert("RGB"))
    h,w=a.shape
    sha=hashlib.sha256(a.tobytes()).hexdigest(); rgbsha=hashlib.sha256(rgb.tobytes()).hexdigest()
    # Original image is rotated 270 degrees by PDF page metadata.
    iw,ih=h,w
    op={"page":1,"region":[0,0,iw/2,ih/2],"language":"eng"}
    g=discover_selected_grid(a,scan_rules=True,faint_scan_rgb=rgb)
    receipt={"schema":"pdf-selected-ruled-table/v1","source_sha256":sha,"physical_page":1,
             "region_user_points":op["region"],"display_crop_points":[0,0,ih/2,iw/2],
             "source_page_bbox":op["region"],"language":"eng","pixels_per_display_point":4.0,
             "source_pixels_sha256":sha,"analysis_pixels_sha256":sha,"deskew":None,
             "native_text_manifest":{"source_sha256":sha,"page_no":1,"characters":0,"rotation":270},
             "native_scan_image_frame":{"schema":"pdf-single-native-rgb-image/v1",
                 "image_width":iw,"image_height":ih,"image_bounds_user_points":op["region"],
                 "original_image_rgb_sha256":rgbsha,"source_crop_pixels":[0,0,iw,ih],
                 "source_crop_pixels_sha256":sha,"source_crop_rgb_sha256":rgbsha,
                 "source_pixel_origin":"TOP_LEFT","native_image_only":True,"display_rotation":270,
                 "rotated_source_crop_pixels":[0,0,w,h],"no_resampling":True,"gray_projection":"PIL_RGB_TO_L"},
             "status":"TABLE_OCR_HELD","ocr_hold":"Synthetic test","native":None,"ocr":None,
             "grid":g,"can_govern_truth":False}
    assert _rotated_source_box([10,20,30,40],100,200,270)==[20,70,40,90]
    assert _rotated_source_box([10,20,30,40],100,200,90)==[160,10,180,30]
    validate_table_receipt(receipt,op,sha)
    for key,val in (("display_rotation",90),("rotated_source_crop_pixels",[1,0,w,h]),
                    ("source_crop_rgb_sha256","0"*64)):
        bad=deepcopy(receipt);bad["native_scan_image_frame"][key]=val
        with raises(ValueError,match="RGB"):validate_table_receipt(bad,op,sha)

if __name__=="__main__":
    for test in (test_merged_rows_and_aligned_glyphs,test_changed_pixels_and_ocr_disagreement_never_authority,test_exact_native_descender_baseline_and_map_hold,test_scan_deskew_invertible_source_shifts,test_scan_two_axis_grid_preserves_every_pixel_and_row,test_native_scan_receipt_rejects_wrong_crop_and_authority,test_independent_table_cell_receipt_never_promotes_candidate,test_faint_neutral_rule_geometry_preserves_source_and_rejects_color_only,test_native_rgb_rotation_receipt_rejects_wrong_source_frame):
        test(); print(test.__name__,"PASS")
