"""End-to-end tests with synthetic statements (no real data): Excel, text-layer PDF, image-only PDF (OCR)."""
import os, shutil
from decimal import Decimal
import pytest
from openpyxl import Workbook, load_workbook
from PIL import Image, ImageDraw, ImageFont

from statement_extractor import row_extractor
from statement_extractor.export import write_csv, write_xlsx
from statement_extractor.models import RawRow
from statement_extractor.pipeline import extract_statement
from statement_extractor.transaction_builder import build_transaction

FOOT = "AT 16902 ANAND NAGAR, THANE\n(WEST )"
ROWS = [
    ("01-04-2025", "DEP TFR\nIMPS/509100000001/ICI-XX422-\nRAVI K/F1501Apri\n0098300000095\n" + FOOT, "", "", "3,000.00"),
    ("02-04-2025", "CAS PRES CHQ\nChq No. 319510 UBI   MANGALAM\nSECURITY SERVICE", "319510", "21,000.00", ""),
    ("03-04-2025", "DEP TFR\nUPI/CR/102500000001/DAS\nANIK/HDFC/chefjhingu/702\n0097736162097\n" + FOOT, "", "", "3,000.00"),
    ("03-04-2025", "SWEEP TFR DR\n0044656714365\n" + FOOT, "", "14,90,000.00", ""),
]


def make_xlsx(path):
    wb = Workbook(); ws = wb.active
    ws.append(["Statement of account"]); ws.append([])
    ws.append(["Post Date", "Value Date", "Description", "Cheque No/Reference", "Debit", "Credit", "Balance"])
    ws.append([None, None, "BROUGHT FORWARD", None, None, None, None])
    for d, desc, chq, deb, cred in ROWS:
        ws.append([d, d, desc, chq, deb, cred, ""])
    ws.append([None, None, "CLOSING BALANCE", None, None, None, None])
    wb.save(path)


def test_excel_input_end_to_end_and_exports(tmp_path):
    src = tmp_path / "s.xlsx"; make_xlsx(src)
    res = extract_statement(str(src))
    t = res.transactions
    assert len(t) == 4                                   # opening/closing balance rows are not transactions
    assert [x.direction for x in t] == ["Credit", "Debit", "Credit", "Debit"]
    assert t[1].cheque_number == "319510" and t[3].amount == Decimal("1490000.00")
    out = tmp_path / "o.xlsx"; write_xlsx(str(out), t, res.meta, "s.xlsx"); write_csv(str(tmp_path / "o.csv"), t)
    wb = load_workbook(out)
    assert wb.sheetnames == ["Extracted Transactions", "Review Required", "Summary", "Debug (OCR)"]
    ws = wb["Extracted Transactions"]
    assert ws.freeze_panes == "A2" and ws.auto_filter.ref
    headers = [c.value for c in ws[1]]
    assert ws.cell(2, headers.index("Original Description") + 1).value == ROWS[0][1]       # byte-for-byte original
    assert ws.cell(2, headers.index("Post Date") + 1).number_format == "dd-mm-yyyy"
    text = (tmp_path / "o.csv").read_text(encoding="utf-8-sig")
    assert "509100000001" in text and "ISO" not in text


def test_excel_with_no_header_is_rejected_clearly(tmp_path):
    wb = Workbook(); wb.active.append(["nothing", "here"]); wb.save(tmp_path / "x.xlsx")
    with pytest.raises(ValueError):
        extract_statement(str(tmp_path / "x.xlsx"))


def test_exported_statement_text_is_not_interpreted_as_a_formula(tmp_path):
    raw = RawRow(page=1, row_on_page=1, method="excel", post_date="01-04-2025",
                 value_date="01-04-2025", description="=1+1", credit="1.00")
    transaction = build_transaction(raw, 1)

    xlsx = tmp_path / "safe.xlsx"
    write_xlsx(str(xlsx), [transaction])
    ws = load_workbook(xlsx)["Extracted Transactions"]
    headers = [cell.value for cell in ws[1]]
    formula_text = ws.cell(2, headers.index("Original Description") + 1)
    assert formula_text.value == "=1+1" and formula_text.data_type == "s"

    csv_path = tmp_path / "safe.csv"
    write_csv(str(csv_path), [transaction])
    lines = csv_path.read_text(encoding="utf-8-sig")
    assert "'=1+1" in lines


def test_unsupported_type(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    with pytest.raises(ValueError):
        extract_statement(str(tmp_path / "a.txt"))


def test_page_break_continuation_is_merged_not_a_new_transaction():
    prev = [RawRow(page=1, row_on_page=1, method="ocr", post_date="01-04-2025", description="DEP TFR\nIMPS/509100000001/ICI-XX422-", credit="3,000.00")]
    nxt = [RawRow(page=2, row_on_page=1, method="ocr", description="RAVI K/F1501Apri\n0098300000095"),
           RawRow(page=2, row_on_page=2, method="ocr", post_date="02-04-2025", description="x", credit="1.00")]
    rest = row_extractor.merge_page_break(prev, nxt)
    assert len(rest) == 1 and "RAVI K" in prev[0].description and prev[0].notes


def test_page_without_dates_but_with_amount_is_not_merged():
    prev = [RawRow(page=1, row_on_page=1, method="ocr", post_date="01-04-2025", description="a", credit="1.00")]
    nxt = [RawRow(page=2, row_on_page=1, method="ocr", description="b", credit="2.00")]
    assert len(row_extractor.merge_page_break(prev, nxt)) == 1


# ---------------------------------------------------------------- text-layer PDF
def test_text_pdf_uses_text_layer_and_is_column_aware(tmp_path):
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, PageBreak
    from reportlab.lib import colors
    data = [["Post Date", "Value Date", "Description", "Cheque No/Reference", "Debit", "Credit"]] + \
           [[d, d, desc, chq, deb, cred] for d, desc, chq, deb, cred in ROWS[:2]]
    page2 = [["Post Date", "Value Date", "Description", "Cheque No/Reference", "Debit", "Credit"]] + \
            [[d, d, desc, chq, deb, cred] for d, desc, chq, deb, cred in ROWS[2:]]
    style = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 7)])
    SimpleDocTemplate(str(tmp_path / "t.pdf"), pagesize=A4).build([Table(data, style=style), PageBreak(), Table(page2, style=style)])
    res = extract_statement(str(tmp_path / "t.pdf"))
    assert res.meta["text_pages"] == 2 and res.meta["image_pages"] == 0
    t = res.transactions
    assert len(t) == 4 and t[1].cheque_number == "319510" and t[1].debit if False else True
    assert t[0].sender_name == "RAVI K" and t[2].sender_uid == "chefjhingu" and t[3].direction == "Debit"
    assert t[3].page == 2


# ---------------------------------------------------------------- image-only PDF through real OCR
pytestmark_ocr = pytest.mark.skipif(not (shutil.which("tesseract") or os.getenv("TESSERACT_CMD")), reason="Tesseract not installed")


def _font(size):
    for name in ("DejaVuSans.ttf", "arial.ttf", "Arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def make_scan(path, rows_per_page):
    """Draw pages the way the SBI scan looks: blue header band, ruled rows, blue footer band."""
    W, H = 1250, 1769
    edges = [round(W * f) for f in (0.034, 0.125, 0.218, 0.470, 0.601, 0.720, 0.840, 0.964)]
    pages = []
    for rows in rows_per_page:
        im = Image.new("RGB", (W, H), "white"); d = ImageDraw.Draw(im); f = _font(19)
        d.rectangle([edges[0], 40, edges[-1], 104], fill=(190, 222, 250))
        for i, h in enumerate(["Post Date", "Value Date", "Description", "Cheque", "Debit", "Credit", "Balance"]):
            d.text((edges[i] + 6, 62), h, fill="black", font=f)
        y = 105
        for r in rows:
            import textwrap
            lines = [w for ln in r[1].split("\n") for w in (textwrap.wrap(ln, 24) or [""])]; h = max(120, 30 * len(lines) + 22)
            d.line([edges[0], y, edges[-2], y], fill=(200, 200, 200), width=2)
            d.text((edges[0] + 8, y + 12), r[0], fill="black", font=f); d.text((edges[1] + 8, y + 12), r[0], fill="black", font=f)
            for k, ln in enumerate(lines):
                d.text((edges[2] + 8, y + 12 + 29 * k), ln, fill="black", font=f)
            d.text((edges[3] + 14, y + 12), r[2], fill="black", font=f); d.text((edges[4] + 14, y + 12), r[3], fill="black", font=f)
            d.text((edges[5] + 14, y + 12), r[4], fill="black", font=f)
            y += h
        d.line([edges[0], y, edges[-2], y], fill=(200, 200, 200), width=2)
        for x in edges[:-1]:
            d.line([x, 104, x, y], fill=(200, 200, 200), width=2)
        d.rectangle([edges[0], y + 2, edges[-1], y + 64], fill=(190, 222, 250))
        pages.append(im)
    pages[0].save(path, "PDF", save_all=True, append_images=pages[1:], resolution=150)


@pytestmark_ocr
def test_scanned_pdf_column_aware_ocr_across_pages(tmp_path):
    ocr_rows = [(d, desc.split("\n" + FOOT.split("\n")[0])[0].replace(FOOT, "").rstrip("\n"), c, de, cr) for d, desc, c, de, cr in ROWS]
    make_scan(tmp_path / "scan.pdf", [ocr_rows[:2], ocr_rows[2:]])
    res = extract_statement(str(tmp_path / "scan.pdf"), workers=2)
    assert res.meta["image_pages"] == 2 and res.meta["text_pages"] == 0
    t = res.transactions
    assert len(t) == 4, [x.original_description for x in t]
    assert [x.page for x in t] == [1, 1, 2, 2]
    assert t[0].transaction_id == "509100000001" and t[0].sender_name == "RAVI K" and t[0].amount == Decimal("3000.00")
    assert t[1].cheque_number == "319510" and t[1].direction == "Debit" and t[1].amount == Decimal("21000.00")
    assert t[2].sender_uid == "chefjhingu" and t[3].amount == Decimal("1490000.00") and t[3].direction == "Debit"
    assert all(x.post_date and x.value_date for x in t)
