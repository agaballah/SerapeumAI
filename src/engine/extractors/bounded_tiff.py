"""Strict bounded source read for oversized classic, uncompressed bilevel TIFFs.

The normal Pillow decoder and its decompression guard are unchanged. This
fallback accepts only proven raw strips, never general compressed TIFF data.
Coordinates are original top-left source pixels. OCR is review-only.
"""
from __future__ import annotations

import hashlib
import os
import struct
import time

from PIL import Image
from src.engine.extractors import local_ocr

MAX_PIXELS = 500_000_000
MAX_FILE_BYTES = 128 * 1024 * 1024
TILE = 2048
MAX_STRIPS = 4096


class UnsupportedRawTiff(ValueError):
    pass


def _require(condition, reason):
    if not condition:
        raise UnsupportedRawTiff(reason)


def _read_at(stream, offset, count, size):
    _require(0 <= offset <= size and 0 <= count <= size-offset, "TIFF range outside source")
    stream.seek(offset)
    result = stream.read(count)
    _require(len(result) == count, "Truncated TIFF source")
    return result


def inspect(stream):
    size = os.fstat(stream.fileno()).st_size
    _require(8 <= size <= MAX_FILE_BYTES, "TIFF source byte budget exceeded")
    header = _read_at(stream, 0, 8, size)
    _require(header[:2] in (b"II", b"MM"), "Unknown TIFF byte order")
    endian = "<" if header[:2] == b"II" else ">"
    magic, ifd = struct.unpack(endian+"HI", header[2:])
    _require(magic == 42 and ifd >= 8 and ifd % 2 == 0, "Only classic TIFF supported")
    n, = struct.unpack(endian+"H", _read_at(stream, ifd, 2, size))
    _require(1 <= n <= 128, "TIFF directory entry budget exceeded")
    table = _read_at(stream, ifd+2, 12*n+4, size)
    _require(table[-4:] == b"\0"*4, "Multiple TIFF frames held")
    metadata = [(0,8), (ifd, ifd+2+len(table))]
    tags = {}
    resolution = {}
    seen = set()
    numeric = {256,257,258,259,262,266,273,274,277,278,279,284,296,317,338,339}
    incompatible = {322,323,324,325,330,34665,34853}
    for i in range(n):
        raw = table[i*12:(i+1)*12]
        tag, kind, count = struct.unpack(endian+"HHI", raw[:8])
        _require(tag not in seen, "Duplicate TIFF tag")
        seen.add(tag)
        _require(tag not in incompatible, "Tiled or nested TIFF directory held")
        # Validate every external value's range, even if it is not consumed.
        widths = {1:1,2:1,3:2,4:4,5:8,6:1,7:1,8:2,9:4,10:8,11:4,12:8,13:4}
        _require(kind in widths and 0 < count <= 1_000_000, "TIFF unsupported metadata field")
        length = widths[kind]*count
        if length > 4:
            offset, = struct.unpack(endian+"I",raw[8:12])
            _require(offset >= 8 and offset+length <= size, "TIFF metadata range outside source")
            metadata.append((offset,offset+length))
        if tag in (282,283):
            _require(kind==5 and count==1,"Unsupported TIFF resolution declaration")
            num,den=struct.unpack(endian+"II",_read_at(stream,offset,length,size))
            resolution[str(tag)]={"numerator":num,"denominator":den}
        if tag not in numeric:
            continue
        _require(kind in (3,4) and count <= MAX_STRIPS, "TIFF numeric tag unsupported")
        payload = raw[8:8+length] if length <= 4 else _read_at(stream,offset,length,size)
        tags[tag] = struct.unpack(endian+str(count)+("H" if kind==3 else "I"),payload)
    def scalar(tag,default=None):
        value=tags.get(tag,(default,))
        _require(len(value)==1 and value[0] is not None,"Missing or invalid TIFF scalar")
        return value[0]
    if 296 in tags:
        _require(len(tags[296])==1,"Invalid TIFF resolution unit declaration")
    width,height=scalar(256),scalar(257)
    _require(0 < width <= 50_000 and 0 < height <= 50_000 and width*height <= MAX_PIXELS, "TIFF source pixel budget exceeded")
    photo=scalar(262)
    _require(scalar(258,1)==1 and scalar(259,1)==1 and photo in (0,1) and scalar(266,1)==1
             and scalar(274,1)==1 and scalar(277,1)==1 and scalar(284,1)==1
             and scalar(317,1)==1 and 338 not in tags and scalar(339,1)==1,
             "Only uncompressed, single-sample, MSB-first, top-left bilevel TIFF supported")
    rows_per_strip=scalar(278,height)
    _require(rows_per_strip>0,"Invalid TIFF strip height")
    offsets,counts=tags.get(273,()),tags.get(279,())
    expected=(height+rows_per_strip-1)//rows_per_strip
    _require(expected==len(offsets)==len(counts)<=MAX_STRIPS,"TIFF strip inventory mismatch")
    stride=(width+7)//8
    ranges=[]
    for i,(offset,count) in enumerate(zip(offsets,counts)):
        rows=min(rows_per_strip,height-i*rows_per_strip)
        _require(count==rows*stride and offset>=8 and offset+count<=size,"Invalid raw TIFF strip extent")
        ranges.append((offset,offset+count))
    spans=sorted(ranges+metadata)
    _require(all(a[1]<=b[0] for a,b in zip(spans,spans[1:])),"Overlapping TIFF source ranges")
    return {"width":width,"height":height,"photometric":photo,"row_stride":stride,
            "rows_per_strip":rows_per_strip,"strip_offsets":list(offsets),"strip_byte_counts":list(counts),
            "source_bytes":size,"byte_order":header[:2].decode("ascii"),
            "authored_orientation":tags.get(274,(None,))[0],
            "authored_resolution":{**resolution,**({"296":tags[296][0]} if 296 in tags else {})}}


def tiles(stream,info):
    w,h=info["width"],info["height"]
    rps,stride=info["rows_per_strip"],info["row_stride"]
    for y in range(0,h,TILE):
        for x in range(0,w,TILE):
            tw,th=min(TILE,w-x),min(TILE,h-y)
            row_bytes=(tw+7)//8
            buf=bytearray()
            for row in range(y,y+th):
                strip,inside=divmod(row,rps)
                offset=info["strip_offsets"][strip]+inside*stride+x//8
                buf.extend(_read_at(stream,offset,row_bytes,info["source_bytes"]))
            im=Image.frombytes("1",(tw,th),bytes(buf),"raw","1" if info["photometric"]==1 else "1;I")
            # Digest visible L pixels (not padding bits) for direct replay.
            gray=im.convert("L")
            box=[x,y,x+tw,y+th]
            yield box,gray,hashlib.sha256(gray.tobytes()).hexdigest()


def extract_review(path,lang,*,budget_seconds=85):
    start=time.monotonic()
    deadline=start+budget_seconds
    receipts,words,texts=[],[],[]
    language_error=None
    try:
        local_ocr.require_languages(lang)
    except Exception as exc:
        language_error=str(exc)[:200]
    with open(path,"rb") as stream:
        info=inspect(stream)
        stream.seek(0)
        source_digest=hashlib.file_digest(stream,"sha256").hexdigest() if hasattr(hashlib,"file_digest") else _sha_stream(stream)
        for i,(box,gray,digest) in enumerate(tiles(stream,info),1):
            receipt={"tile_id":i,"bbox_px":box,"source_l8_sha256":digest,"ocr_status":"NOT_RUN"}
            receipts.append(receipt)
            extrema=gray.getextrema()
            if extrema[0]==extrema[1]:
                receipt["ocr_status"]="CONSTANT_PIXEL_TILE"
                continue
            left=deadline-time.monotonic()
            if language_error:
                receipt.update(ocr_status="LANGUAGE_UNAVAILABLE",reason=language_error)
            elif left<1 or len(words)>=10000 or sum(len(t) for t in texts)>=2_000_000:
                receipt["ocr_status"]="OCR_BUDGET_HOLD"
            else:
                try:
                    text,tsv=local_ocr._recognize_text_and_regions(gray,lang,timeout=min(6,left),psm=11)
                    if not text.strip():
                        receipt["ocr_status"]="NO_OCR_TEXT"
                        continue
                    found=local_ocr._parse_regions(tsv,gray.width,gray.height)
                    if len(words)+len(found)>10000 or sum(len(t) for t in texts)+len(text)>2_000_000:
                        receipt["ocr_status"]="OCR_OUTPUT_BUDGET_HOLD"
                        continue
                    for word in found:
                        l,t,r,b=word["bbox_px"]
                        word["bbox_px"]=[l+box[0],t+box[1],r+box[0],b+box[1]]
                        word["tile_id"]=i
                    words.extend(found)
                    texts.append(text.strip())
                    receipt.update(ocr_status="OCR_UNVERIFIED",word_count=len(found))
                except Exception as exc:
                    receipt.update(ocr_status="OCR_TILE_HOLD",reason=str(exc)[:200])
    return (info,{"status":"RAW_BILEVEL_TIFF_TILED_REVIEW_ONLY","source_sha256":source_digest,
                 "tile_edge_px":TILE,"source_pixel_coverage":sum((r["bbox_px"][2]-r["bbox_px"][0])*(r["bbox_px"][3]-r["bbox_px"][1]) for r in receipts),
                 "tiles":receipts,"source_original_unchanged":True,
                 "reading_order":"TILE_ORDER_ONLY; boundary text may be clipped; engineering truth not inferred"},
                "\n\n".join(texts),words)


def _sha_stream(stream):
    stream.seek(0)
    h=hashlib.sha256()
    for part in iter(lambda:stream.read(1024*1024),b""):
        h.update(part)
    return h.hexdigest()
