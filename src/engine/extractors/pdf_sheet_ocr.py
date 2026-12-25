"""Bounded whole-sheet sparse text *navigation* observations (not extraction acceptance)."""
import hashlib
import math
import subprocess
from src.engine.extractors import local_ocr
from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count,check_render

def read_sheet(path,sha,op):
    import pypdfium2
    from pypdfium2._helpers.bitmap import PdfPosConv
    check_source_size(path)
    with pypdfium2.PdfDocument(str(path)) as doc:
        count=check_page_count(len(doc))
        if not 1<=op["page"]<=count:raise ValueError("Exact source page unavailable.")
        pg=doc[op["page"]-1]
        try:
            w,h=pg.get_size()
            scale=150/72
            # Same nominal 150 DPI presentation as existing full-page OCR.
            # Do not silently downsample detailed large sheets.
            check_render(w,h,scale,max_pixels=24_000_000)
            bitmap=pg.render(scale=scale)
            try:
                im=bitmap.to_pil().convert("RGB").copy()
                conv=PdfPosConv(pg,(0,0,im.width,im.height,0))
                frame=list(pg.get_bbox())
                result={"schema":"pdf-sheet-ocr-navigation/v1","source_sha256":sha,
                        "page":op["page"],"language":op["language"],"psm":11,"render_dpi":150,
                        "render_size_px":list(im.size),"render_rgb_sha256":hashlib.sha256(im.tobytes()).hexdigest(),
                        "page_bbox":frame,"rotation":pg.get_rotation(),"status":"OCR_REVIEW_ONLY",
                        "can_govern_truth":False,"can_govern_quantity":False,"lines":[]}
                token=local_ocr._worker_languages.set(op["language"])
                try:
                    local_ocr.require_languages(op["language"])
                    _,tsv=local_ocr._recognize_text_and_regions(im,op["language"],timeout=25,psm=11)
                    words=local_ocr._parse_regions(tsv,*im.size)
                    from collections import defaultdict
                    groups=defaultdict(list)
                    for word in words:groups[(word["block"],word["paragraph"],word["line"])].append(word)
                    if len(groups)>2500:raise ValueError("Whole-sheet OCR line budget exceeded.")
                    total_chars=0
                    for group in groups.values():
                        text=" ".join(q["text"] for q in group)
                        total_chars+=len(text)
                        if len(text)>4096 or total_chars>200000:raise ValueError("Whole-sheet OCR text budget exceeded.")
                        box=[min(q["bbox_px"][0] for q in group),min(q["bbox_px"][1] for q in group),
                             max(q["bbox_px"][2] for q in group),max(q["bbox_px"][3] for q in group)]
                        pts=[conv.to_page(x,y) for x in (box[0],box[2]) for y in (box[1],box[3])]
                        r=[min(p[0] for p in pts),min(p[1] for p in pts),max(p[0] for p in pts),max(p[1] for p in pts)]
                        if not all(math.isfinite(x) for x in r):raise ValueError("OCR location unavailable.")
                        r=[max(frame[0],r[0]),max(frame[1],r[1]),min(frame[2],r[2]),min(frame[3],r[3])]
                        if r[0]>=r[2] or r[1]>=r[3]:raise ValueError("OCR location outside original.")
                        result["lines"].append({"literal":text,"bbox_px":box,"bbox_user_points":r})
                except (OSError,RuntimeError,ValueError,TypeError,KeyError,subprocess.SubprocessError) as exc:
                    result.update(status="HOLD",reason=str(exc)[:200],lines=[])
                finally:local_ocr._worker_languages.reset(token)
                return result
            finally:
                if 'im' in locals():im.close()
                bitmap.close()
        finally:pg.close()
