from __future__ import annotations

import io
import math
import os
from datetime import datetime

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph

IVORY = colors.HexColor("#F7F8F5")
GREEN = colors.HexColor("#244B37")
INK = colors.HexColor("#1A2A22")
MUTED = colors.HexColor("#5E6D65")
GOLD = colors.HexColor("#B89A5B")
WHITE = colors.HexColor("#FFFFFF")

SITE_URL = "https://traitence.me"
PAGE = landscape(A4)
W, H = PAGE

_FONT_DIR = r"C:\Windows\Fonts"


def _register_font(name: str, *filenames: str, default: str) -> str:
    for filename in filenames:
        path = os.path.join(_FONT_DIR, filename)
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont(name, path))
                return name
            except Exception:
                continue
    return default


SERIF = _register_font("CertSerif", "georgia.ttf", default="Times-Roman")
SERIF_BOLD = _register_font("CertSerifBold", "georgiab.ttf", default="Times-Bold")
SERIF_ITALIC = _register_font("CertSerifItalic", "georgiai.ttf", default="Times-Italic")
SANS = _register_font("CertSans", "calibri.ttf", "segoeui.ttf", default="Helvetica")
SANS_BOLD = _register_font("CertSansBold", "calibrib.ttf", "segoeuib.ttf", default="Helvetica-Bold")

LOGO_CANDIDATES = [
    os.path.join(os.path.dirname(__file__), "..", "..", "Frontend", "public", "assets", "Logo", "LogoCircle.png"),
    os.path.join(os.path.dirname(__file__), "..", "..", "Frontend", "public", "assets", "Logo", "Logo.png"),
]


def _logo_path() -> str | None:
    for path in LOGO_CANDIDATES:
        norm = os.path.normpath(path)
        if os.path.exists(norm):
            return norm
    return None


def _certificate_id(record) -> str:
    uid = str(getattr(record, "report_uid", "") or "").strip().upper()
    return f"TC-{uid}" if uid else f"TC-{getattr(record, 'id', '0000')}"


def _display_date(record) -> str:
    dt = getattr(record, "completed_at", None) or getattr(record, "created_at", None) or datetime.utcnow()
    try:
        return dt.strftime("%d %B %Y")
    except Exception:
        return str(dt)[:10]


def _recipient_name(record) -> str:
    profile = getattr(record, "user_profile", None)
    name = str(getattr(profile, "name", "") or "").strip()
    if name:
        return name
    email = str(getattr(profile, "email", "") or "").strip()
    if email and "@" in email:
        local = email.split("@", 1)[0].replace(".", " ").replace("_", " ").replace("-", " ").strip()
        if local:
            return " ".join(part.capitalize() for part in local.split() if part)
    return "Traitence Member"


def _assessment_name(record, module_code: str) -> str:
    report = getattr(record, "report", None) or {}
    name = str(report.get("module_name") or "").strip()
    if name:
        return name
    code = str(module_code or "").upper().strip()
    return f"{code} Assessment" if code else "Traitence Assessment"


def verify_url(record) -> str:
    uid = str(getattr(record, "report_uid", "") or "").strip()
    return f"{SITE_URL}/verify/certificate/{uid}"


def _draw_corner(c, x, y, sx, sy):
    # sx/sy: direction (+1/-1) from corner into page
    c.saveState()
    c.setStrokeColor(GREEN)
    c.setLineWidth(0.8)
    l = 10 * mm
    r = 4.2 * mm
    # L arms
    c.line(x, y + sy * l, x, y + sy * r)
    c.line(x + sx * l, y, x + sx * r, y)
    # curved inner corner
    p = c.beginPath()
    if (sx, sy) == (1, 1):      # bottom-left
        p.arc(x, y, x + 2 * r, y + 2 * r, 180, 90)
    elif (sx, sy) == (-1, 1):   # bottom-right
        p.arc(x - 2 * r, y, x, y + 2 * r, 270, 90)
    elif (sx, sy) == (1, -1):   # top-left
        p.arc(x, y - 2 * r, x + 2 * r, y, 90, 90)
    else:                       # top-right
        p.arc(x - 2 * r, y - 2 * r, x, y, 0, 90)
    c.drawPath(p, stroke=1, fill=0)
    # small flourish dot
    c.setFillColor(GOLD)
    c.circle(x + sx * (r + 1.5 * mm), y + sy * (r + 1.5 * mm), 0.7 * mm, stroke=0, fill=1)
    c.restoreState()


def _draw_laurel(c, cx, cy, radius, side=1):
    # side: -1 left, +1 right
    c.saveState()
    c.setStrokeColor(GREEN)
    c.setFillColor(colors.Color(GREEN.red, GREEN.green, GREEN.blue, 0.12))
    c.setLineWidth(0.5)
    leaf_count = 8
    for i in range(leaf_count):
        t = i / (leaf_count - 1)
        ang = (math.pi * 0.55) * (0.15 + 0.7 * t)  # 0 bottom-ish to top
        # position along arc
        a = math.pi / 2 + side * (math.pi * 0.18 + ang * 0.55)
        lx = cx + side * radius * 0.55 * math.cos(ang * 0.65) - side * radius * 0.1
        ly = cy - radius * 0.85 + t * radius * 1.7
        leaf_len = 5.2 * mm * (0.75 + 0.25 * math.sin(t * math.pi))
        leaf_w = 2.0 * mm
        tilt = side * (0.55 - t * 0.25)
        ca, sa = math.cos(tilt), math.sin(tilt)
        # leaf as diamond/oval path
        p = c.beginPath()
        pts = [(0, 0), (leaf_len * 0.5, leaf_w), (leaf_len, 0), (leaf_len * 0.5, -leaf_w)]
        for j, (px, py) in enumerate(pts):
            rx = lx + px * ca - py * sa
            ry = ly + px * sa + py * ca
            p.moveTo(rx, ry) if j == 0 else p.lineTo(rx, ry)
        p.close()
        c.drawPath(p, stroke=1, fill=1)
        # stem
        c.setStrokeColor(colors.Color(GREEN.red, GREEN.green, GREEN.blue, 0.55))
        c.line(lx, ly, lx + leaf_len * ca, ly + leaf_len * sa)
        c.setStrokeColor(GREEN)
    # central stem arc
    c.setStrokeColor(colors.Color(GREEN.red, GREEN.green, GREEN.blue, 0.5))
    c.setLineWidth(0.7)
    stem = c.beginPath()
    for i in range(40):
        t = i / 39
        sxp = cx + side * radius * 0.28 * math.cos(t * math.pi * 0.5)
        syp = cy - radius * 0.9 + t * radius * 1.8
        stem.moveTo(sxp, syp) if i == 0 else stem.lineTo(sxp, syp)
    c.drawPath(stem, stroke=1, fill=0)
    c.restoreState()


def _draw_emblem(c, cx, cy, size=12 * mm):
    c.saveState()
    # outer ring
    c.setStrokeColor(GREEN)
    c.setLineWidth(1)
    c.circle(cx, cy, size, stroke=1, fill=0)
    c.setLineWidth(0.4)
    c.circle(cx, cy, size - 1.8 * mm, stroke=1, fill=0)
    c.setFillColor(GREEN)
    c.circle(cx, cy, size - 3.0 * mm, stroke=0, fill=1)
    # inner T mark
    c.setFillColor(IVORY)
    c.setFont(SERIF_BOLD, size * 0.95)
    c.drawCentredString(cx, cy - size * 0.3, "T")
    # small gold dot top
    c.setFillColor(GOLD)
    c.circle(cx, cy + size + 2.2 * mm, 0.8 * mm, stroke=0, fill=1)
    c.restoreState()


def _draw_seal(c, cx, cy, radius=16 * mm, logo=None):
    c.saveState()
    # scalloped outer edge
    scallops = 36
    outer = radius
    inner = radius - 1.8 * mm
    p = c.beginPath()
    for i in range(scallops * 2):
        ang = (2 * math.pi * i) / (scallops * 2) - math.pi / 2
        r = outer if i % 2 == 0 else inner
        x = cx + r * math.cos(ang)
        y = cy + r * math.sin(ang)
        p.moveTo(x, y) if i == 0 else p.lineTo(x, y)
    p.close()
    c.setFillColor(GREEN)
    c.setStrokeColor(colors.HexColor("#1A3A2A"))
    c.setLineWidth(0.6)
    c.drawPath(p, stroke=1, fill=1)

    # rings
    c.setStrokeColor(GOLD)
    c.setLineWidth(0.8)
    c.circle(cx, cy, radius - 3.2 * mm, stroke=1, fill=0)
    c.setLineWidth(0.35)
    c.circle(cx, cy, radius - 4.6 * mm, stroke=1, fill=0)

    # circular text
    c.setFillColor(IVORY)
    c.setFont(SANS_BOLD, 4.2)
    top_text = "TRAITENCE  *  CERTIFICATE OF COMPLETION  *  "
    _draw_circle_text(c, cx, cy, radius - 5.8 * mm, top_text, top=True)
    bottom_text = "DECODE YOURSELF  *  TRAITENCE.ME  *  "
    _draw_circle_text(c, cx, cy, radius - 5.8 * mm, bottom_text, top=False)

    # center logo/emblem
    logo_r = radius - 9.2 * mm
    if logo:
        try:
            c.saveState()
            path = c.beginPath()
            path.circle(cx, cy, logo_r)
            c.clipPath(path, stroke=0)
            c.drawImage(ImageReader(logo), cx - logo_r, cy - logo_r, logo_r * 2, logo_r * 2, preserveAspectRatio=True, mask='auto')
            c.restoreState()
        except Exception:
            _seal_fallback_mark(c, cx, cy, logo_r)
    else:
        _seal_fallback_mark(c, cx, cy, logo_r)
    c.restoreState()


def _seal_fallback_mark(c, cx, cy, r):
    c.saveState()
    c.setFillColor(colors.HexColor("#2F5A43"))
    c.circle(cx, cy, r, stroke=0, fill=1)
    c.setFillColor(IVORY)
    c.setFont(SERIF_BOLD, r * 1.1)
    c.drawCentredString(cx, cy - r * 0.35, "T")
    c.restoreState()


def _draw_circle_text(c, cx, cy, radius, text, top=True):
    c.saveState()
    c.setFillColor(colors.HexColor("#EFEBDD"))
    c.setFont(SANS_BOLD, 4.1)
    text = text.upper()
    n = len(text)
    if n == 0:
        c.restoreState()
        return
    angle_step = 0.145
    total = angle_step * (n - 1)
    start = (math.pi / 2 + total / 2) if top else (-math.pi / 2 - total / 2)
    direction = -1 if top else 1
    for i, ch in enumerate(text):
        ang = start + direction * i * angle_step
        x = cx + radius * math.cos(ang)
        y = cy + radius * math.sin(ang)
        rot = math.degrees(ang) - 90 if top else math.degrees(ang) + 90
        c.saveState()
        c.translate(x, y)
        c.rotate(rot)
        c.drawCentredString(0, 0, ch)
        c.restoreState()
    c.restoreState()


def _draw_qr(c, url, x, y, size=24 * mm):
    widget = QrCodeWidget(url)
    bounds = widget.getBounds()
    w = bounds[2] - bounds[0]
    h = bounds[3] - bounds[1]
    d = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
    d.add(widget)
    renderPDF.draw(d, c, x, y)


def build_certificate_pdf(record, module_code: str = "") -> bytes:
    buf = io.BytesIO()
    c = c = __import__('reportlab.pdfgen.canvas', fromlist=['Canvas']).Canvas(buf, pagesize=PAGE)
    c.setTitle(f"Traitence Certificate - {_certificate_id(record)}")
    c.setAuthor("Traitence")

    # Background
    c.setFillColor(IVORY)
    c.rect(0, 0, W, H, stroke=0, fill=1)

    # Subtle paper texture lines
    c.saveState()
    c.setStrokeColor(colors.Color(GREEN.red, GREEN.green, GREEN.blue, 0.03))
    c.setLineWidth(0.3)
    for i in range(0, int(W + H), 8):
        c.line(i, 0, 0, i)
    c.restoreState()

    # Borders
    margin = 12 * mm
    inner = 16.5 * mm
    c.setStrokeColor(GREEN)
    c.setLineWidth(1.4)
    c.rect(margin, margin, W - 2 * margin, H - 2 * margin, stroke=1, fill=0)
    c.setLineWidth(0.45)
    c.rect(inner, inner, W - 2 * inner, H - 2 * inner, stroke=1, fill=0)

    # Ornamental corners
    _draw_corner(c, margin, margin, 1, 1)
    _draw_corner(c, W - margin, margin, -1, 1)
    _draw_corner(c, margin, H - margin, 1, -1)
    _draw_corner(c, W - margin, H - margin, -1, -1)

    # Top wordmark and tagline
    c.setFillColor(GREEN)
    c.setFont(SERIF_BOLD, 16)
    c.drawString(inner + 6 * mm, H - inner - 10 * mm, "traitence")
    c.setFillColor(MUTED)
    c.setFont(SANS, 8.5)
    c.drawRightString(W - inner - 6 * mm, H - inner - 9.2 * mm, "Decode Yourself")
    c.setStrokeColor(colors.Color(GREEN.red, GREEN.green, GREEN.blue, 0.25))
    c.setLineWidth(0.4)
    c.line(inner + 6 * mm, H - inner - 14 * mm, W - inner - 6 * mm, H - inner - 14 * mm)

    # Emblem + laurels
    emblem_cx = W / 2
    emblem_cy = H - inner - 34 * mm
    _draw_laurel(c, emblem_cx, emblem_cy, 18 * mm, side=-1)
    _draw_laurel(c, emblem_cx, emblem_cy, 18 * mm, side=1)
    _draw_emblem(c, emblem_cx, emblem_cy, size=9.5 * mm)

    # Heading
    c.setFillColor(GREEN)
    c.setFont(SERIF_BOLD, 34)
    c.drawCentredString(W / 2, H - inner - 62 * mm, "Certificate of Completion")

    # Decorative divider
    y_div = H - inner - 69 * mm
    c.setStrokeColor(GOLD)
    c.setLineWidth(0.6)
    c.line(W / 2 - 52 * mm, y_div, W / 2 - 6 * mm, y_div)
    c.line(W / 2 + 6 * mm, y_div, W / 2 + 52 * mm, y_div)
    c.setFillColor(GOLD)
    # diamond
    d = 1.6 * mm
    p = c.beginPath()
    p.moveTo(W / 2, y_div + d); p.lineTo(W / 2 + d, y_div); p.lineTo(W / 2, y_div - d); p.lineTo(W / 2 - d, y_div); p.close()
    c.drawPath(p, stroke=0, fill=1)

    # Certify line
    c.setFillColor(MUTED)
    c.setFont(SANS_BOLD, 8.5)
    c.drawCentredString(W / 2, H - inner - 81 * mm, "T H I S   I S   T O   C E R T I F Y   T H A T")

    # Recipient name
    name = _recipient_name(record)
    c.setFillColor(INK)
    name_size = 34 if len(name) <= 24 else 28 if len(name) <= 34 else 24
    c.setFont(SERIF_BOLD, name_size)
    c.drawCentredString(W / 2, H - inner - 98 * mm, name)
    # name underline
    name_w = min(pdfmetrics.stringWidth(name, SERIF_BOLD, name_size) + 20 * mm, W - 120 * mm)
    c.setStrokeColor(colors.Color(GREEN.red, GREEN.green, GREEN.blue, 0.35))
    c.setLineWidth(0.6)
    c.line(W / 2 - name_w / 2, H - inner - 102.5 * mm, W / 2 + name_w / 2, H - inner - 102.5 * mm)

    # Completion statement
    assessment = _assessment_name(record, module_code)
    c.setFillColor(INK)
    c.setFont(SANS, 12)
    statement = f"has successfully completed the {assessment} assessment."
    max_w = W - 90 * mm
    if pdfmetrics.stringWidth(statement, SANS, 12) > max_w:
        # split into two lines
        prefix = "has successfully completed the"
        c.drawCentredString(W / 2, H - inner - 113 * mm, prefix)
        c.setFont(SANS_BOLD, 12)
        c.drawCentredString(W / 2, H - inner - 120 * mm, f"{assessment} assessment.")
    else:
        # draw with assessment name bold-ish by simple split
        prefix = "has successfully completed the "
        suffix = " assessment."
        full = prefix + assessment + suffix
        # center manually
        total_w = pdfmetrics.stringWidth(full, SANS, 12)
        x = W / 2 - total_w / 2
        c.setFont(SANS, 12)
        c.drawString(x, H - inner - 113 * mm, prefix)
        x += pdfmetrics.stringWidth(prefix, SANS, 12)
        c.setFont(SANS_BOLD, 12)
        c.drawString(x, H - inner - 113 * mm, assessment)
        x += pdfmetrics.stringWidth(assessment, SANS_BOLD, 12)
        c.setFont(SANS, 12)
        c.drawString(x, H - inner - 113 * mm, suffix)

    # Acknowledgement
    c.setFillColor(MUTED)
    c.setFont(SERIF_ITALIC, 10.5)
    c.drawCentredString(W / 2, H - inner - 132 * mm, "This certificate recognises your commitment to self-discovery and understanding yourself better.")

    # Date and certificate ID
    date_str = _display_date(record)
    cert_id = _certificate_id(record)
    meta_y = inner + 40 * mm
    c.setStrokeColor(colors.Color(GREEN.red, GREEN.green, GREEN.blue, 0.3))
    c.setLineWidth(0.5)
    # left block - date
    left_cx = W / 2 - 72 * mm
    c.line(left_cx - 28 * mm, meta_y + 7 * mm, left_cx + 28 * mm, meta_y + 7 * mm)
    c.setFillColor(INK)
    c.setFont(SANS_BOLD, 9.5)
    c.drawCentredString(left_cx, meta_y + 9.5 * mm, date_str)
    c.setFillColor(MUTED)
    c.setFont(SANS_BOLD, 6.8)
    c.drawCentredString(left_cx, meta_y, "DATE OF COMPLETION")

    # right block - cert id
    right_cx = W / 2 + 72 * mm
    c.setStrokeColor(colors.Color(GREEN.red, GREEN.green, GREEN.blue, 0.3))
    c.line(right_cx - 28 * mm, meta_y + 7 * mm, right_cx + 28 * mm, meta_y + 7 * mm)
    c.setFillColor(INK)
    c.setFont(SANS_BOLD, 9.5)
    c.drawCentredString(right_cx, meta_y + 9.5 * mm, cert_id)
    c.setFillColor(MUTED)
    c.setFont(SANS_BOLD, 6.8)
    c.drawCentredString(right_cx, meta_y, "CERTIFICATE ID")

    # Seal at bottom centre
    seal_cy = inner + 32 * mm
    _draw_seal(c, W / 2, seal_cy, radius=15.5 * mm, logo=_logo_path())

    # QR code bottom-right
    qr_size = 22 * mm
    qr_x = W - inner - 10 * mm - qr_size
    qr_y = inner + 10 * mm
    c.setFillColor(WHITE)
    c.roundRect(qr_x - 2 * mm, qr_y - 2 * mm, qr_size + 4 * mm, qr_size + 10 * mm, 2 * mm, stroke=0, fill=1)
    c.setStrokeColor(colors.Color(GREEN.red, GREEN.green, GREEN.blue, 0.18))
    c.setLineWidth(0.4)
    c.roundRect(qr_x - 2 * mm, qr_y - 2 * mm, qr_size + 4 * mm, qr_size + 10 * mm, 2 * mm, stroke=1, fill=0)
    _draw_qr(c, verify_url(record), qr_x, qr_y + 6 * mm, qr_size)
    c.setFillColor(MUTED)
    c.setFont(SANS_BOLD, 4.8)
    c.drawCentredString(qr_x + qr_size / 2, qr_y + 2.8 * mm, "SCAN TO VERIFY")
    c.setFont(SANS, 4.2)
    c.drawCentredString(qr_x + qr_size / 2, qr_y + 0.8 * mm, "certificate authenticity")

    # Footer
    c.setFillColor(GREEN)
    c.setFont(SANS_BOLD, 8)
    c.drawCentredString(W / 2, inner + 8.5 * mm, "traitence.me")
    c.setFillColor(MUTED)
    c.setFont(SANS, 7)
    c.drawCentredString(W / 2, inner + 4.8 * mm, "Decode Yourself")

    c.showPage()
    c.save()
    return buf.getvalue()
