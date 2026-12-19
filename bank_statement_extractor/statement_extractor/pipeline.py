"""End-to-end pipeline: read file -> rows -> validated transactions -> cross-row checks."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from . import consistency, pdf_reader, row_extractor
from .models import RawRow, Transaction
from .transaction_builder import build_transaction


@dataclass
class ExtractionResult:
    transactions: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    row_images: dict = field(default_factory=dict)      # row_number -> PNG bytes


def extract_statement(path: str, progress=None, want_images: bool = True, workers: int | None = None) -> ExtractionResult:
    started = time.time()
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        raw_rows, meta = pdf_reader.read_pdf(path, progress, want_images, workers)
    elif ext in (".xlsx", ".xlsm"):
        raw_rows = row_extractor.extract_excel(path)
        meta = {"pages": 1, "text_pages": 0, "image_pages": 0, "source": "excel"}
    else:
        raise ValueError("Unsupported file type. Upload a PDF or an .xlsx workbook.")
    if not raw_rows:
        raise ValueError("No transaction rows were found in this file.")
    result = ExtractionResult(meta=meta)
    ocr_confs = {}
    for n, raw in enumerate(raw_rows, 1):
        t = build_transaction(raw, n)
        result.transactions.append(t)
        if raw.image_png:
            result.row_images[n] = raw.image_png
        if raw.method == "ocr":
            ocr_confs[n] = [c for k, c in raw.cell_conf.items() if k in ("description", "debit", "credit", "post_date", "value_date", "cheque") and c is not None]
    meta["consistency"] = consistency.run(result.transactions, ocr_confs)
    meta["rows"] = len(result.transactions)
    meta["seconds"] = round(time.time() - started, 1)
    meta["balance_available"] = any(t.balance is not None for t in result.transactions)
    return result
