"""
Membership certificate PDF generator for EduSkills Educator Community.

Uses a clean dummy A4 landscape layout built in ReportLab right now.
When the final designer PNG is ready, place it at:
    app/assets/educator_certificate_bg.png
and (optionally) signature PNG at:
    app/assets/educator_signature.png
and this service will automatically render text on top of those images.
"""

import io
import logging
from datetime import datetime
from pathlib import Path

import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas

logger = logging.getLogger(__name__)

_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_BG_IMAGE_PATH = _ASSETS_DIR / "educator_certificate_bg.png"
_SIGN_IMAGE_PATH = _ASSETS_DIR / "educator_signature.png"


def _make_qr_reader(data: str) -> ImageReader:
    qr = qrcode.QRCode(version=1, box_size=6, border=1)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F2C59", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return ImageReader(buf)


def generate_educator_certificate_pdf(
    name: str,
    email: str,
    institution_name: str | None,
    membership_id: str,
    issued_date: datetime,
    is_preview: bool = False,
) -> bytes:
    """Generate an A4 landscape membership certificate PDF in memory."""
    buf = io.BytesIO()
    page_w, page_h = landscape(A4)  # 841.89 x 595.28 pt
    c = rl_canvas.Canvas(buf, pagesize=(page_w, page_h))

    display_name = (name or email).strip()
    display_inst = (institution_name or "EduSkills Partner Institution").strip()
    date_str = issued_date.strftime("%d %B %Y")

    # Background: use designer PNG if present, otherwise clean dummy layout
    if _BG_IMAGE_PATH.exists():
        c.drawImage(ImageReader(str(_BG_IMAGE_PATH)), 0, 0, width=page_w, height=page_h)
    else:
        # Soft background
        c.setFillColor(colors.HexColor("#F8FAFC"))
        c.rect(0, 0, page_w, page_h, stroke=0, fill=1)

        # Outer navy border
        c.setStrokeColor(colors.HexColor("#0F2C59"))
        c.setLineWidth(6)
        c.rect(24, 24, page_w - 48, page_h - 48, stroke=1, fill=0)

        # Inner gold accent border
        c.setStrokeColor(colors.HexColor("#D4A017"))
        c.setLineWidth(1.5)
        c.rect(36, 36, page_w - 72, page_h - 72, stroke=1, fill=0)

        # Top brand bar
        c.setFillColor(colors.HexColor("#0F2C59"))
        c.rect(36, page_h - 110, page_w - 72, 74, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 20)
        c.drawCentredString(page_w / 2, page_h - 72, "EDUSKILLS EDUCATOR COMMUNITY")
        c.setFont("Helvetica", 11)
        c.setFillColor(colors.HexColor("#E2E8F0"))
        c.drawCentredString(page_w / 2, page_h - 92, "CERTIFICATE OF MEMBERSHIP")

    # Subtle preview watermark
    if is_preview:
        c.saveState()
        c.setFillColor(colors.Color(0.6, 0.6, 0.6, alpha=0.18))
        c.setFont("Helvetica-Bold", 72)
        c.translate(page_w / 2, page_h / 2)
        c.rotate(28)
        c.drawCentredString(0, 0, "PREVIEW")
        c.restoreState()

    # Main certificate wording
    c.setFillColor(colors.HexColor("#475569"))
    c.setFont("Helvetica", 14)
    c.drawCentredString(page_w / 2, page_h - 175, "This is to proudly certify that")

    c.setFillColor(colors.HexColor("#0F2C59"))
    c.setFont("Helvetica-Bold", 34)
    c.drawCentredString(page_w / 2, page_h - 230, display_name)

    # Underline below name
    c.setStrokeColor(colors.HexColor("#D4A017"))
    c.setLineWidth(1.5)
    c.line(page_w / 2 - 190, page_h - 242, page_w / 2 + 190, page_h - 242)

    c.setFillColor(colors.HexColor("#334155"))
    c.setFont("Helvetica", 13)
    c.drawCentredString(page_w / 2, page_h - 280, "affiliated with")

    c.setFillColor(colors.HexColor("#0F2C59"))
    c.setFont("Helvetica-Bold", 18)
    c.drawCentredString(page_w / 2, page_h - 308, display_inst)

    c.setFillColor(colors.HexColor("#475569"))
    c.setFont("Helvetica", 13)
    c.drawCentredString(
        page_w / 2,
        page_h - 348,
        "is an officially recognized member of the EduSkills Educator Community.",
    )

    # Membership metadata
    c.setFillColor(colors.HexColor("#0F2C59"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(80, 128, f"Membership ID: {membership_id}")
    c.drawString(80, 108, f"Issued Date: {date_str}")
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica", 9)
    c.drawString(80, 90, f"Registered Email: {email}")

    # QR code (bottom center-left)
    qr_payload = f"EduSkills Educator Community | ID: {membership_id} | Name: {display_name} | Date: {date_str}"
    try:
        qr_reader = _make_qr_reader(qr_payload)
        c.drawImage(qr_reader, page_w / 2 - 42, 68, width=84, height=84, preserveAspectRatio=True)
    except Exception as exc:
        logger.warning("[Certificate] Failed to generate QR code: %s", exc)

    # Signature block (bottom right)
    if _SIGN_IMAGE_PATH.exists():
        c.drawImage(
            ImageReader(str(_SIGN_IMAGE_PATH)),
            page_w - 230,
            106,
            width=140,
            height=45,
            preserveAspectRatio=True,
            mask="auto",
        )
    c.setStrokeColor(colors.HexColor("#0F2C59"))
    c.setLineWidth(1)
    c.line(page_w - 240, 102, page_w - 80, 102)
    c.setFillColor(colors.HexColor("#0F2C59"))
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(page_w - 160, 86, "Authorized Signatory")
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica", 9)
    c.drawCentredString(page_w - 160, 72, "EduSkills Foundation")

    c.showPage()
    c.save()
    buf.seek(0)
    return buf.getvalue()
