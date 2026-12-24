"""Compare tiled TIFF source pixels with independent GDAL decoded bytes.

Freeze the GDAL oracle before actual application intake. Score source-pixel
coverage only: OCR transcriptions are not independently scored here.
"""
import hashlib,json,sqlite3,sys
from pathlib import Path
from tools.run_successor_operation import one
from src.engine.extractors.bounded_tiff import TILE

source,raw,root=map(lambda s:Path(s).resolve(),sys.argv[1:4])
root.mkdir(exist_ok=True)
# GDAL ENVI header declares dimensions and byte band; palette TIFF index
# 0 is black and index 1 white as separately observed using gdalinfo.
header=raw.with_suffix(".hdr").read_text()
import re
def field(name):
    return int(re.search(r"^"+name+r"\s*=\s*(\d+)",header,re.M).group(1))
w,h=field("samples"),field("lines")
assert field("bands")==1 and field("data type")==1 and field("header offset")==0
assert raw.stat().st_size==w*h
translate=bytes([0,255])+bytes(range(2,256))
expected=[]
with raw.open("rb") as f:
    for y in range(0,h,TILE):
        for x in range(0,w,TILE):
            r,b=min(x+TILE,w),min(y+TILE,h)
            digest=hashlib.sha256()
            for row in range(y,b):
                f.seek(row*w+x)
                pixels=f.read(r-x)
                assert len(pixels)==r-x and max(pixels)<=1
                digest.update(pixels.translate(translate))
            expected.append({"tile_id":len(expected)+1,"bbox_px":[x,y,r,b],"source_l8_sha256":digest.hexdigest()})
sha=hashlib.sha256(source.read_bytes()).hexdigest()
oracle={"source":source.name,"sha256":sha,"dimensions":[w,h],"decoder":"GDAL GTiff -> ENVI Byte palette indices, 0 black 1 white","expected_tiles":expected}
(root/"expected.json").write_text(json.dumps(oracle,indent=2)+"\n")
work=root/"mount";work.mkdir()
op=one({"file":source.name,"sha256":sha,"bytes":source.stat().st_size},source.parent,work,"pdfium")
project=next(p for p in work.glob("project_*") if not p.name.endswith("__original"))
with sqlite3.connect(next(project.rglob("*.sqlite3")).resolve().as_uri()+"?mode=ro",uri=True) as db:
    assert db.execute("pragma integrity_check").fetchone()[0]=="ok"
    row=db.execute("select metadata_json from pdf_pages").fetchone()
meta=json.loads(row[0])
receipt=meta["bounded_tiff_receipt"]; regions=meta["ocr_regions"]
actual=[{k:r[k] for k in expected[0]} for r in receipt["tiles"]]
assert actual==expected and receipt["source_sha256"]==sha and receipt["source_pixel_coverage"]==w*h
assert op["archive_exact"] and op["independent_restore_exact"] and op["extraction_status"]=="PARTIAL"
for word in regions["words"]:
    tile=expected[word["tile_id"]-1]["bbox_px"]
    l,t,r,b=word["bbox_px"]
    assert tile[0]<=l<r<=tile[2] and tile[1]<=t<b<=tile[3]
from collections import Counter
result={"operation":op,"exact_source_tiles":len(actual),"expected_tiles":len(expected),
        "exact_visible_pixels":w*h,"ocr_word_regions":len(regions["words"]),
        "ocr_tile_status":dict(Counter(r["ocr_status"] for r in receipt["tiles"])),
        "ocr_accuracy":None,"ocr_scope":"Unverified tile-order review; no independent character/label ground truth, no 95% claim.",
        "receipt":receipt}
(root/"result.json").write_text(json.dumps(result,indent=2)+"\n")
print(json.dumps({k:v for k,v in result.items() if k not in ("receipt","operation")},indent=2))
