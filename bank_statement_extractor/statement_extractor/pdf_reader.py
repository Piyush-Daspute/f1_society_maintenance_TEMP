"""PDF reading component: detects selectable text vs scanned pages, renders image pages."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os

import pdfplumber
import pypdfium2

from . import ocr, row_extractor
from .models import RawRow

MIN_TEXT_CHARS = 80           # a page with fewer characters than this is treated as an image
RENDER_SCALE = 2.1            # ~150 dpi, matching the scan resolution of the supplied statement


def classify_pages(path: str) -> list[str]:
    """'text' for pages with a usable text layer, otherwise 'image'."""
    kinds = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            kinds.append("text" if len(page.chars or []) >= MIN_TEXT_CHARS else "image")
    return kinds


def read_pdf(path: str, progress=None, want_images=True, workers: int | None = None) -> tuple[list[RawRow], dict]:
    kinds = classify_pages(path)
    meta = {"pages": len(kinds), "text_pages": kinds.count("text"), "image_pages": kinds.count("image")}
    exe = ocr.find_tesseract() if "image" in kinds else None
    rows: list[RawRow] = []
    rendered = pypdfium2.PdfDocument(path)
    try:
        with pdfplumber.open(path) as plumber, ThreadPoolExecutor(max_workers=workers or max(2, (os.cpu_count() or 2))) as pool:
            for i, kind in enumerate(kinds):
                page_rows: list[RawRow] = []
                if kind == "text":
                    page_rows = row_extractor.extract_text_page(plumber.pages[i], i + 1)
                if not page_rows and (kind == "image" or not page_rows):
                    exe = exe or ocr.find_tesseract()
                    img = rendered[i].render(scale=RENDER_SCALE).to_pil().convert("RGB")
                    page_rows = row_extractor.extract_image_page(img, i + 1, exe, pool, want_images)
                    if kind == "text":
                        meta.setdefault("text_pages_ocr_fallback", []).append(i + 1)
                page_rows = row_extractor.merge_page_break(rows, page_rows)
                rows.extend(page_rows)
                if progress:
                    progress(i + 1, len(kinds), f"Page {i + 1} of {len(kinds)}: {len(page_rows)} rows")
    finally:
        rendered.close()
    return rows, meta
