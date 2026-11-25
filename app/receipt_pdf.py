"""PDF receipt formatted like the society's printed receipt book."""
import io
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A5, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

INK = colors.HexColor("#171717")
RULE = colors.HexColor("#303030")
METHOD_LABEL = {"upi": "Online", "cash": "Cash", "bank_transfer": "Online", "cheque": "Cheque"}


def money(v):
    return f"Rs. {v:,.2f}"


def _value(value):
    return str(value or "-")


def _signature_font():
    font_name = "ReceiptSignature"
    if font_name in pdfmetrics.getRegisteredFontNames():
        return font_name
    script_font = Path(r"C:\Windows\Fonts\segoesc.ttf")
    if script_font.exists():
        pdfmetrics.registerFont(TTFont(font_name, str(script_font)))
        return font_name
    return "Helvetica-Oblique"


def build_receipt(society, receipt_no, date_str, flat_number, owner, p):
    """Build the printed-book style maintenance receipt.

    p contains amount, maintenance_applied, interest_applied, interest_waived,
    advance, months_covered, balance_after, method, and reference.
    """
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A5),
        leftMargin=9 * mm,
        rightMargin=9 * mm,
        topMargin=4 * mm,
        bottomMargin=4 * mm,
    )
    ss = getSampleStyleSheet()
    body = ParagraphStyle("receipt-body", parent=ss["Normal"], fontName="Helvetica", fontSize=8.5, leading=10.5, textColor=INK)
    label = ParagraphStyle("receipt-label", parent=body, fontName="Helvetica-Bold", fontSize=7.5, leading=9)
    value = ParagraphStyle("receipt-value", parent=body, fontSize=9.5, leading=11)
    title = ParagraphStyle("receipt-title", parent=body, fontName="Helvetica-Bold", fontSize=21, leading=25, alignment=TA_CENTER)
    sub_title = ParagraphStyle("receipt-subtitle", parent=body, fontName="Helvetica-Bold", fontSize=9, leading=11, alignment=TA_CENTER)
    sign = ParagraphStyle(
        "receipt-signature",
        parent=body,
        fontName=_signature_font(),
        fontSize=17,
        leading=17,
        alignment=TA_CENTER,
    )
    footer = ParagraphStyle("receipt-footer", parent=body, fontSize=7.5, leading=9, alignment=TA_CENTER)

    society_name = society or "SRINIDHI CHS. LTD."
    method = METHOD_LABEL.get(p.get("method"), p.get("method") or "-")
    payment_reference = p.get("reference") or "-"
    amount = money(p["amount"])
    covered = p.get("months_covered") or "-"

    header = Table(
        [
            [Paragraph(society_name.upper(), title)],
            [Paragraph("F1 SUKUR RESIDENCY, NEAR MUCHHALA COLLEGE, ANAND NAGAR,", sub_title)],
            [Paragraph("G. B. ROAD, THANE - 400615.", sub_title)],
            [Paragraph("Regd. No. THA(TN) HSG(TC) 23980 Y R22012", sub_title)],
            [Paragraph("RECEIPT", title)],
        ],
        colWidths=[168 * mm],
    )
    header.setStyle(
        TableStyle(
            [
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("TOPPADDING", (0, 0), (-1, 0), 0),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 1),
                ("TOPPADDING", (0, 1), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 1), (-1, -2), 1),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 5),
                ("LINEBELOW", (0, -1), (-1, -1), 1.2, RULE),
            ]
        )
    )

    identity = Table(
        [
            [Paragraph("<b>Receipt No.</b>", label), Paragraph(_value(receipt_no), value),
             Paragraph("<b>Date:</b>", label), Paragraph(_value(date_str), value)],
            [Paragraph("<b>Received with thanks to</b>", label), Paragraph(_value(owner), value),
             Paragraph("<b>Flat No.</b>", label), Paragraph(_value(flat_number), value)],
        ],
        colWidths=[28 * mm, 67 * mm, 23 * mm, 50 * mm],
    )
    identity.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))

    payment_rows = [
        [Paragraph("<b>Amount received</b>", label), Paragraph(amount, value),
         Paragraph("<b>Payment mode</b>", label), Paragraph(method, value)],
    ]
    if p.get("payment_type") == "other":
        payment_rows.extend([
            [Paragraph("<b>Reference</b>", label), Paragraph(_value(payment_reference), value),
             Paragraph("<b>Reason</b>", label), Paragraph(escape(p.get("receipt_reason") or "-"), value)],
        ])
    else:
        payment_rows.extend([
            [Paragraph("<b>Reference / cheque no. / online</b>", label), Paragraph(_value(payment_reference), value),
             Paragraph("<b>Applied to</b>", label), Paragraph(_value(covered), value)],
            [Paragraph("<b>Maintenance</b>", label), Paragraph(money(p["maintenance_applied"]), value),
             Paragraph("<b>Interest</b>", label), Paragraph(money(p["interest_applied"]), value)],
        ])
        if p.get("interest_waived", 0) > 0:
            payment_rows.append([
                Paragraph("<b>Interest waived</b>", label), Paragraph(money(p["interest_waived"]), value),
                Paragraph("<b>Balance after payment</b>", label), Paragraph(money(p["balance_after"]), value),
            ])
        else:
            payment_rows.append([
                Paragraph("<b>Balance after payment</b>", label), Paragraph(money(p["balance_after"]), value),
                Paragraph("<b>Advance</b>", label), Paragraph(money(p.get("advance", 0)), value),
            ])
    payment = Table(payment_rows, colWidths=[39 * mm, 56 * mm, 35 * mm, 38 * mm])
    payment.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))

    signature = Table(
        [
            ["", Paragraph("Srinidhi CHS. Ltd.", sign)],
            ["", HRFlowable(width=32 * mm, thickness=0.8, color=RULE)],
            ["", Paragraph("For, SRINIDHI CHS. LTD.", label)],
        ],
        colWidths=[112 * mm, 56 * mm],
    )
    signature.setStyle(TableStyle([
        ("ALIGN", (1, 0), (1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (1, 0), (1, 0), 2),
        ("BOTTOMPADDING", (1, 0), (1, 0), 0),
        ("TOPPADDING", (1, 1), (1, 1), 0),
        ("BOTTOMPADDING", (1, 1), (1, 1), 1),
        ("TOPPADDING", (1, 2), (1, 2), 1),
        ("BOTTOMPADDING", (1, 2), (1, 2), 0),
    ]))

    footer_text = Paragraph("HON. SECRETARY / CHAIRMAN / TREASURER", footer)
    content = [
        header,
        Spacer(1, 3 * mm),
        identity,
        Spacer(1, 3 * mm),
        payment,
        Spacer(1, 4 * mm),
        signature,
        Spacer(1, 2 * mm),
        footer_text,
    ]
    def draw_border(canvas, document):
        canvas.saveState()
        canvas.setStrokeColor(RULE)
        canvas.setLineWidth(1.2)
        canvas.rect(
            5 * mm,
            5 * mm,
            document.pagesize[0] - 10 * mm,
            document.pagesize[1] - 10 * mm,
        )
        canvas.restoreState()

    doc.build(content, onFirstPage=draw_border, onLaterPages=draw_border)
    return buf.getvalue()
