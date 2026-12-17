import io
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.bank_import.extractors import extract_pdf
from app.bank_import.parser import parse_description


def tesseract_available():
    if shutil.which("tesseract"):
        return True
    return Path(os.getenv("ProgramFiles", r"C:\Program Files"), "Tesseract-OCR", "tesseract.exe").is_file()


def scanned_statement_pdf():
    image = Image.new("RGB", (952, 1348), "white")
    draw = ImageDraw.Draw(image)
    blue = "#d6e5f2"
    draw.rectangle((0, 32, 951, 80), fill=blue)
    draw.rectangle((0, 1188, 951, 1236), fill=blue)
    draw.text((40, 45), "Value Date   Post Date   Description   Cheque No/Reference   Debit   Credit", fill="#203040")

    font_path = Path(os.getenv("WINDIR", r"C:\Windows"), "Fonts", "arial.ttf")
    font = ImageFont.truetype(str(font_path), 14) if font_path.is_file() else ImageFont.load_default()
    columns = (32, 120, 210, 448, 575, 690, 802)

    def row(top, values):
        y = top + 23
        for index, value in enumerate(values):
            if not value:
                continue
            for line_number, line in enumerate(value.split("\n")):
                draw.text((columns[index] + 3, y + line_number * 25), line, fill="black", font=font)
        draw.line((32, top + 120, 802, top + 120), fill="#666666", width=2)

    row(80, (
        "10-10-2026", "10-10-2026",
        "UPI/CR/102516515948/DAS\nANIK/HDFC/\nchefjhingu/702",
        "102516515948", "", "3,000.00", "20,000.00",
    ))
    row(200, (
        "11-10-2026", "11-10-2026",
        "NEFT*UBIN0825905*0019839392\n74*DEVEN SHARAD BENDRE",
        "0099509044300", "", "5,000.00", "25,000.00",
    ))
    row(320, (
        "12-10-2026", "12-10-2026", "ATM WITHDRAWAL", "ATM",
        "100.00", "", "24,900.00",
    ))

    png = io.BytesIO()
    image.save(png, format="PNG")
    pdf = io.BytesIO()
    page = canvas.Canvas(pdf, pagesize=(595, 842))
    page.drawImage(ImageReader(io.BytesIO(png.getvalue())), 0, 0, width=595, height=842)
    page.save()
    return pdf.getvalue()


@unittest.skipUnless(tesseract_available(), "Local Tesseract OCR is required for scanned-PDF tests.")
class ScannedStatementExtractionTests(unittest.TestCase):
    def test_scanned_pdf_keeps_column_values_and_wrapped_narration_separate(self):
        rows = extract_pdf(scanned_statement_pdf())

        self.assertEqual(len(rows), 3)
        self.assertEqual([row.source_page for row in rows], [1, 1, 1])
        self.assertEqual(rows[0].value_date, "2026-10-10")
        self.assertIn("\n", rows[0].original_description)
        self.assertEqual(rows[0].credit_amount_minor, 300000)
        self.assertIsNone(rows[0].debit_amount_minor)
        self.assertEqual(rows[0].statement_reference, "102516515948")
        self.assertIn("description:", rows[0].raw_extracted_text)
        self.assertIsNotNone(rows[0].ocr_confidence)

        parsed = parse_description(rows[0].original_description)
        self.assertEqual(parsed.transaction_id, "102516515948")
        self.assertEqual(parsed.transaction_type, "UPI")
        self.assertEqual(parsed.parser_status, "needs_review")
        self.assertIn("bank_identifier_missing_or_ambiguous", parsed.parser_warnings)

        self.assertEqual(rows[1].credit_amount_minor, 500000)
        parsed_neft = parse_description(rows[1].original_description)
        self.assertEqual(parsed_neft.transaction_type, "NEFT")
        self.assertEqual(rows[1].statement_reference, "0099509044300")
        self.assertNotEqual(parsed_neft.transaction_id, rows[1].statement_reference)
        self.assertEqual(parsed_neft.parser_status, "needs_review")

        self.assertEqual(rows[2].debit_amount_minor, 10000)
        self.assertIsNone(rows[2].credit_amount_minor)
