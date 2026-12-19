"""Export component: Excel workbook (4 sheets) and CSV."""
from __future__ import annotations

import csv
import collections
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from .scoring import confidence_label

INR = '[>=10000000]##\\,##\\,##\\,##0.00;[>=100000]##\\,##\\,##0.00;##,##0.00'
DATE = "dd-mm-yyyy"

# (header, accessor, width, kind)
COLUMNS = [
    ("Row #", lambda t: t.row_number, 6, "int"),
    ("Page", lambda t: t.page, 6, "int"),
    ("Post Date", lambda t: t.post_date, 12, "date"),
    ("Value Date", lambda t: t.value_date, 12, "date"),
    ("Original Description", lambda t: t.original_description, 46, "wrap"),
    ("Statement Category", lambda t: t.statement_category, 20, "text"),
    ("Payment Type", lambda t: t.payment_type, 15, "text"),
    ("Name Role", lambda t: t.name_role, 11, "text"),
    ("Sender Name", lambda t: t.sender_name, 28, "text"),
    ("Sender UID", lambda t: t.sender_uid, 18, "text"),
    ("Bank / IFSC", lambda t: t.ifsc or t.bank_code, 14, "text"),
    ("Bank Name (inferred)", lambda t: t.bank_name, 22, "text"),
    ("Account Identifier", lambda t: t.account_identifier, 17, "text"),
    ("Transaction ID", lambda t: t.transaction_id, 20, "text"),
    ("Transaction ID Type", lambda t: t.transaction_id_type, 11, "text"),
    ("Cheque Number", lambda t: t.cheque_number, 12, "text"),
    ("Cheque Number Source", lambda t: t.cheque_source, 22, "text"),
    ("Amount (Rs)", lambda t: t.amount, 14, "money"),
    ("Direction", lambda t: t.direction, 9, "text"),
    ("Balance (Rs)", lambda t: t.balance, 14, "money"),
    ("Flat (possible)", lambda t: t.flat_number, 9, "text"),
    ("Flat Confidence", lambda t: t.flat_confidence, 10, "text"),
    ("Purpose", lambda t: t.purpose, 18, "text"),
    ("Remark", lambda t: t.remark, 24, "text"),
    ("Other Details", lambda t: "; ".join(t.other_details), 40, "wrap"),
    ("Candidate References", lambda t: "\n".join(t.candidate_references), 44, "wrap"),
    ("Extraction Status", lambda t: t.status, 20, "text"),
    ("Confidence Score", lambda t: t.confidence, 10, "float"),
    ("Confidence", lambda t: confidence_label(t.confidence), 10, "text"),
    ("Review Notes", lambda t: " | ".join(i.message for i in t.issues if i.severity != "info"), 50, "wrap"),
    ("Parser Notes", lambda t: " | ".join(i.message for i in t.issues if i.severity == "info"), 40, "wrap"),
    ("Manually Corrected", lambda t: ", ".join(t.edited_fields) if t.edited_fields else "", 16, "text"),
    ("Normalized Description", lambda t: t.normalized_description, 40, "wrap"),
]
TEXT_ID_HEADERS = {"Transaction ID", "Cheque Number", "Account Identifier", "Flat (possible)"}
FILL = {"Successful": "E2F0D9", "Partial": "FFF2CC", "Requires manual review": "F8CBAD"}
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
THIN = Side(style="thin", color="D0D0D0")


def _cell_value(t, accessor, kind):
    v = accessor(t)
    if kind == "money" and v is not None:
        return float(v)
    return v if v not in (None, "") else None


def _write_table(ws, headers, rows, widths):
    ws.append(headers)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), HEAD_FILL
        c.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    for r in rows:
        ws.append(r)
        for cell in ws[ws.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.row_dimensions[1].height = 32


def _style_rows(ws, headers, kinds, statuses, status_col):
    for r_idx, row in enumerate(ws.iter_rows(min_row=2), 0):
        status = statuses[r_idx]
        for c_idx, cell in enumerate(row):
            kind = kinds[c_idx]
            cell.alignment = Alignment(wrap_text=kind == "wrap", vertical="top")
            if kind == "date":
                cell.number_format = DATE
            elif kind == "money":
                cell.number_format = INR
            elif kind == "float":
                cell.number_format = "0.00"
            elif headers[c_idx] in TEXT_ID_HEADERS:
                cell.number_format = "@"      # keep leading zeros (e.g. cheque 000096) and long ids intact
            cell.border = Border(bottom=THIN)
        if status_col is not None:
            row[status_col].fill = PatternFill("solid", fgColor=FILL.get(status, "FFFFFF"))


def suggestions(t) -> str:
    return " | ".join(i.suggestion for i in t.issues if i.suggestion and i.severity != "info")


def write_xlsx(path: str, transactions: list, meta: dict | None = None, source_name: str = ""):
    meta = meta or {}
    wb = Workbook()
    ws = wb.active
    ws.title = "Extracted Transactions"
    headers = [c[0] for c in COLUMNS]
    rows = []
    for t in transactions:
        row = []
        for h, acc, _, kind in COLUMNS:
            v = _cell_value(t, acc, kind)
            row.append(str(v) if (h in TEXT_ID_HEADERS and v is not None) else v)
        rows.append(row)
    _write_table(ws, headers, rows, [c[2] for c in COLUMNS])
    _style_rows(ws, headers, [c[3] for c in COLUMNS], [t.status for t in transactions], headers.index("Extraction Status"))

    # ---- Review Required
    rv = wb.create_sheet("Review Required")
    rheaders = ["Row #", "Page", "Post Date", "Value Date", "Amount (Rs)", "Direction", "Payment Type", "Original Description",
                "Sender Name", "Transaction ID", "Cheque Number", "Bank / IFSC", "Severity", "Reason for Review",
                "Suggested Correction", "Extraction Status", "Reviewed (tick when checked)"]
    review = [t for t in transactions if t.status != "Successful"]
    rrows = []
    for t in review:
        sev = "Needs review" if any(i.severity == "review" for i in t.issues) else "Partial / informational"
        rrows.append([t.row_number, t.page, t.post_date, t.value_date, float(t.amount) if t.amount is not None else None,
                      t.direction, t.payment_type, t.original_description, t.sender_name or None, t.transaction_id or None,
                      t.cheque_number or None, (t.ifsc or t.bank_code) or None, sev,
                      "\n".join("- " + i.message for i in t.issues if i.severity != "info"), suggestions(t) or None,
                      t.status, "Yes" if t.reviewed else None])
    _write_table(rv, rheaders, rrows, [6, 6, 12, 12, 14, 9, 14, 46, 26, 20, 12, 14, 16, 60, 60, 20, 14])
    kinds = ["int", "int", "date", "date", "money", "text", "text", "wrap", "text", "text", "text", "text", "text", "wrap", "wrap", "text", "text"]
    _style_rows(rv, rheaders, kinds, [t.status for t in review], rheaders.index("Extraction Status"))
    for r in rv.iter_rows(min_row=2):
        for idx in (9, 10):
            r[idx].number_format = "@"

    # ---- Summary
    sm = wb.create_sheet("Summary")
    n = len(transactions)
    status = collections.Counter(t.status for t in transactions)
    types = collections.Counter(t.payment_type for t in transactions)
    credit = sum((t.amount for t in transactions if t.direction == "Credit" and t.amount), Decimal(0))
    debit = sum((t.amount for t in transactions if t.direction == "Debit" and t.amount), Decimal(0))
    lines = [("Bank Statement Extraction Summary", None), ("Source file", source_name or "-"), ("Transactions extracted", n),
             ("Pages read", meta.get("pages")), ("Pages read by OCR (image pages)", meta.get("image_pages")),
             ("Pages read from text layer", meta.get("text_pages")), (None, None),
             ("Successful (no issues found)", status["Successful"]), ("Partial (a field legitimately missing, or OCR not unanimous)", status["Partial"]),
             ("Requires manual review", status["Requires manual review"]), (None, None),
             ("Total credits (Rs)", float(credit)), ("Total debits (Rs)", float(debit)), (None, None),
             ("Balance column", "Available" if meta.get("balance_available") else "Not available in this file (blank or redacted); Balance left empty"),
             (None, None), ("Rows by payment type", None)]
    lines += [(k, v) for k, v in sorted(types.items(), key=lambda x: -x[1])]
    lines += [(None, None), ("How to read this workbook", None),
              ("Extracted Transactions", "One row per statement row. Original Description is exactly as read; all other columns are parsed from it."),
              ("Review Required", "Every row that is Partial or Requires manual review, with the reason and a suggested correction."),
              ("Debug (OCR)", "Raw text read from each cell, second-pass readings, per-cell OCR confidence."),
              ("Sender Name / Name Role", "For credits this is the payer ('Sender'); for cheque and transfer debits it is the payee."),
              ("Transaction ID", "Only filled with a genuine UTR / UPI or IMPS reference. Repeated bank codes are listed in Candidate References, never here."),
              ("Cheque Number", "Taken from the statement's Cheque No/Reference column; the description is used to cross-check or as a fallback."),
              ("Extraction Status", "Successful = nothing doubtful found. Partial = field missing by design or OCR readings not unanimous. Requires manual review = conflict or unreadable value.")]
    for k, v in lines:
        sm.append([k, v])
    sm.column_dimensions["A"].width = 52
    sm.column_dimensions["B"].width = 110
    for row in sm.iter_rows():
        row[0].font = Font(bold=row[1].value is None and row[0].value is not None)
        row[1].alignment = Alignment(wrap_text=True, vertical="top")
        if isinstance(row[1].value, float):
            row[1].number_format = INR
    sm["A1"].font = Font(bold=True, size=14)

    # ---- Debug
    db = wb.create_sheet("Debug (OCR)")
    dh = ["Row #", "Page", "Method", "Raw description (as read)", "Other OCR readings", "OCR vote", "Post date cell", "Value date cell",
          "Cheque cell", "Debit cell", "Credit cell", "Balance cell", "Second-pass cells", "Cell OCR confidence", "Bank narration code"]
    drows = []
    for t in transactions:
        r = t.raw_ocr or {}
        c = r.get("cells", {})
        others = [x for x in dict.fromkeys(r.get("description_candidates", [])) if x != r.get("description")]
        drows.append([t.row_number, t.page, r.get("method"), r.get("description"), "\n---\n".join(others) or None, r.get("ocr_vote") or None,
                      c.get("post_date") or None, c.get("value_date") or None, c.get("cheque") or None, c.get("debit") or None,
                      c.get("credit") or None, c.get("balance") or None, str(r.get("second_pass", "")) or None,
                      ", ".join(f"{k}:{round(v)}" for k, v in (r.get("confidence") or {}).items() if v is not None) or None,
                      r.get("narration_code") or None])
    _write_table(db, dh, drows, [6, 6, 8, 44, 44, 14, 12, 12, 10, 12, 12, 12, 30, 40, 18])
    for row in db.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.number_format = "@"
    wb.save(path)


CSV_HEADERS = ["Row", "Page", "Post Date", "Value Date", "Original Description", "Statement Category", "Payment Type", "Name Role",
               "Sender Name", "Sender UID", "Bank / IFSC", "Bank Name (inferred)", "Account Identifier", "Transaction ID",
               "Transaction ID Type", "Cheque Number", "Cheque Number Source", "Amount", "Direction", "Balance", "Flat (possible)",
               "Flat Confidence", "Purpose", "Remark", "Other Details", "Candidate References", "Extraction Status",
               "Confidence Score", "Confidence", "Review Notes", "Parser Notes", "Manually Corrected", "Normalized Description"]


def write_csv(path: str, transactions: list):
    """UTF-8 with BOM so Excel opens it correctly. Dates are ISO (yyyy-mm-dd); amounts are plain numbers."""
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(CSV_HEADERS)
        for t in transactions:
            row = []
            for (h, acc, _, kind) in COLUMNS:
                v = acc(t)
                if kind == "date":
                    v = v.isoformat() if v else ""
                elif kind == "money":
                    v = f"{v:.2f}" if v is not None else ""
                if isinstance(v, str) and v.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
                    v = "'" + v
                row.append("" if v is None else v)
            w.writerow(row)
