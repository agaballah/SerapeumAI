"""Opt-in PDFium candidate for the extraction path; never a silent fallback."""
from __future__ import annotations

from dataclasses import dataclass
from src.engine.extractors.pdf_resource_limits import check_source_size,check_page_count,check_render,checked_preview_scale


@dataclass(frozen=True)
class PdfiumRaster:
    image: object

    def tobytes(self, format: str) -> bytes:
        from io import BytesIO

        out = BytesIO()
        self.image.save(out, format=format.upper())
        return out.getvalue()

    def save(self, path) -> None:
        self.image.save(path)


class PdfiumPage:
    def __init__(self, page, raw):
        self._page = page
        self._raw = raw

    @property
    def rect(self):
        width, height = self._page.get_size()
        # Presentation canvas in point units, top-left origin; not MediaBox coordinates.
        return (0.0, 0.0, width, height)

    @property
    def rotation(self):
        return self._page.get_rotation()

    def get_native_text(self):
        text_page = self._page.get_textpage()
        try:
            return text_page.get_text_range().replace("\r\n", "\n").strip()
        finally:
            text_page.close()

    def get_drawing_markers(self, pdf_page, source_sha, page_no):
        from src.engine.extractors.pdf_drawing_markers import capture_pdfium_drawing_markers
        return capture_pdfium_drawing_markers(self._page,self._raw,pdf_page,source_sha,page_no)

    def get_image_info(self):
        return list(self._page.get_objects(filter=[self._raw.FPDF_PAGEOBJ_IMAGE]))

    def get_drawings(self):
        return list(self._page.get_objects(filter=[self._raw.FPDF_PAGEOBJ_PATH]))

    def get_pixmap(self, *, dpi: int):
        if not 1 <= dpi <= 300:
            raise ValueError("PDF candidate render DPI outside 1–300")
        width, height = self._page.get_size()
        check_render(width,height,dpi/72)
        bitmap = self._page.render(scale=dpi / 72.0)
        try:
            return PdfiumRaster(bitmap.to_pil().convert("RGB").copy())
        finally:
            bitmap.close()

    def close(self):
        self._page.close()


class PdfiumDocument:
    def __init__(self, path):
        import pypdfium2
        import pypdfium2.raw

        check_source_size(path)
        self._doc = pypdfium2.PdfDocument(path)
        try:check_page_count(len(self._doc))
        except Exception:
            self._doc.close();raise
        self._raw = pypdfium2.raw

    def __getitem__(self, index):
        return PdfiumPage(self._doc[index], self._raw)

    @property
    def metadata(self):
        return {key[:1].lower() + key[1:]: value for key, value in self._doc.get_metadata_dict().items()}

    def close(self):
        self._doc.close()


def iter_native_text_pages(path):
    """Yield text by physical page from the given caller-verified original."""
    import pypdfium2

    check_source_size(path)
    with pypdfium2.PdfDocument(path) as doc:
        for index in range(check_page_count(len(doc))):
            page = doc[index]
            try:
                text_page = page.get_textpage()
                try:
                    yield text_page.get_text_range()
                finally:
                    text_page.close()
            finally:
                page.close()


def render_reference_preview(path, page_no, *, max_width=540, max_height=460):
    """Return a detached image and page count for an exact one-based page."""
    import pypdfium2

    if type(page_no) is not int or page_no < 1:
        raise ValueError("Invalid preview page")
    if not 1 <= max_width <= 1024 or not 1 <= max_height <= 1024:
        raise ValueError("Invalid preview bounds")
    check_source_size(path)
    with pypdfium2.PdfDocument(path) as doc:
        count = check_page_count(len(doc))
        if page_no > count:
            raise IndexError(f"Page {page_no} unavailable; exact archived PDF has {count} pages")
        page = doc[page_no - 1]
        try:
            width, height = page.get_size()
            bitmap = page.render(scale=checked_preview_scale(width,height,max_width,max_height,2.0))
            try:
                return bitmap.to_pil().convert("RGB").copy(), count
            finally:
                bitmap.close()
        finally:
            page.close()


def candidate_native_text_regions(path, *, max_pages: int, max_regions: int = 100_000):
    """Native PDFium rectangle anchors, not MuPDF glyph-run equivalents."""
    import math
    import pypdfium2

    if max_pages < 0 or max_regions < 1:
        raise ValueError("Invalid PDF text region bounds")
    records = []
    total = 0
    check_source_size(path)
    with pypdfium2.PdfDocument(path) as doc:
        for index in range(min(check_page_count(len(doc)), max_pages)):
            page = doc[index]
            try:
                text_page = page.get_textpage()
                try:
                    count = text_page.count_rects()
                    total += count
                    if count < 0 or total > max_regions:
                        raise ValueError("Native PDF text region budget exceeded")
                    regions = []
                    for i in range(count):
                        left, bottom, right, top = text_page.get_rect(i)
                        if not all(map(math.isfinite, (left, bottom, right, top))) or not left < right or not bottom < top:
                            continue
                        text = text_page.get_text_bounded(left, bottom, right, top).strip()
                        if text:
                            regions.append({"text": text, "bbox": [left, bottom, right, top]})
                finally:
                    text_page.close()
                if regions:
                    records.append({"page_index": index, "page_rotation": page.get_rotation(),
                                    "page_bbox": list(page.get_bbox()), "regions": regions,
                                    "coordinate_space": "pdf_user_points_bottom_left",
                                    "representation": "pdfium_native_text_rectangles_review_only"})
            finally:
                page.close()
    return records
