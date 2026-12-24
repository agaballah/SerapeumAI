from types import SimpleNamespace
from PIL import Image
from src.engine.extractors.pdf_extractor import _dominant_scan_dpi,_sparse_pdf_review
from src.engine.extractors import local_ocr


def test_density_only_for_high_resolution_dominant_scan():
    page=SimpleNamespace(rect=(0,0,612,792),get_image_info=lambda:[{"bbox":(0,0,612,792),"width":2550,"height":3300}])
    assert _dominant_scan_dpi(page)==300
    page.get_image_info=lambda:[{"bbox":(0,0,612,792),"width":1275,"height":1650}]
    assert _dominant_scan_dpi(page) is None
    page.get_image_info=lambda:[{"bbox":(0,0,100,100),"width":2000,"height":2000}]
    assert _dominant_scan_dpi(page) is None


def test_sparse_review_preserves_source_box_and_primary_canvas(monkeypatch):
    from src.infra.adapters.pdfium_page_reader import PdfiumRaster
    page=SimpleNamespace(rect=(0,0,24,24),get_image_info=lambda:[{"bbox":(0,0,24,24),"width":100,"height":100}],
                         get_pixmap=lambda dpi:PdfiumRaster(Image.new("RGB",(100,100),"white")))
    tsv="level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n5\t1\t1\t1\t1\t1\t20\t30\t20\t20\t90\t875\n"
    monkeypatch.setattr(local_ocr,"_recognize_text_and_regions",lambda *a,**k:("875",tsv))
    c=_sparse_pdf_review(page,"eng+ara",(50,50))
    assert c["authority"]=="OCR_REVIEW_ONLY" and c["status"]=="UNVERIFIED"
    assert c["languages"]=="eng" and c["psm"]==11
    assert c["words"][0]["source_render_bbox_px"]==[20,30,40,50]
    assert c["words"][0]["bbox_px"]==[10,15,20,25]
