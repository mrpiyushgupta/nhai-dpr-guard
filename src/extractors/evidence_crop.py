"""Renders cropped, highlighted PDF page snippets for visual evidence verification."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

import pymupdf as fitz


def render_highlighted_pdf_crop(
    pdf_path: str | Path,
    page_no_1based: int,
    search_terms: List[str],
    dpi: int = 150,
) -> Optional[bytes]:
    """Returns PNG bytes of a cropped PDF page region with search_terms highlighted."""
    path = Path(pdf_path)
    if not path.exists() or path.suffix.lower() != ".pdf" or page_no_1based < 1:
        return None
    try:
        doc = fitz.open(str(path))
        if page_no_1based > len(doc):
            doc.close()
            return None
        page = doc[page_no_1based - 1]
        rects: List[fitz.Rect] = []
        for term in search_terms:
            clean = str(term or "").strip()
            if len(clean) < 2:
                continue
            hits = page.search_for(clean)
            if hits:
                rects.extend(hits[:4])
                break

        if rects:
            for r in rects:
                annot = page.add_highlight_annot(r)
                annot.set_colors(stroke=(1.0, 0.85, 0.15))
                annot.update()
            union = rects[0]
            for r in rects[1:]:
                union |= r
            # Pad around highlighted region
            page_rect = page.rect
            clip = fitz.Rect(
                max(page_rect.x0, union.x0 - 60),
                max(page_rect.y0, union.y0 - 90),
                min(page_rect.x1, union.x1 + 260),
                min(page_rect.y1, union.y1 + 110),
            )
            pix = page.get_pixmap(dpi=dpi, clip=clip)
        else:
            # Render top portion of page if exact substring wasn't matched
            page_rect = page.rect
            clip = fitz.Rect(page_rect.x0, page_rect.y0, page_rect.x1, min(page_rect.y1, page_rect.y0 + page_rect.height * 0.55))
            pix = page.get_pixmap(dpi=120, clip=clip)

        png_bytes = pix.tobytes("png")
        doc.close()
        return png_bytes
    except Exception:
        return None
