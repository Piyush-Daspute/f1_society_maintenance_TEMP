"""Safe statement extraction for Excel and text-based PDF files."""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
import io
import os
import re
import shutil
import statistics
import subprocess

import pdfplumber
from openpyxl import load_workbook


MAX_STATEMENT_BYTES = 10 * 1024 * 1024
HEADER_ALIASES = {
    "post_date": ("post date", "txn date", "transaction date", "date"),
    "value_date": ("value date", "value"),
    "description": ("description", "narration", "particulars", "transaction particulars"),
    "reference": (
        "cheque reference", "cheque no reference", "cheque no", "cheque number",
        "reference", "ref no", "utr",
    ),
    "debit": ("debit", "withdrawal", "withdrawals", "debit amount"),
    "credit": ("credit", "deposit", "deposits", "credit amount"),
    "balance": ("balance", "closing balance", "running balance"),
}
SBI_COLUMN_EDGES = (0.033, 0.126, 0.219, 0.471, 0.603, 0.723, 0.843, 0.966)
SBI_COLUMNS = ("post_date", "value_date", "description", "reference", "debit", "credit", "balance")


@dataclass(frozen=True)
class ExtractedRow:
    post_date: str | None
    value_date: str | None
    original_description: str
    statement_reference: str
    debit_amount_minor: int | None
    credit_amount_minor: int | None
    balance_minor: int | None
    source_row: int
    source_page: int | None = None
    ocr_confidence: float | None = None
    extraction_warnings: tuple[str, ...] = ()
    raw_extracted_text: str = ""


class StatementExtractionError(ValueError):
    pass


def validate_statement(filename: str, content_type: str | None, data: bytes) -> str:
    if len(data) > MAX_STATEMENT_BYTES:
        raise StatementExtractionError("Statement exceeds the 10 MB upload limit.")
    if not data:
        raise StatementExtractionError("The uploaded statement is empty.")
    lower = filename.lower()
    if lower.endswith(".xlsx") or lower.endswith(".xls"):
        if lower.endswith(".xls"):
            raise StatementExtractionError("Legacy .xls extraction is not supported. Upload an .xlsx file.")
        if not data.startswith(b"PK"):
            raise StatementExtractionError("The .xlsx file content is not a valid Office workbook.")
        return "xlsx"
    if lower.endswith(".pdf"):
        if not data.startswith(b"%PDF"):
            raise StatementExtractionError("The PDF file content is not a valid PDF.")
        return "pdf"
    raise StatementExtractionError("Unsupported file type. Upload .xlsx or a text-based PDF.")


def parse_date(value):
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            pass
    raw = str(value).strip()
    if not raw:
        return None
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def parse_amount_minor(value):
    if value is None:
        return None
    raw = str(value).strip()
    if not raw or raw.lower() in {"-", "--", "nil", "n/a"}:
        return None
    raw = raw.replace("\u20b9", "").replace("Rs.", "").replace("rs.", "")
    raw = raw.replace(",", "").replace(" ", "")
    raw = raw.replace("(", "-").replace(")", "")
    try:
        amount = Decimal(raw)
    except (InvalidOperation, AttributeError):
        return None
    if not amount.is_finite():
        return None
    if amount < 0:
        amount = abs(amount)
    minor = int((amount * 100).to_integral_exact())
    return minor if minor >= 0 else None


def _normalized_header(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _header_map(values):
    result = {}
    for index, value in enumerate(values):
        header = _normalized_header(value)
        if not header:
            continue
        for field, aliases in HEADER_ALIASES.items():
            if header in {_normalized_header(alias) for alias in aliases}:
                result[field] = index
                break
    return result


def _complete_header(header_map):
    return "description" in header_map and ("credit" in header_map or "debit" in header_map)


def extract_excel(data: bytes, filename: str) -> list[ExtractedRow]:
    import tempfile
    from pathlib import Path

    suffix = Path(filename).suffix or ".xlsx"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as temp:
        temp.write(data)
        temp_path = temp.name
    try:
        workbook = load_workbook(temp_path, data_only=True, read_only=True)
        extracted = []
        for sheet in workbook.worksheets:
            header_map = None
            header_row = 0
            for row_number, values in enumerate(sheet.iter_rows(min_row=1, values_only=True), start=1):
                candidate = _header_map(values)
                if _complete_header(candidate):
                    header_map = candidate
                    header_row = row_number
                    break
            if not header_map:
                continue
            for row_number, values in enumerate(
                sheet.iter_rows(min_row=header_row + 1, values_only=True),
                start=header_row + 1,
            ):
                if not values or not any(v not in (None, "") for v in values):
                    continue
                def get(field):
                    index = header_map.get(field)
                    return values[index] if index is not None and index < len(values) else None

                description = get("description")
                original = str(description).strip() if description is not None else ""
                credit = parse_amount_minor(get("credit"))
                debit = parse_amount_minor(get("debit"))
                if not original and credit is None and debit is None:
                    continue
                extracted.append(ExtractedRow(
                    post_date=parse_date(get("post_date")),
                    value_date=parse_date(get("value_date")),
                    original_description=original,
                    statement_reference="" if get("reference") is None else str(get("reference")).strip(),
                    debit_amount_minor=debit,
                    credit_amount_minor=credit,
                    balance_minor=parse_amount_minor(get("balance")),
                    source_row=row_number,
                ))
        workbook.close()
        if not extracted:
            raise StatementExtractionError("No transaction rows could be found in the Excel workbook.")
        return extracted
    finally:
        try:
            Path(temp_path).unlink(missing_ok=True)
        except Exception:
            pass


def _table_rows(table):
    if not table:
        return []
    return table


def _clean_cell(value):
    return re.sub(r"\r\n|\r", "\n", str(value or "")).strip()


def _statement_warnings(post_date, value_date, description, debit, credit):
    warnings = []
    if not description:
        warnings.append("description_missing")
    if not value_date:
        warnings.append("value_date_missing_or_invalid")
    if not post_date:
        warnings.append("post_date_missing_or_invalid")
    if debit is None and credit is None:
        warnings.append("amount_missing_or_invalid")
    if debit is not None and credit is not None:
        warnings.append("debit_credit_ambiguous")
    return tuple(warnings)


def _amount_from_cell(value):
    raw = _clean_cell(value)
    if not raw:
        return None
    matches = re.findall(r"(?<!\w)(?:₹|Rs\.?\s*)?[\d][\d,]*(?:\.\d{1,2})?", raw, re.I)
    amounts = [parse_amount_minor(candidate) for candidate in matches]
    amounts = [amount for amount in amounts if amount is not None]
    return amounts[0] if len(amounts) == 1 else None


def _is_summary_description(description):
    return bool(re.match(
        r"^\s*(?:BROUGHT\s+FORWARD|OPENING\s+BALANCE|CLOSING\s+BALANCE|TOTAL(?:S)?\b)",
        description or "",
        re.I,
    ))


def _text_table_rows(page, page_number, start_row):
    extracted = []
    source_row = start_row
    for table in page.extract_tables() or []:
        header_map = None
        for values in _table_rows(table):
            candidate = _header_map(values or [])
            if _complete_header(candidate):
                header_map = candidate
                continue
            if not header_map:
                continue

            def get(field):
                index = header_map.get(field)
                return values[index] if index is not None and index < len(values) else None

            original = _clean_cell(get("description"))
            post_date = parse_date(get("post_date"))
            value_date = parse_date(get("value_date"))
            debit = parse_amount_minor(get("debit"))
            credit = parse_amount_minor(get("credit"))
            balance = parse_amount_minor(get("balance"))
            reference = _clean_cell(get("reference"))
            if not original and not (post_date or value_date or debit is not None or credit is not None):
                continue
            if _is_summary_description(original):
                continue
            source_row += 1
            warnings = _statement_warnings(post_date, value_date, original, debit, credit)
            extracted.append(ExtractedRow(
                post_date=post_date,
                value_date=value_date,
                original_description=original,
                statement_reference=reference,
                debit_amount_minor=debit,
                credit_amount_minor=credit,
                balance_minor=balance,
                source_row=source_row,
                source_page=page_number,
                extraction_warnings=warnings,
                raw_extracted_text="\n".join(
                    part for part in (
                        f"post_date: {_clean_cell(get('post_date'))}",
                        f"value_date: {_clean_cell(get('value_date'))}",
                        f"description: {original}",
                        f"reference: {reference}",
                        f"debit: {_clean_cell(get('debit'))}",
                        f"credit: {_clean_cell(get('credit'))}",
                        f"balance: {_clean_cell(get('balance'))}",
                    )
                ),
            ))
    return extracted


def _find_blue_bands(image):
    width, height = image.size
    rgb = image.convert("RGB").load()
    probe_x = round(width * 0.70)
    rows = []
    for y in range(height):
        red, green, blue = rgb[probe_x, y]
        if blue > green + 4 and green > red + 4:
            rows.append(y)
    groups = []
    for y in rows:
        if not groups or y > groups[-1][-1] + 1:
            groups.append([y])
        else:
            groups[-1].append(y)
    return [(group[0], group[-1]) for group in groups if len(group) >= 10]


def _horizontal_rules(image, top, bottom):
    width, _ = image.size
    x0 = round(width * SBI_COLUMN_EDGES[0])
    x1 = round(width * SBI_COLUMN_EDGES[-2])
    gray = image.convert("L")
    pixels = gray.tobytes()
    table = bytes(1 if value < 245 else 0 for value in range(256))
    runs = []
    for y in range(top + 1, bottom):
        row = pixels[y * width + x0:y * width + x1]
        if row.translate(table).count(b"\x01") >= (x1 - x0) * 0.62:
            if not runs or y > runs[-1][-1] + 1:
                runs.append([y])
            else:
                runs[-1].append(y)
    return [round(statistics.mean(run)) for run in runs if len(run) <= 5]


def _tesseract_executable():
    configured = os.getenv("TESSERACT_CMD", "").strip()
    default_windows_path = os.path.join(
        os.getenv("ProgramFiles", r"C:\Program Files"),
        "Tesseract-OCR",
        "tesseract.exe",
    )
    executable = configured or shutil.which("tesseract")
    if not executable and os.path.isfile(default_windows_path):
        executable = default_windows_path
    if not executable:
        raise StatementExtractionError(
            "This scanned PDF needs local Tesseract OCR. Install Tesseract with English data "
            "or set TESSERACT_CMD to its executable."
        )
    if configured and not os.path.isfile(configured):
        raise StatementExtractionError("TESSERACT_CMD does not point to an existing executable.")
    return executable


def _ocr_words(image, executable, psm=11):
    png = io.BytesIO()
    image.save(png, format="PNG")
    try:
        result = subprocess.run(
            [executable, "stdin", "stdout", "--psm", str(psm), "-l", "eng", "tsv"],
            input=png.getvalue(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            timeout=45,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise StatementExtractionError("Local OCR could not process a statement page.") from exc
    if result.returncode:
        raise StatementExtractionError("Tesseract OCR failed while reading a statement page.")
    words = []
    for row in csv.DictReader(io.StringIO(result.stdout.decode("utf-8", errors="replace")), delimiter="\t"):
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        try:
            confidence = float(row["conf"])
            left = int(row["left"])
            top = int(row["top"])
            width = int(row["width"])
            height = int(row["height"])
        except (KeyError, TypeError, ValueError):
            continue
        words.append({
            "text": row["text"].strip(),
            "left": left,
            "top": top,
            "width": width,
            "height": height,
            "confidence": confidence,
        })
    return words


def _group_cell_words(words):
    lines = []
    for word in sorted(words, key=lambda item: (item["top"] + item["height"] / 2, item["left"])):
        center = word["top"] + word["height"] / 2
        if not lines or center - lines[-1]["center"] > max(7, word["height"] * 0.55):
            lines.append({"center": center, "words": [word]})
        else:
            lines[-1]["words"].append(word)
            lines[-1]["center"] = statistics.mean(
                item["top"] + item["height"] / 2 for item in lines[-1]["words"]
            )
    return "\n".join(
        " ".join(word["text"] for word in sorted(line["words"], key=lambda item: item["left"]))
        for line in lines
    )


def _cell_date(value):
    text = re.sub(r"\s*([./-])\s*", r"\1", _clean_cell(value))
    match = re.search(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{4}", text)
    if not match:
        return None
    return parse_date(match.group(0))


def _extract_ocr_page(page, page_number, source_row, executable):
    image = page.render(scale=1.6).to_pil().convert("RGB")
    bands = _find_blue_bands(image)
    if len(bands) < 2:
        raise StatementExtractionError(
            f"Page {page_number} has no detectable SBI table header/footer; rows were not guessed."
        )
    header_bottom, footer_top = bands[0][1], bands[-1][0]
    if footer_top <= header_bottom:
        raise StatementExtractionError(f"Page {page_number} has an invalid table layout.")
    edges = [header_bottom]
    edges.extend(_horizontal_rules(image, header_bottom, footer_top))
    edges.append(footer_top)
    edges = sorted(set(edges))
    row_ranges = [(top, bottom) for top, bottom in zip(edges, edges[1:]) if bottom - top > 12]
    words = _ocr_words(image, executable)
    page_width = image.width
    extracted = []

    for top, bottom in row_ranges:
        columns = [[] for _ in SBI_COLUMNS]
        for word in words:
            center_x = (word["left"] + word["width"] / 2) / page_width
            center_y = word["top"] + word["height"] / 2
            if not top <= center_y < bottom:
                continue
            for index, (left, right) in enumerate(zip(SBI_COLUMN_EDGES, SBI_COLUMN_EDGES[1:])):
                if left <= center_x < right:
                    columns[index].append(word)
                    break

        cells = [_group_cell_words(column) for column in columns]
        if not any(cell.strip() for cell in cells):
            continue
        post_date = _cell_date(cells[0])
        value_date = _cell_date(cells[1])
        description = _clean_cell(cells[2])
        reference = re.sub(r"\s+", " ", _clean_cell(cells[3]))
        debit = _amount_from_cell(cells[4])
        credit = _amount_from_cell(cells[5])
        balance = _amount_from_cell(cells[6])
        ocr_retries = []
        for index, value in ((0, post_date), (1, value_date)):
            if value is None:
                left = round(page_width * SBI_COLUMN_EDGES[index]) + 2
                right = round(page_width * SBI_COLUMN_EDGES[index + 1]) - 2
                cell_image = image.crop((left, top + 2, right, bottom - 2))
                retry_words = _ocr_words(cell_image, executable, psm=7)
                retry_text = _group_cell_words(retry_words)
                ocr_retries.append(f"{SBI_COLUMNS[index]}_retry: {retry_text}")
                retry_date = _cell_date(retry_text)
                if index == 0:
                    post_date = retry_date
                else:
                    value_date = retry_date
                columns[index].extend(retry_words)
        if not description:
            left = round(page_width * SBI_COLUMN_EDGES[2]) + 2
            right = round(page_width * SBI_COLUMN_EDGES[3]) - 2
            retry_words = _ocr_words(image.crop((left, top + 2, right, bottom - 2)), executable, psm=6)
            description = _clean_cell(_group_cell_words(retry_words))
            columns[2].extend(retry_words)
        if debit is None and credit is None:
            for index in (4, 5):
                left = round(page_width * SBI_COLUMN_EDGES[index]) + 2
                right = round(page_width * SBI_COLUMN_EDGES[index + 1]) - 2
                retry_words = _ocr_words(image.crop((left, top + 2, right, bottom - 2)), executable, psm=7)
                retry_amount = _amount_from_cell(_group_cell_words(retry_words))
                columns[index].extend(retry_words)
                if index == 4:
                    debit = retry_amount
                else:
                    credit = retry_amount
        if _is_summary_description(description):
            continue
        source_row += 1
        warnings = list(_statement_warnings(post_date, value_date, description, debit, credit))
        confidence_values = [
            word["confidence"]
            for column in columns
            for word in column
            if word["confidence"] >= 0
        ]
        confidence = statistics.mean(confidence_values) if confidence_values else None
        if confidence is None or confidence < 55:
            warnings.append("low_ocr_confidence")
        if not post_date and not value_date:
            warnings.append("page_continuation_or_date_uncertain")
        raw_text = "\n".join(
            f"{name}: {cell}" for name, cell in zip(SBI_COLUMNS, cells) if cell.strip()
        )
        if ocr_retries:
            raw_text = "\n".join(part for part in (raw_text, *ocr_retries) if part)
        extracted.append(ExtractedRow(
            post_date=post_date,
            value_date=value_date,
            original_description=description,
            statement_reference=reference,
            debit_amount_minor=debit,
            credit_amount_minor=credit,
            balance_minor=balance,
            source_row=source_row,
            source_page=page_number,
            ocr_confidence=round(confidence, 2) if confidence is not None else None,
            extraction_warnings=tuple(dict.fromkeys(warnings)),
            raw_extracted_text=raw_text,
        ))
    return extracted


def extract_pdf(data: bytes) -> list[ExtractedRow]:
    import tempfile
    from pathlib import Path

    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temp:
        temp.write(data)
        temp_path = temp.name
    try:
        with pdfplumber.open(temp_path) as pdf:
            try:
                import pypdfium2
            except ImportError as exc:
                raise StatementExtractionError(
                    "PDF rendering support is unavailable. Install the declared pypdfium2 dependency."
                ) from exc

            rendered_pdf = pypdfium2.PdfDocument(temp_path)
            try:
                executable = _tesseract_executable()
                extracted = []
                source_row = 0
                for page_number, page in enumerate(pdf.pages, start=1):
                    page_rows = []
                    if len(page.chars or []) >= 50:
                        page_rows = _text_table_rows(page, page_number, source_row)
                    if page_rows:
                        source_row = page_rows[-1].source_row
                        extracted.extend(page_rows)
                    else:
                        page_rows = _extract_ocr_page(
                            rendered_pdf[page_number - 1],
                            page_number,
                            source_row,
                            executable,
                        )
                        if page_rows:
                            source_row = page_rows[-1].source_row
                            extracted.extend(page_rows)
                if not extracted:
                    raise StatementExtractionError("No statement rows could be extracted from this PDF.")
                return extracted
            finally:
                rendered_pdf.close()
    except StatementExtractionError:
        raise
    except Exception as exc:
        raise StatementExtractionError("The PDF could not be reliably read.") from exc
    finally:
        try:
            Path(temp_path).unlink(missing_ok=True)
        except OSError:
            pass
