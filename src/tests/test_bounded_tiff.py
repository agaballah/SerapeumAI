import hashlib
import struct
from pathlib import Path
from unittest.mock import patch

import pytest
from PIL import Image

from src.engine.extractors import bounded_tiff
from src.engine.extractors.image_extractor import ImageExtractor


def fixture(path, *, endian="<", photo=1, compression=1, offset_delta=0, next_ifd=0, orientation=1):
    # Independent classic TIFF fixture with odd width, two separate strips
    # and one final short strip. Data is authored as fixed bits, no decoder.
    width,height,rps=13,5,2
    raw=[bytes([0x8f,0x80]),bytes([0x01,0xf8]),bytes([0x55,0x50]),
         bytes([0xaa,0xa8]),bytes([0xff,0xf8])]
    # Out-of-line LONG arrays following raw data, then a single IFD.
    pixels=b"".join(raw); offsets=[8,12,16]; counts=[4,4,2]
    array_location=8+len(pixels); count_location=array_location+12
    ifd=count_location+12
    tags=[(256,4,1,width),(257,4,1,height),(258,3,1,1),(259,3,1,compression),
          (262,3,1,photo),(273,4,3,array_location),(274,3,1,orientation),(277,3,1,1),
          (278,4,1,rps),(279,4,3,count_location)]
    table=struct.pack(endian+"H",len(tags))
    for tag,kind,count,value in tags:
        table+=struct.pack(endian+"HHI",tag,kind,count)
        table+=struct.pack(endian+"H",value)+b"\0\0" if kind==3 else struct.pack(endian+"I",value)
    table+=struct.pack(endian+"I",next_ifd)
    path.write_bytes((b"II" if endian=="<" else b"MM")+struct.pack(endian+"HI",42,ifd)+pixels+
                     struct.pack(endian+"3I",offsets[0]+offset_delta,*offsets[1:])+struct.pack(endian+"3I",*counts)+table)
    expected=bytes((255 if ((row[x//8]>>(7-x%8))&1)==photo else 0) for row in raw for x in range(width))
    return expected


@pytest.mark.parametrize("endian,photo",[("<",0),("<",1),(">",0),(">",1)])
def test_bit_values_odd_width_multistrip(tmp_path,endian,photo):
    p=tmp_path/"source.tif";expected=fixture(p,endian=endian,photo=photo)
    with p.open("rb") as s:
        info=bounded_tiff.inspect(s)
        [(box,gray,digest)]=list(bounded_tiff.tiles(s,info))
    assert box==[0,0,13,5]
    assert gray.tobytes()==expected
    assert digest==hashlib.sha256(expected).hexdigest()
    with Image.open(p) as img:
        assert img.convert("L").tobytes()==expected


@pytest.mark.parametrize("kwargs",[{"compression":5},{"offset_delta":1},{"next_ifd":100},{"orientation":2}])
def test_unsafe_or_unsupported_sources_hold(tmp_path,kwargs):
    p=tmp_path/"source.tif";fixture(p,**kwargs)
    with p.open("rb") as s,pytest.raises(bounded_tiff.UnsupportedRawTiff):
        bounded_tiff.inspect(s)


def test_guard_preserved_and_source_pixels_mapped(tmp_path):
    p=tmp_path/"source.tiff";fixture(p)
    original_guard=Image.MAX_IMAGE_PIXELS
    word={"text":"12","bbox_px":[1,1,3,3],"confidence_raw":90.0}
    with patch.object(Image,"open",side_effect=Image.DecompressionBombError("oversized")), \
         patch.object(bounded_tiff.local_ocr,"require_languages"), \
         patch.object(bounded_tiff.local_ocr,"_recognize_text_and_regions",return_value=("12","tsv")), \
         patch.object(bounded_tiff.local_ocr,"_parse_regions",return_value=[word]):
        res=ImageExtractor().extract(p)
    assert Image.MAX_IMAGE_PIXELS==original_guard
    assert res.success and res.metadata["partial"]
    meta=res.records[0]["data"]["metadata"]
    assert meta["bounded_tiff_receipt"]["source_sha256"]==hashlib.sha256(p.read_bytes()).hexdigest()
    assert meta["bounded_tiff_receipt"]["source_pixel_coverage"]==65
    assert meta["ocr_regions"]["words"][0]["tile_id"]==1


def test_non_tiff_guard_never_bypassed(tmp_path):
    p=tmp_path/"source.png"
    with patch.object(Image,"open",side_effect=Image.DecompressionBombError("oversized")):
        out=ImageExtractor().extract(p)
    assert not out.success
