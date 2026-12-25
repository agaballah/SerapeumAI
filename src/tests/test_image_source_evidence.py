import hashlib
import struct
from unittest.mock import patch
import pytest
from PIL import Image, TiffImagePlugin, ImageSequence
from src.engine.extractors import image_source_evidence as source, local_ocr
from src.engine.extractors.image_extractor import ImageExtractor

@pytest.mark.parametrize("orientation",range(1,9))
@pytest.mark.parametrize("compression",["raw","tiff_lzw","tiff_adobe_deflate"])
def test_native_tiff_coordinates_restored(tmp_path,orientation,compression):
    p=tmp_path/"oriented.tif"
    expected=bytes((x*11)%256 for x in range(7*5*3))
    image=Image.frombytes("RGB",(7,5),expected)
    exif=Image.Exif();exif[274]=orientation
    image.save(p,exif=exif,compression=compression,dpi=(300,200))
    with Image.open(p) as opened:
        receipt=source.before_decode(opened,"TIFF",1,{})
        decoded=source.source_pixels(opened,receipt)
        assert decoded.size==(7,5) and decoded.tobytes()==expected
        assert receipt["authored_orientation"]==orientation
        assert receipt["authored_size_px"]==[7,5]
        assert receipt["decoded_pixel_sha256"]==hashlib.sha256(expected).hexdigest()
        assert receipt["authored_selected_tags"]["282"]=={"numerator":300,"denominator":1}
        assert receipt["coordinate_space"]=="original_image_pixels_top_left"
        assert receipt["physical_drawing_scale"]=="NOT_INFERRED"

def test_png_original_density_palette_and_privacy(tmp_path):
    p=tmp_path/"palette.png"
    im=Image.frombytes("P",(4,2),bytes(range(8)))
    palette=bytes(i%256 for i in range(768));im.putpalette(palette)
    exif=Image.Exif();exif[274]=6;exif[270]="private project path"
    im.save(p,dpi=(300,200),exif=exif,transparency=bytes(range(8)))
    with Image.open(p) as opened:
        r=source.before_decode(opened,"PNG",1,source.container_metadata(p,"PNG"))
        frame=source.source_pixels(opened,r)
    assert r["container_density"]["png_phys_raw"]=={"x":11811,"y":7874,"unit":1}
    assert frame.size==(4,2)
    assert r["decoded_pixel_sha256"]==hashlib.sha256(bytes(range(8))).hexdigest()
    assert r["decoded_palette"]["sha256"]==hashlib.sha256(palette).hexdigest()
    assert r["transparency_table"]["sha256"]==hashlib.sha256(bytes(range(8))).hexdigest()
    assert "private project path" not in repr(r)
    assert r["authored_orientation"]==6

def test_raster_source_record_survives_no_ocr_and_preserves_original(tmp_path):
    p=tmp_path/"source.tiff"
    first=Image.frombytes("L",(3,2),b"\x00\x01\x02\x03\x04\x05")
    second=Image.frombytes("L",(3,2),b"\x06\x07\x08\x09\x0a\x0b")
    first.save(p,save_all=True,append_images=[second])
    original=p.read_bytes()
    with patch.object(local_ocr,"requested_languages",return_value="eng+ara"), \
         patch.object(local_ocr,"recognize_evidence",side_effect=RuntimeError("OCR not run in source-only test")), \
         patch("src.engine.extractors.localized_ocr.needs_review",return_value=False), \
         patch("src.engine.extractors.independent_ocr.independent_image_candidate",return_value=None), \
         patch("src.engine.extractors.numeric_glyph_table_review.source_numeric_glyph_candidate",return_value=None):
        result=ImageExtractor().extract(p)
    assert result.success and result.metadata["partial"]
    assert p.read_bytes()==original
    assert len(result.records)==2
    for i,expected in enumerate((first.tobytes(),second.tobytes()),1):
        m=result.records[i-1]["data"]["metadata"]
        assert m["evidence_quality"]=="OCR_REQUIRED"
        assert m["raster_source_receipt"]["frame"]==i
        assert m["raster_source_receipt"]["decoded_pixel_sha256"]==hashlib.sha256(expected).hexdigest()

def test_orientation_large_hold_never_mislabels_coordinates(tmp_path,monkeypatch):
    p=tmp_path/"large.tif";im=Image.new("RGB",(12,13));exif=Image.Exif();exif[274]=8
    im.save(p,exif=exif)
    monkeypatch.setattr(source,"MAX_ORIENTATION_PIXELS",100)
    with Image.open(p) as opened:
        r=source.before_decode(opened,"TIFF",1,{})
        with pytest.raises(source.ImageSourceHold,match="bounded inverse"):
            source.source_pixels(opened,r)

def test_bmp_signed_native_density(tmp_path):
    p=tmp_path/"source.bmp";Image.new("RGB",(3,2)).save(p,dpi=(254,508))
    assert source.container_metadata(p,"BMP")["bmp_pixels_per_metre_raw"]==[10000,20000]
