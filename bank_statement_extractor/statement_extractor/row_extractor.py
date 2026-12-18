"""Transaction-row extraction: turns page images / text pages / spreadsheets into RawRow objects.

Image pages are cut into a grid first (header band, row rules, fixed SBI column edges) and each
cell is OCR'd on its own, so the Debit / Credit / Cheque columns can never bleed into the
description. Rows are bounded by the printed horizontal rules, so two adjacent transactions
are never merged and a multi-line description always stays in one row.
"""
from __future__ import annotations

import io
import re
import statistics
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

from . import ocr, ocr_vote
from .models import RawRow
from .validation import parse_date

# column edges as fractions of the page width (SBI "Statement of Account" layout)
SBI_COLUMN_EDGES = (0.034, 0.125, 0.218, 0.470, 0.601, 0.720, 0.840, 0.964)
COLUMNS = ("post_date", "value_date", "description", "cheque", "debit", "credit", "balance")
_SUMMARY = re.compile(r"^\s*(BROUGHT\s+FORWARD|OPENING\s+BALANCE|CLOSING\s+BALANCE|TOTAL)", re.I)
_DIGITS, _AMOUNT_CHARS, _DATE_CHARS = "0123456789", "0123456789,.", "0123456789-"


def is_summary_line(text: str) -> bool:
    return bool(_SUMMARY.match(text or ""))


# ---------------------------------------------------------------- geometry
def find_bands(img: Image.Image, probe=0.70, min_len=10):
    w, h = img.size
    px = img.convert("RGB").load()
    x = round(w * probe)
    ys = [y for y in range(h) if px[x, y][2] > px[x, y][1] + 4 and px[x, y][1] > px[x, y][0] + 4]
    groups = []
    for y in ys:
        if groups and y <= groups[-1][-1] + 1:
            groups[-1].append(y)
        else:
            groups.append([y])
    return [(g[0], g[-1]) for g in groups if len(g) >= min_len]


def find_rules(img: Image.Image, top: int, bottom: int, edges=SBI_COLUMN_EDGES):
    w, _ = img.size
    x0, x1 = round(w * edges[0]), round(w * edges[-2])
    pix = img.convert("L").tobytes()
    lut = bytes(1 if v < 245 else 0 for v in range(256))
    runs = []
    for y in range(top + 1, bottom):
        row = pix[y * w + x0:y * w + x1]
        if row.translate(lut).count(b"\x01") >= (x1 - x0) * 0.62:
            if runs and y <= runs[-1][-1] + 1:
                runs[-1].append(y)
            else:
                runs.append([y])
    return [round(statistics.mean(r)) for r in runs if len(r) <= 6]


def page_row_ranges(img: Image.Image):
    bands = find_bands(img)
    if len(bands) < 2:
        return None
    header_bottom, footer_top = bands[0][1], bands[-1][0]
    if footer_top <= header_bottom + 20:
        return None
    cuts = sorted({header_bottom, footer_top, *(r for r in find_rules(img, header_bottom, footer_top)
                                                 if header_bottom + 12 < r < footer_top - 4)})
    return [(a, b) for a, b in zip(cuts, cuts[1:]) if b - a > 14]


# ---------------------------------------------------------------- OCR page
def _cell(img, top, bottom, i, edges=SBI_COLUMN_EDGES, inset=3):
    w = img.width
    return img.crop((round(w * edges[i]) + inset, top + inset, round(w * edges[i + 1]) - inset, bottom - 2))


def _ocr_row(img: Image.Image, top: int, bottom: int, page: int, idx: int, exe: str, want_image=True) -> RawRow:
    row = RawRow(page=page, row_on_page=idx, method="ocr")
    conf = {}

    def read(col, psm, whitelist=None, scale=4, binarize=None):
        cell = _cell(img, top, bottom, COLUMNS.index(col))
        if not ocr.has_ink(cell):
            return None
        return ocr.run(cell, psm=psm, whitelist=whitelist, scale=scale, executable=exe, binarize=binarize)

    for col, chars in (("post_date", _DATE_CHARS), ("value_date", _DATE_CHARS)):
        r = read(col, 7, chars)
        row.__dict__[col] = r.text.strip() if r else ""
        conf[col] = r.confidence if r else None
        alt = read(col, 7, chars, scale=3)
        row.date_alt[col] = alt.text.strip() if alt else ""
    d = read("description", 6)
    conf["description"] = d.confidence if d else None
    if d:
        cands = [d.text, read("description", 6, scale=3).text]
        status = ocr_vote.resolve(cands)
        if status[1] != "agree":           # disagreement or unparseable: run four more differently-scaled passes
            cands += [read("description", 6, scale=5).text, read("description", 6, scale=4, binarize=150).text,
                      read("description", 6, scale=3, binarize=175).text, read("description", 4, scale=4).text,
                      read("description", 6, scale=6).text, read("description", 4, scale=3, binarize=160).text]
            status = ocr_vote.resolve(cands)
        row.description, row.ocr_vote, row.description_alt = status
        row.description_candidates = cands
    for col, chars in (("cheque", _DIGITS), ("debit", _AMOUNT_CHARS), ("credit", _AMOUNT_CHARS)):
        r = read(col, 7, chars)
        row.__dict__[col] = r.text.strip() if r else ""
        conf[col] = r.confidence if r else None
        alt = read(col, 7, chars, scale=3)
        row.amount_alt[col] = alt.text.strip() if alt else ""
    # Balance: only read if the column is not blacked out (redacted copies) and the text is a clean amount
    bal_cell = _cell(img, top, bottom, 6)
    if ocr.has_ink(bal_cell) and ocr.dark_fraction(bal_cell) < 0.08:
        r = ocr.run(bal_cell, psm=7, whitelist=_AMOUNT_CHARS + "CrDr ", executable=exe)
        row.balance = r.text.strip()
        conf["balance"] = r.confidence
    row.cell_conf = conf
    if want_image:
        buf = io.BytesIO()
        w = img.width
        img.crop((round(w * SBI_COLUMN_EDGES[0]), top, round(w * SBI_COLUMN_EDGES[6]), bottom)).save(buf, "PNG", optimize=True)
        row.image_png = buf.getvalue()
    return row


def extract_image_page(img: Image.Image, page: int, exe: str, pool: ThreadPoolExecutor, want_images=True):
    ranges = page_row_ranges(img)
    if ranges is None:
        raise ocr.OcrError(f"Page {page}: no table header/footer could be detected, so rows were not guessed.")
    futures = [pool.submit(_ocr_row, img, a, b, page, i + 1, exe, want_images) for i, (a, b) in enumerate(ranges)]
    rows = [f.result() for f in futures]
    return [r for r in rows if (r.description or r.debit or r.credit or r.post_date) and not is_summary_line(r.description)]


# ---------------------------------------------------------------- text pages
_ALIASES = {
    "post_date": ("post date", "txn date", "transaction date", "date"),
    "value_date": ("value date",),
    "description": ("description", "narration", "particulars", "details"),
    "cheque": ("cheque no reference", "cheque no", "cheque number", "chq no", "reference", "ref no"),
    "debit": ("debit", "withdrawal", "withdrawals"),
    "credit": ("credit", "deposit", "deposits"),
    "balance": ("balance", "closing balance"),
}


def _norm_header(v):
    return re.sub(r"[^a-z0-9]+", " ", str(v or "").lower()).strip()


def header_map(values):
    out = {}
    for i, v in enumerate(values or []):
        h = _norm_header(v)
        for field, names in _ALIASES.items():
            if h in names and field not in out:
                out[field] = i
    return out


def extract_text_page(page, page_no: int) -> list[RawRow]:
    """Selectable-text pages: use the ruled table that pdfplumber detects (column-aware)."""
    rows, header, n = [], None, 0
    for table in page.extract_tables() or []:
        for values in table:
            cand = header_map(values)
            if "description" in cand and ("credit" in cand or "debit" in cand):
                header = cand
                continue
            if not header:
                continue
            get = lambda f: (values[header[f]] if f in header and header[f] < len(values) else "") or ""
            desc = re.sub(r"\r\n?", "\n", str(get("description"))).strip()
            if not (desc or get("debit") or get("credit")) or is_summary_line(desc):
                continue
            n += 1
            rows.append(RawRow(page=page_no, row_on_page=n, method="text",
                               post_date=str(get("post_date")).strip(), value_date=str(get("value_date")).strip(),
                               description=desc, cheque=str(get("cheque")).strip(), debit=str(get("debit")).strip(),
                               credit=str(get("credit")).strip(), balance=str(get("balance")).strip()))
    return rows


# ---------------------------------------------------------------- Excel
def extract_excel(path: str) -> list[RawRow]:
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True, read_only=True)
    rows, n = [], 0
    for ws in wb.worksheets:
        header = None
        for r_no, values in enumerate(ws.iter_rows(values_only=True), 1):
            if header is None:
                cand = header_map(values)
                if "description" in cand and ("credit" in cand or "debit" in cand):
                    header = cand
                continue
            if not values or not any(v not in (None, "") for v in values):
                continue
            get = lambda f: values[header[f]] if f in header and header[f] < len(values) and values[header[f]] is not None else ""
            desc = str(get("description")).replace("\r\n", "\n").strip()
            if is_summary_line(desc) or not (desc or get("debit") or get("credit")):
                continue
            n += 1
            fmt = lambda v: v.strftime("%d-%m-%Y") if hasattr(v, "strftime") else str(v).strip()
            rows.append(RawRow(page=1, row_on_page=n, method="excel", post_date=fmt(get("post_date")),
                               value_date=fmt(get("value_date")), description=desc, cheque=str(get("cheque")).strip(),
                               debit=str(get("debit")).strip(), credit=str(get("credit")).strip(),
                               balance=str(get("balance")).strip(), source_row=r_no))
    wb.close()
    return rows


def merge_page_break(previous_rows: list, page_rows: list) -> list:
    """A description can run over a page break. If the first row of a new page has a description but no
    dates, no amounts and no cheque number, it is the tail of the previous page's last row: append it
    there (and note it) instead of inventing a transaction."""
    if previous_rows and page_rows:
        first = page_rows[0]
        if first.description and not (parse_date(first.post_date) or parse_date(first.value_date)
                                      or first.debit or first.credit or first.cheque):
            last = previous_rows[-1]
            last.description = (last.description.rstrip("\n") + "\n" + first.description).strip()
            last.notes.append(f"description continued from page {first.page}")
            return page_rows[1:]
    return page_rows
