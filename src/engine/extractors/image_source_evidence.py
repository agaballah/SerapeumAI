"""Literal raster source receipts, separate from any OCR or drawing interpretation.

Decoded pixels describe the coordinate system used by OCR, not a substitute for
the archived original compressed bytes. Only engineering-relevant metadata is
copied; arbitrary EXIF strings, GPS, embedded profiles and comments stay in the
original archive. No inferred drawing scale or units.
"""
from __future__ import annotations

import hashlib
import struct
import math
from PIL import Image

MAX_ORIENTATION_PIXELS = 16_000_000
HASH_CHUNK_BYTES = 1024 * 1024
MAX_HEADER_SCAN = 1024 * 1024

class ImageSourceHold(ValueError):
    pass

def _literal(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if hasattr(value, "numerator") and hasattr(value, "denominator"):
        return {"numerator": int(value.numerator), "denominator": int(value.denominator)}
    if isinstance(value, tuple) and len(value) <= 16:
        return [_literal(x) for x in value]
    return None

def container_metadata(path, fmt):
    """Read bounded original non-private physical pixel-density declarations."""
    with open(path, "rb") as stream:
        if fmt == "BMP":
            data=stream.read(54)
            if len(data)>=46 and data[:2]==b"BM" and struct.unpack_from("<I",data,14)[0]>=40:
                x,y=struct.unpack_from("<ii",data,38)
                return {"bmp_pixels_per_metre_raw":[x,y]}
        elif fmt == "PNG":
            if stream.read(8)!=b"\x89PNG\r\n\x1a\n":
                return {}
            while stream.tell()+8<=MAX_HEADER_SCAN:
                header=stream.read(8)
                if len(header)!=8:break
                size,kind=struct.unpack(">I4s",header)
                if kind in (b"IDAT",b"IEND") or size>MAX_HEADER_SCAN-stream.tell()-4:
                    break
                if kind==b"pHYs" and size==9:
                    value=stream.read(9)
                    if len(value)==9:
                        x,y,unit=struct.unpack(">IIB",value)
                        return {"png_phys_raw":{"x":x,"y":y,"unit":unit}}
                    break
                stream.seek(size+4,1)
    return {}

def before_decode(frame, fmt, frame_number, container):
    native={}
    tags=getattr(frame,"tag_v2",None)
    if tags is not None:
        for tag in (256,257,258,259,262,266,274,277,282,283,284,296,317,338,339):
            if tag in tags:
                native[str(tag)]=_literal(tags[tag])
    else:
        exif=frame.getexif()
        for tag in (274,282,283,296):
            if tag in exif:
                native[str(tag)]=_literal(exif[tag])
    orientation=native.get("274")
    size=[native.get("256",frame.width),native.get("257",frame.height)]
    if not all(type(x) is int and x>0 for x in size):
        raise ImageSourceHold("Invalid authored raster dimensions")
    if orientation is not None and (type(orientation) is not int or orientation not in range(1,9)):
        raise ImageSourceHold("Unrecognized authored orientation")
    density={}
    if "dpi" in frame.info:
        density["decoder_reported_dpi"]=_literal(frame.info["dpi"])
    for key in ("jfif_density","jfif_unit"):
        if key in frame.info:
            density[key]=_literal(frame.info[key])
    return {"schema":"serapeum.raster.source/v1","frame":frame_number,"format":fmt,
            "authored_size_px":size,"authored_orientation":orientation,
            "authored_selected_tags":native,"container_density":dict(container),
            "decoder_density":density,"source_mode_before_decode":frame.mode,
            "coordinate_space":"original_image_pixels_top_left",
            "source_original_unchanged":True,"physical_drawing_scale":"NOT_INFERRED"}

def source_pixels(frame, receipt):
    """Preserve native file orientation. TIFF decoders may auto-transpose."""
    source_size=tuple(receipt["authored_size_px"]);orientation=receipt["authored_orientation"]
    fmt=receipt["format"]
    if fmt=="TIFF" and orientation not in (None,1):
        if source_size[0]*source_size[1]>MAX_ORIENTATION_PIXELS:
            raise ImageSourceHold("Oriented TIFF exceeds bounded inverse transform; raw archive retained")
        frame.load()
        # Pillow 11.3 and 13.0 remove the orientation after applying it.
        if getattr(frame,"tag_v2",{}).get(274) is not None:
            raise ImageSourceHold("TIFF decoder orientation behavior not established")
        expected=(source_size[::-1] if orientation in (5,6,7,8) else source_size)
        if frame.size!=expected:
            raise ImageSourceHold("TIFF orientation transform dimensions disagree")
        inverse={2:Image.Transpose.FLIP_LEFT_RIGHT,3:Image.Transpose.ROTATE_180,
                 4:Image.Transpose.FLIP_TOP_BOTTOM,5:Image.Transpose.TRANSPOSE,
                 6:Image.Transpose.ROTATE_90,7:Image.Transpose.TRANSVERSE,
                 8:Image.Transpose.ROTATE_270}[orientation]
        frame=frame.transpose(inverse)
        receipt["decoder_orientation_disposition"]="TIFF_DECODER_TRANSPOSE_EXACTLY_REVERSED"
    else:
        frame.load()
        receipt["decoder_orientation_disposition"]="SOURCE_PIXEL_AXES_RETAINED"
    if frame.size!=source_size:
        raise ImageSourceHold("Decoded frame does not match authored pixel axes")
    # Bounded bands of full-width rows: no second whole-image byte buffer.
    bands=len(frame.getbands())
    # Pillow modes can use four bytes per sample (I/F), even with one band.
    rows=max(1,HASH_CHUNK_BYTES//max(1,frame.width*max(4,bands*4)))
    h=hashlib.sha256();n=0
    for start in range(0,frame.height,rows):
        chunk=frame.crop((0,start,frame.width,min(start+rows,frame.height))).tobytes()
        h.update(chunk);n+=len(chunk)
    receipt.update(decoded_mode=frame.mode,decoded_size_px=list(frame.size),
                   decoded_pixel_sha256=h.hexdigest(),decoded_pixel_byte_count=n,
                   pixel_digest_layout="PILLOW_MODE_ROW_MAJOR_PACKED_TOP_LEFT",
                   status="DECODED_SOURCE_COORDINATE_RECEIPT")
    if frame.palette is not None and frame.mode in ("P","PA"):
        mode,payload=frame.palette.getdata()
        if isinstance(payload,(bytes,bytearray)):
            receipt["decoded_palette"]={"mode":mode,"bytes":len(payload),"sha256":hashlib.sha256(payload).hexdigest()}
    transparency=frame.info.get("transparency")
    if isinstance(transparency,bytes):
        receipt["transparency_table"]={"bytes":len(transparency),"sha256":hashlib.sha256(transparency).hexdigest()}
    elif transparency is not None:
        receipt["transparency_literal"]=_literal(transparency)
    if fmt in ("PNG","WEBP") and getattr(frame,"is_animated",False):
        receipt["frame_storage_disposition"]="DECODED_COMPOSITED_CANVAS; RAW_ANIMATION_FRAME_LAYOUT_HELD"
    return frame
