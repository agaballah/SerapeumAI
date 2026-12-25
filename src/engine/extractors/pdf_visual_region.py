"""Bounded read of engineer-selected original PDF pixels in reader worker.

Review-only OCR, not native text or engineering value. No drawing scale.
"""
import math
import hashlib
import subprocess
import pypdfium2
from pypdfium2._helpers.bitmap import PdfPosConv
from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count,check_render
from src.engine.extractors import local_ocr


def read_region(path,sha,op):
    check_source_size(path)
    with pypdfium2.PdfDocument(str(path)) as doc:
        count=check_page_count(len(doc));n=op["page"]
        if not 1<=n<=count:raise IndexError("Exact source page unavailable.")
        pg=doc[n-1]
        try:
            w,h=pg.get_size();crop=list(pg.get_bbox());r=op["region"]
            if not (crop[0]<=r[0]<r[2]<=crop[2] and crop[1]<=r[1]<r[3]<=crop[3]):raise ValueError("Selected region outside original PDF page.")
            conv=PdfPosConv(pg,(0,0,math.ceil(w),math.ceil(h),0))
            pts=[conv.to_bitmap(x,y) for x in (r[0],r[2]) for y in (r[1],r[3])]
            l,t,R,B=max(0,min(x for x,y in pts)),max(0,min(y for x,y in pts)),min(w,max(x for x,y in pts)),min(h,max(y for x,y in pts))
            if not 0<R-l<=420 or not 0<B-t<=300:raise ValueError("Select a smaller readable text region.")
            scale=min(6.,1600/(R-l),1000/(B-t))
            check_render(R-l,B-t,scale,max_pixels=2_000_000)
            bm=pg.render(scale=scale,crop=(l,h-B,w-R,t),may_draw_forms=False)
            try:im=bm.to_pil().convert("RGB").copy()
            finally:bm.close()
        finally:pg.close()
    source_size=list(im.size);raw_hash=hashlib.sha256(im.tobytes()).hexdigest()
    if op["rotation"]:
        oriented=im.rotate(op["rotation"],expand=True);im.close();im=oriented
    result={"schema":"pdf-visual-region-review/v1","source_sha256":sha,"page":n,
            "region_user_points":r,"coordinate_space":"unscaled_original_pdf_user_space",
            "display_crop_points":[l,t,R,B],"pixels_per_display_point":scale,
            "original_crop_rgb_sha256":raw_hash,"original_crop_size_px":source_size,
            "oriented_crop_size_px":list(im.size),"rotation":op["rotation"],"language":op["language"],"psm":op["psm"],
            "status":"OCR_REVIEW_ONLY","authority":"ORIGINAL_PIXELS_UNVERIFIED_OCR","can_govern_truth":False,"can_govern_quantity":False}
    token=local_ocr._worker_languages.set(op["language"])
    try:
        try:
            local_ocr.require_languages(op["language"])
            text,tsv=local_ocr._recognize_text_and_regions(im,op["language"],timeout=12,psm=op["psm"])
            words=local_ocr._parse_regions(tsv,*im.size)
            if len(words)>200 or len(text)>4096:raise ValueError("Selected text region too dense.")
            result.update(text=text.strip(),words=words,ocr_status="UNVERIFIED")
        except (OSError,RuntimeError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as exc:
            result.update(text="",words=[],ocr_status="HOLD",ocr_reason=str(exc)[:200])
        return result,im
    finally:local_ocr._worker_languages.reset(token)
