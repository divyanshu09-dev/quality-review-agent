"""PDF page rendering + text-box location for visual highlighting.

Renders PDF pages as PNGs and locates text bounding boxes using PyMuPDF,
so the frontend can draw absolutely-positioned highlight overlays on the
rendered page image. Adapted from the Pocket Lint pattern.
"""

import functools

import fitz  # PyMuPDF
from typing import Optional, Tuple

RENDER_DPI = 150
SCALE = RENDER_DPI / 72.0  # px per PDF point


@functools.lru_cache(maxsize=32)
def render_page_png(pdf_path: str, page_index: int) -> bytes:
    """Render a 0-indexed page to PNG bytes at RENDER_DPI."""
    doc = fitz.open(pdf_path)
    pix = doc[page_index].get_pixmap(dpi=RENDER_DPI)
    return pix.tobytes("png")


@functools.lru_cache(maxsize=32)
def page_size_px(pdf_path: str, page_index: int) -> Tuple[int, int]:
    """Return (width, height) in rendered pixels for a 0-indexed page."""
    doc = fitz.open(pdf_path)
    r = doc[page_index].rect
    return round(r.width * SCALE), round(r.height * SCALE)


def page_count(pdf_path: str) -> int:
    """Return total number of pages in the PDF."""
    doc = fitz.open(pdf_path)
    return len(doc)


def _find_box_points(page: fitz.Page, anchor_text: str):
    """Return (x0, top, x1, bottom) in PDF points for anchor_text on a page.

    Uses PyMuPDF's native text search first, then falls back to the first token.
    Returns None if not found.
    """
    anchor = anchor_text.strip()
    if not anchor:
        return None

    matches = page.search_for(anchor)
    if matches:
        rect = matches[0]
        return rect.x0, rect.y0, rect.x1, rect.y1

    first_token = anchor.split()[0] if anchor.split() else ""
    if first_token and first_token != anchor:
        matches = page.search_for(first_token)
        if matches:
            rect = matches[0]
            return rect.x0, rect.y0, rect.x1, rect.y1

    return None


def locate_text(pdf_path: str, page_1indexed: int, anchor_text: str) -> Optional[dict]:
    """Locate anchor_text on a 1-indexed page; return a px-space box dict.

    Returns {x, y, w, h, page} in rendered-image pixels, ready for an
    absolutely-positioned overlay div on the frontend.
    """
    if not anchor_text:
        return None

    idx = page_1indexed - 1
    doc = fitz.open(pdf_path)
    if idx < 0 or idx >= len(doc):
        return None

    box = _find_box_points(doc[idx], anchor_text)
    if not box:
        return None

    x0, top, x1, bottom = box
    pad = 3  # points of breathing room
    return {
        "x": round((x0 - pad) * SCALE),
        "y": round((top - pad) * SCALE),
        "w": round((x1 - x0 + 2 * pad) * SCALE),
        "h": round((bottom - top + 2 * pad) * SCALE),
        "page": page_1indexed,
    }
