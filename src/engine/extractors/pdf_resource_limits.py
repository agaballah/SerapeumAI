"""Shared local PDF source and render budgets.

These checks prevent predictable oversized allocations before renderer calls.
They are not a substitute for OS process isolation of native parsers.
"""
from __future__ import annotations
import math
import os
from src.infra.persistence.windows_paths import io_path

MAX_SOURCE_BYTES = 512 * 1024 * 1024
MAX_PHYSICAL_PAGES = 4096
MAX_RENDER_PIXELS = 40_000_000
MAX_RENDER_EDGE = 20_000
MAX_PAGE_POINTS = 100_000
MAX_TEXT_CHARS = 16 * 1024 * 1024


def check_source_size(path):
    size=os.path.getsize(io_path(path))
    if size<=0 or size>MAX_SOURCE_BYTES:
        raise ValueError("PDF input size exceeds local reader budget; original retained")
    return size


def check_page_count(count):
    if type(count) is not int or not 1<=count<=MAX_PHYSICAL_PAGES:
        raise ValueError("PDF physical page count exceeds local reader budget; original retained")
    return count


def page_dimensions(width,height):
    if not all(isinstance(v,(int,float)) and math.isfinite(v) and 0<v<=MAX_PAGE_POINTS for v in (width,height)):
        raise ValueError("Invalid or excessive PDF page dimensions; source review held")
    return float(width),float(height)


def rect_dimensions(rect):
    x0,y0,x1,y1=map(float,rect)
    if not all(math.isfinite(v) and abs(v)<=MAX_PAGE_POINTS for v in (x0,y0,x1,y1)):
        raise ValueError("Invalid or excessive PDF page frame; source review held")
    return page_dimensions(x1-x0,y1-y0)


def check_render(width,height,scale,*,max_pixels=MAX_RENDER_PIXELS):
    w,h=page_dimensions(width,height)
    if not isinstance(scale,(int,float)) or not math.isfinite(scale) or not 0<scale<=8:
        raise ValueError("PDF render scale exceeds local reader budget")
    # Renderer rounds the device rectangle outward. Reserve two pixels per
    # dimension so nonzero device origins and fractional boundaries are safe.
    x,y=math.ceil(w*scale)+2,math.ceil(h*scale)+2
    if x>MAX_RENDER_EDGE or y>MAX_RENDER_EDGE or x*y>max_pixels:
        raise ValueError("PDF render exceeds local pixel budget; source review held")
    return x,y


def guarded_pixmap(page,*,dpi,max_pixels=MAX_RENDER_PIXELS):
    if type(dpi) is not int or not 1<=dpi<=300:
        raise ValueError("PDF render DPI outside local reader budget")
    w,h=rect_dimensions(page.rect)
    check_render(w,h,dpi/72,max_pixels=max_pixels)
    return page.get_pixmap(dpi=dpi)


def checked_preview_scale(width,height,max_width,max_height,max_scale):
    w,h=page_dimensions(width,height)
    scale=min(max_width/w,max_height/h,max_scale)
    check_render(w,h,scale)
    return scale
