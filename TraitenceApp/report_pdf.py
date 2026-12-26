from __future__ import annotations

import io
import os
import re
from html import escape
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Flowable,
    Frame,
    KeepTogether,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

FOREST = colors.HexColor("#16241C")
GREEN = colors.HexColor("#244B37")
CREAM = colors.HexColor("#F7F8F5")
WHITE = colors.HexColor("#FFFFFF")
LIME = colors.HexColor("#BCE8A3")
GOLD = colors.HexColor("#D6A752")
INK = colors.HexColor("#24332A")
MUTED = colors.HexColor("#5C6B61")
SOFT = colors.HexColor("#8A978F")
LINE = colors.HexColor("#DFE7E0")
WARM = colors.HexColor("#FBF7EE")
DARK_PANEL = colors.HexColor("#20362A")

_FONT_DIR = r"C:\Windows\Fonts"


def _register_font(name: str, *filenames: str) -> str:
    for filename in filenames:
        path = os.path.join(_FONT_DIR, filename)
        if os.path.exists(path):
            try:
                pdfmetrics.registerFont(TTFont(name, path))
                return name
            except Exception:
                continue
    return "Times-Roman" if "Serif" in name else "Helvetica"


SERIF = _register_font("TraitenceSerif", "georgia.ttf")
SERIF_BOLD = _register_font("TraitenceSerifBold", "georgiab.ttf")
SERIF_ITALIC = _register_font("TraitenceSerifItalic", "georgiai.ttf")
SANS = _register_font("TraitenceSans", "calibri.ttf", "segoeui.ttf")
SANS_BOLD = _register_font("TraitenceSansBold", "calibrib.ttf", "segoeuib.ttf")
pdfmetrics.registerFontFamily(SERIF, normal=SERIF, bold=SERIF_BOLD, italic=SERIF_ITALIC, boldItalic=SERIF_BOLD)
pdfmetrics.registerFontFamily(SANS, normal=SANS, bold=SANS_BOLD, italic=SANS, boldItalic=SANS_BOLD)


def _text(value: object, limit: int = 2200) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        parts = [_text(item, 400) for item in value if item]
        value = "  ".join(parts)
    elif isinstance(value, dict):
        for key in ("text", "insight", "interpretation", "meaning", "description", "action", "title", "name"):
            if value.get(key):
                value = value[key]
                break
        else:
            value = " ".join(str(v) for v in value.values() if isinstance(v, (str, int, float)))
    raw = str(value).strip()
    raw = re.sub(r"\*\*(.*?)\*\*", r"\1", raw, flags=re.S)
    raw = raw.replace("*", "")
    for char, replacement in (
        ("©", "(c)"), ("·", "|"), ("—", "-"), ("–", "-"),
        ("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'),
        ("•", "-"), ("…", "..."),
    ):
        raw = raw.replace(char, replacement)
    raw = re.sub(r"[ \t]+", " ", raw)
    raw = re.sub(r"\n{3,}", "\n\n", raw)
    if len(raw) > limit:
        raw = raw[:limit].rstrip() + "…"
    return xml_escape(raw).replace("\n", "<br/>")


def _score(value: object) -> float | None:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None


def _band(score: float | None) -> str:
    if score is None:
        return ""
    if score >= 67:
        return "PRONOUNCED"
    if score <= 40:
        return "QUIET"
    return "BALANCED"


def _dims_from_report(record, report: dict) -> list[dict]:
    dims: list[dict] = []
    raw_dims = report.get("dimensions")
    if isinstance(raw_dims, list):
        for item in raw_dims:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or item.get("domain") or item.get("key") or "").strip()
            score = _score(item.get("score"))
            if label and score is not None:
                dims.append({"label": label, "score": score, "domain": str(item.get("domain") or "").lower()})
    if not dims:
        result = report.get("result") or {}
        for key, item in (result.get("domains") or {}).items():
            if isinstance(item, dict):
                label = str(item.get("label") or key.replace("_", " ").title())
                score = _score(item.get("score"))
                if score is not None:
                    dims.append({"label": label, "score": score, "domain": key.lower()})
    dims.sort(key=lambda d: d["score"], reverse=True)
    return dims


def _dimension_details(report: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for item in report.get("dimensions") or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("domain") or item.get("label") or item.get("key") or "").lower()
        if key:
            out[key] = item
    return out


class ScoreDial(Flowable):
    def __init__(self, size: float, score: float | None, caption: str, dark: bool = False):
        super().__init__()
        self.size = size
        self.score = score
        self.caption = caption
        self.dark = dark
        self.width = size
        self.height = size

    def draw(self):
        c = self.canv
        cx, cy = self.size / 2.0, self.size / 2.0
        r = self.size / 2.0 - 5
        track = colors.HexColor("#315042") if self.dark else LINE
        accent = LIME if self.dark else GREEN
        c.saveState()
        c.setLineWidth(7)
        c.setStrokeColor(track)
        c.setLineCap(1)
        c.circle(cx, cy, r, stroke=1, fill=0)
        if self.score is not None and self.score > 0.5:
            c.setStrokeColor(accent)
            c.arc(cx - r, cy - r, cx + r, cy + r, 90, -3.6 * max(0, min(100, self.score)))
        c.setFillColor(CREAM if self.dark else FOREST)
        c.setFont(SERIF_BOLD, self.size * 0.24)
        c.drawCentredString(cx, cy + 2, f"{self.score:.0f}" if self.score is not None else "—")
        c.setFillColor(GOLD if self.dark else MUTED)
        c.setFont(SANS_BOLD, self.size * 0.065)
        c.drawCentredString(cx, cy - self.size * 0.11, "OUT OF 100")
        c.setFillColor(LIME if self.dark else SOFT)
        c.setFont(SANS_BOLD, self.size * 0.075)
        c.drawCentredString(cx, cy - r - 14, self.caption.upper())
        c.restoreState()


class DimensionBars(Flowable):
    def __init__(self, dims: list[dict], width: float):
        super().__init__()
        self.dims = dims
        self.width = width
        self.row_h = 15 * mm
        self.height = len(dims) * self.row_h + 4 * mm

    def draw(self):
        c = self.canv
        bar_x = 58 * mm
        bar_w = self.width - bar_x - 22 * mm
        for idx, dim in enumerate(self.dims):
            y = self.height - (idx + 1) * self.row_h + 3 * mm
            c.setFillColor(INK)
            c.setFont(SANS_BOLD, 9.2)
            c.drawString(0, y + 6, dim["label"][:42])
            c.setFillColor(SOFT)
            c.setFont(SANS, 7.5)
            c.drawRightString(self.width, y + 6, _band(dim["score"]))
            c.setFillColor(GREEN)
            c.setFont(SERIF_BOLD, 11)
            c.drawRightString(self.width, y - 6, f"{dim['score']:.0f}")
            c.setFillColor(LINE)
            c.roundRect(bar_x, y - 2, bar_w, 6, 3, stroke=0, fill=1)
            fill = GREEN if dim["score"] >= 67 else (LIME if dim["score"] > 40 else GOLD)
            c.setFillColor(fill)
            w = max(2, bar_w * max(0, min(100, dim["score"])) / 100.0)
            c.roundRect(bar_x, y - 2, w, 6, 3, stroke=0, fill=1)


class RadarChart(Flowable):
    def __init__(self, dims: list[dict], size: float = 88 * mm):
        super().__init__()
        self.dims = dims[:8]
        self.size = size
        self.width = size
        self.height = size

    def draw(self):
        c = self.canv
        n = len(self.dims)
        if n < 3:
            return
        cx, cy = self.size / 2, self.size / 2
        radius = self.size * 0.32

        def point(i, frac):
            angle = (3.141592653589793 / 2) - (2 * 3.141592653589793 * i / n)
            return cx + radius * frac * __import__("math").cos(angle), cy + radius * frac * __import__("math").sin(angle)

        c.saveState()
        c.setStrokeColor(LINE)
        c.setLineWidth(0.6)
        for frac in (0.25, 0.5, 0.75, 1.0):
            path = c.beginPath()
            for i in range(n):
                x, y = point(i, frac)
                path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
            path.close()
            c.drawPath(path, stroke=1, fill=0)
        for i in range(n):
            x, y = point(i, 1.0)
            c.line(cx, cy, x, y)
        path = c.beginPath()
        for i, dim in enumerate(self.dims):
            x, y = point(i, max(0.02, min(1, dim["score"] / 100.0)))
            path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
        path.close()
        c.setFillColor(GREEN)
        c.setFillAlpha(0.22)
        c.setStrokeColor(GREEN)
        c.setLineWidth(1.6)
        c.drawPath(path, stroke=1, fill=1)
        c.setFillAlpha(1)
        for i, dim in enumerate(self.dims):
            x, y = point(i, max(0.02, min(1, dim["score"] / 100.0)))
            c.setFillColor(GOLD)
            c.circle(x, y, 2.4, stroke=0, fill=1)
            lx, ly = point(i, 1.19)
            c.setFillColor(INK)
            c.setFont(SANS_BOLD, 7.2)
            label = dim["label"][:22]
            if lx < cx - 5:
                c.drawRightString(lx, ly - 2, label)
            elif lx > cx + 5:
                c.drawString(lx, ly - 2, label)
            else:
                c.drawCentredString(lx, ly - 2, label)
        c.restoreState()


def _draw_cover(canvas, doc):
    w, h = A4
    canvas.saveState()
    canvas.setFillColor(FOREST)
    canvas.rect(0, 0, w, h, stroke=0, fill=1)
    canvas.setStrokeColor(GOLD)
    canvas.setFillAlpha(0.10)
    for r in (70 * mm, 95 * mm, 120 * mm):
        canvas.circle(w + 20 * mm, h - 10 * mm, r, stroke=1, fill=0)
    canvas.setFillAlpha(1)
    canvas.setStrokeColor(GOLD)
    canvas.setLineWidth(0.8)
    canvas.line(18 * mm, h - 20 * mm, 42 * mm, h - 20 * mm)
    canvas.setFillColor(SOFT)
    canvas.setFont(SANS, 7.5)
    canvas.drawString(18 * mm, 14 * mm, "(c) 2026 Traitence  |  Bengaluru, Karnataka, India  |  traitence.me")
    canvas.setFillColor(LIME)
    canvas.drawRightString(w - 18 * mm, 14 * mm, "CONFIDENTIAL | PERSONAL REPORT")
    canvas.restoreState()


def _draw_body(canvas, doc):
    w, h = A4
    canvas.saveState()
    canvas.setFillColor(CREAM)
    canvas.rect(0, 0, w, h, stroke=0, fill=1)
    canvas.setFillColor(GREEN)
    canvas.rect(0, h - 3 * mm, w, 3 * mm, stroke=0, fill=1)
    canvas.setFillColor(GREEN)
    canvas.setFont(SANS_BOLD, 8)
    canvas.drawString(18 * mm, h - 13 * mm, "TRAITENCE")
    canvas.setFillColor(SOFT)
    canvas.setFont(SANS, 7)
    canvas.drawRightString(w - 18 * mm, h - 13 * mm, "PERSONAL ASSESSMENT REPORT")
    canvas.setStrokeColor(LINE)
    canvas.setLineWidth(0.6)
    canvas.line(18 * mm, 17 * mm, w - 18 * mm, 17 * mm)
    canvas.setFillColor(SOFT)
    canvas.setFont(SANS, 7.5)
    canvas.drawString(18 * mm, 11 * mm, "(c) 2026 Traitence  |  Bengaluru, Karnataka, India  |  traitence.me")
    canvas.setFillColor(GREEN)
    canvas.setFont(SANS_BOLD, 8)
    canvas.drawRightString(w - 18 * mm, 11 * mm, f"{doc.page - 1:02d}")
    canvas.restoreState()


class ReportDocTemplate(BaseDocTemplate):
    def __init__(self, buffer: io.BytesIO, title: str):
        super().__init__(buffer, pagesize=A4, title=title, author="Traitence", subject="Personal Assessment Report")
        w, h = A4
        cover_frame = Frame(18 * mm, 20 * mm, w - 36 * mm, h - 42 * mm, id="cover", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        body_frame = Frame(18 * mm, 22 * mm, w - 36 * mm, h - 40 * mm, id="body", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        self.addPageTemplates([
            PageTemplate(id="cover", frames=[cover_frame], onPage=_draw_cover),
            PageTemplate(id="body", frames=[body_frame], onPage=_draw_body),
        ])


def _style(name, **kwargs):
    defaults = {"fontName": SANS, "fontSize": 9.5, "leading": 14.5, "textColor": INK, "alignment": TA_LEFT}
    defaults.update(kwargs)
    return ParagraphStyle(name, **defaults)


S_EYEBROW = _style("eyebrow", fontName=SANS_BOLD, fontSize=8, leading=12, textColor=GOLD)
S_COVER_TITLE = _style("coverTitle", fontName=SERIF_BOLD, fontSize=25, leading=31, textColor=CREAM)
S_COVER_META = _style("coverMeta", fontName=SANS, fontSize=9.5, leading=14, textColor=LIME)
S_COVER_QUOTE = _style("coverQuote", fontName=SERIF_ITALIC, fontSize=11.5, leading=18, textColor=CREAM)
S_COVER_CARD_TITLE = _style("coverCardTitle", fontName=SERIF_BOLD, fontSize=13, leading=17, textColor=CREAM)
S_COVER_CARD_BODY = _style("coverCardBody", fontName=SANS, fontSize=8.5, leading=12, textColor=LIME)
S_SEC_NUM = _style("secNum", fontName=SERIF_BOLD, fontSize=11, leading=14, textColor=GOLD)
S_SEC_TITLE = _style("secTitle", fontName=SERIF_BOLD, fontSize=17, leading=22, textColor=FOREST)
S_BODY = _style("body", fontSize=10, leading=16)
S_BODY_SMALL = _style("bodySmall", fontSize=9, leading=13.5, textColor=MUTED)
S_QUOTE = _style("quote", fontName=SERIF_ITALIC, fontSize=10.5, leading=17, textColor=GREEN)
S_CARD_TITLE = _style("cardTitle", fontName=SERIF_BOLD, fontSize=12, leading=16, textColor=FOREST)
S_FIELD_LABEL = _style("fieldLabel", fontName=SANS_BOLD, fontSize=7.5, leading=11, textColor=SOFT)
S_FIELD_BODY = _style("fieldBody", fontSize=9, leading=13.5, textColor=INK)
S_BADGE = _style("badge", fontName=SANS_BOLD, fontSize=7.5, leading=10, textColor=GREEN, alignment=TA_CENTER)
S_METRIC = _style("metric", fontName=SERIF_BOLD, fontSize=20, leading=24, textColor=GREEN, alignment=TA_CENTER)
S_METRIC_LABEL = _style("metricLabel", fontName=SANS_BOLD, fontSize=7.5, leading=10, textColor=SOFT, alignment=TA_CENTER)
S_DISCLAIMER = _style("disclaimer", fontName=SANS, fontSize=8, leading=12, textColor=SOFT)


def _section(number: str, title: str) -> list:
    return [
        CondPageBreak(30 * mm),
        Paragraph(number, S_SEC_NUM),
        Spacer(1, 1.5 * mm),
        Paragraph(title, S_SEC_TITLE),
        Spacer(1, 3 * mm),
    ]


def _identity_table(archetype: dict, figure: dict, width: float) -> Table | None:
    cells = []
    for label, item in (("ARCHETYPE", archetype), ("HISTORICAL LENS", figure)):
        if not isinstance(item, dict) or not item.get("name"):
            continue
        body = _text(item.get("tagline") or item.get("role") or item.get("story") or "", 150)
        cells.append([
            Paragraph(label, S_COVER_CARD_BODY),
            Spacer(1, 2 * mm),
            Paragraph(_text(item.get("name"), 80), S_COVER_CARD_TITLE),
            Spacer(1, 1 * mm),
            Paragraph(body, S_COVER_CARD_BODY),
        ])
    if not cells:
        return None
    col_w = width / len(cells)
    data = [[cells]]
    t = Table(data, colWidths=[col_w] * len(cells))
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), DARK_PANEL),
        ("BOX", (0, 0), (-1, -1), 0.6, GOLD),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return t


def _card(flowables: list, width: float, background: colors.Color = WHITE, accent: colors.Color = GREEN) -> Table:
    inner = [[flowables]]
    t = Table(inner, colWidths=[width])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), background),
        ("LINEBEFORE", (0, 0), (0, -1), 2.2, accent),
        ("BOX", (0, 0), (-1, -1), 0.4, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 11),
        ("RIGHTPADDING", (0, 0), (-1, -1), 11),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
    ]))
    return t


def build_report_pdf(record, module_code: str = "") -> bytes:
    report = record.report or {}
    module_id = str(module_code or getattr(record, "module_id", "") or "").upper()
    module_name = str(report.get("module_name") or record.summary or module_id or "Assessment Report")
    overall = _score(getattr(record, "overall_score", None))
    dims = _dims_from_report(record, report)
    details = _dimension_details(report)
    summary = _text(report.get("summary") or record.summary or "", 2600)
    short_desc = _text(report.get("short_description") or "", 500)
    friend_note = _text(report.get("friend_note") or "", 1400)
    timing_note = _text(report.get("timing_note") or "", 500)
    archetype = record.archetype or report.get("archetype") or {}
    figure = record.historical_figure or report.get("historical_figure") or {}
    completed = getattr(record, "completed_at", None)
    date_label = completed.strftime("%d %B %Y") if hasattr(completed, "strftime") else ""
    category = "Intelligence & cognitive ability" if module_id == "IQ" else "Self-discovery"

    buffer = io.BytesIO()
    doc = ReportDocTemplate(buffer, title=f"Traitence Report — {module_name}")
    width = A4[0] - 36 * mm
    story: list = []

    # Cover page
    story += [
        Spacer(1, 14 * mm),
        Paragraph("TRAITENCE", S_EYEBROW),
        Spacer(1, 3 * mm),
        Paragraph("PERSONAL ASSESSMENT REPORT", S_COVER_META),
        Spacer(1, 14 * mm),
        Paragraph(_text(module_name, 140), S_COVER_TITLE),
        Spacer(1, 5 * mm),
        Paragraph(f"{category}  |  {date_label}", S_COVER_META),
        Spacer(1, 8 * mm),
        ScoreDial(54 * mm, overall, "Overall score", dark=True),
        Spacer(1, 9 * mm),
    ]
    if short_desc:
        story += [Paragraph(short_desc, S_COVER_QUOTE), Spacer(1, 8 * mm)]
    identity = _identity_table(archetype, figure, width)
    if identity:
        story += [identity]
    story += [NextPageTemplate("body"), PageBreak()]

    # Executive summary
    story += _section("01", "Executive summary")
    if summary:
        story += [Paragraph(summary, S_BODY), Spacer(1, 4 * mm)]
    if friend_note:
        story += [_card([Paragraph(friend_note, S_QUOTE)], width, WARM, GOLD), Spacer(1, 4 * mm)]
    if module_id == "IQ":
        iq_score = _score((report.get("traitence_iq") or {}).get("score") or getattr(record, "traitence_iq", None))
        if iq_score is not None:
            metrics = [[
                [Paragraph(f"{iq_score:.0f}", S_METRIC), Paragraph("TRAITENCE IQ", S_METRIC_LABEL)],
                [Paragraph(f"{overall:.1f}" if overall is not None else "—", S_METRIC), Paragraph("WEIGHTED SCORE", S_METRIC_LABEL)],
            ]]
            mt = Table(metrics, colWidths=[width / 2] * 2)
            mt.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), WARM),
                ("BOX", (0, 0), (-1, -1), 0.5, GOLD),
                ("LINEAFTER", (0, 0), (0, -1), 0.5, LINE),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
            ]))
            story += [mt, Spacer(1, 4 * mm)]
    if timing_note:
        story += [Paragraph(timing_note, S_BODY_SMALL), Spacer(1, 3 * mm)]

    # Dimension profile
    if dims:
        story += _section("02", "Your dimension profile")
        story += [DimensionBars(dims, width), Spacer(1, 4 * mm)]
        if len(dims) >= 3:
            radar = RadarChart(dims, 84 * mm)
            story += [Paragraph("PATTERN ACROSS DIMENSIONS", S_FIELD_LABEL), Spacer(1, 2 * mm), radar, Spacer(1, 2 * mm)]

        story += _section("03", "Dimension deep dive")
        fields = [
            ("WHAT THIS MEANS", "meaning"),
            ("RESPONSE-GROUNDED TENDENCIES", "behavioral_tendencies"),
            ("POSSIBLE BLIND SPOTS", "potential_blind_spots"),
            ("AT WORK & IN LIFE", "professional_personal_implications"),
            ("DEVELOPMENT EXERCISES", "development_exercises"),
        ]
        for dim in dims:
            detail = details.get(dim["domain"]) or details.get(dim["label"].lower()) or {}
            inner = [
                Paragraph(dim["label"], S_CARD_TITLE),
                Spacer(1, 1 * mm),
                Paragraph(f"{dim['score']:.0f} / 100   |   {_band(dim['score'])}", S_FIELD_LABEL),
                Spacer(1, 3 * mm),
            ]
            added = False
            for label, key in fields:
                value = _text(detail.get(key), 1500)
                if value:
                    inner += [Paragraph(label, S_FIELD_LABEL), Spacer(1, 0.6 * mm), Paragraph(value, S_FIELD_BODY), Spacer(1, 2.2 * mm)]
                    added = True
            if not added:
                inner += [Paragraph(_text(detail.get("interpretation") or summary, 900), S_FIELD_BODY)]
            story += [CondPageBreak(38 * mm), _card(inner, width, WHITE, GREEN if dim["score"] >= 50 else GOLD), Spacer(1, 3.5 * mm)]

    # Key patterns
    insights = [item for item in (report.get("insights") or []) if isinstance(item, dict)]
    if insights:
        story += _section("04", "Key patterns")
        for idx, item in enumerate(insights, 1):
            title = _text(item.get("title") or item.get("label") or f"Pattern {idx}", 120)
            body = _text(item.get("insight") or item.get("interpretation") or "", 1600)
            action = _text(item.get("action") or "", 600)
            if not body:
                continue
            inner = [Paragraph(title, S_CARD_TITLE), Spacer(1, 1.5 * mm), Paragraph(body, S_FIELD_BODY)]
            if action:
                inner += [Spacer(1, 2 * mm), Paragraph("TRY THIS", S_FIELD_LABEL), Spacer(1, 0.5 * mm), Paragraph(action, S_FIELD_BODY)]
            story += [CondPageBreak(34 * mm), _card(inner, width, WARM, GOLD), Spacer(1, 3 * mm)]

    # IQ interpretation
    interpretation = report.get("interpretation") if isinstance(report.get("interpretation"), dict) else {}
    if interpretation:
        story += _section("05", "Cognitive interpretation")
        for label, key in (("EXECUTIVE SUMMARY", "executive_summary"), ("OVERALL INTERPRETATION", "overall_interpretation"),
                           ("DIFFICULTY ANALYSIS", "difficulty_analysis"), ("MEMORY ANALYSIS", "memory_analysis"),
                           ("RESPONSE TIME", "response_time_analysis"), ("CLOSING NOTE", "closing_note")):
            value = _text(interpretation.get(key), 1800)
            if value:
                story += [Paragraph(label, S_FIELD_LABEL), Spacer(1, 0.8 * mm), Paragraph(value, S_FIELD_BODY), Spacer(1, 3 * mm)]
        for label, key in (("COGNITIVE STRENGTHS", "cognitive_strengths"), ("DEVELOPMENT AREAS", "development_areas"),
                           ("PERSONALISED RECOMMENDATIONS", "personalised_recommendations"), ("INTERPRETATION LIMITATIONS", "interpretation_limitations")):
            items = interpretation.get(key)
            if isinstance(items, list) and items:
                story += [Paragraph(label, S_FIELD_LABEL), Spacer(1, 1 * mm)]
                for entry in items:
                    story += [Paragraph(f"•  {_text(entry, 600)}", S_FIELD_BODY), Spacer(1, 1.2 * mm)]
                story += [Spacer(1, 2 * mm)]

    # Question-by-question review
    questions = record.questions if isinstance(getattr(record, "questions", None), list) else []
    answers = record.answers if isinstance(getattr(record, "answers", None), dict) else {}
    q_insights = record.question_insights if isinstance(getattr(record, "question_insights", None), list) else []
    if not q_insights and questions:
        q_insights = []
        for q in questions:
            if not isinstance(q, dict):
                continue
            num = q.get("number")
            ans = answers.get(str(num), answers.get(num))
            if ans is None or str(ans).strip() == "":
                continue
            q_insights.append({
                "number": num,
                "question": q.get("question"),
                "answer": ans,
                "domain": q.get("domain"),
                "insight": "",
            })
    if q_insights:
        story += _section("06", "Question-by-question review")
        story += [Paragraph("For each question, this shows your selected answer and what it may indicate. There are no right or wrong choices unless the assessment is scored for correctness; read each note alongside your other answers.", S_BODY_SMALL), Spacer(1, 3 * mm)]
        for idx, row in enumerate(q_insights, 1):
            if not isinstance(row, dict):
                continue
            number = _text(row.get("number") or idx, 20)
            domain = _text(row.get("domain") or "", 60)
            question = _text(row.get("question") or "", 1200)
            answer = _text(row.get("answer") or row.get("user_answer") or "", 1200)
            insight = _text(row.get("insight") or row.get("explanation") or "", 2200)
            correct = row.get("correct")
            meta_parts = [f"Q{number}"]
            if domain:
                meta_parts.append(domain.replace("_", " "))
            if isinstance(correct, bool):
                meta_parts.append("Correct" if correct else "Not correct")
            inner = [
                Paragraph(" | ".join(meta_parts), S_FIELD_LABEL),
                Spacer(1, 1 * mm),
                Paragraph(question or "(Question text unavailable)", S_CARD_TITLE),
                Spacer(1, 2 * mm),
                Paragraph("YOUR ANSWER", S_FIELD_LABEL),
                Spacer(1, 0.6 * mm),
                Paragraph(answer or "(No answer recorded)", S_FIELD_BODY),
            ]
            if insight:
                inner += [Spacer(1, 2 * mm), Paragraph("WHAT THIS TELLS US", S_FIELD_LABEL), Spacer(1, 0.6 * mm), Paragraph(insight, S_FIELD_BODY)]
            story += [CondPageBreak(34 * mm), _card(inner, width, WHITE, GREEN), Spacer(1, 3 * mm)]

    # Closing page
    story += _section("07", "Your next steps")
    exercises = []
    for detail in details.values():
        ex = _text(detail.get("development_exercises"), 600)
        if ex:
            exercises.append(ex)
    for item in insights:
        act = _text(item.get("action"), 500)
        if act:
            exercises.append(act)
    recs = interpretation.get("personalised_recommendations") if isinstance(interpretation, dict) else []
    if isinstance(recs, list):
        exercises += [_text(r, 500) for r in recs if r]
    if exercises:
        for idx, item in enumerate(exercises[:8], 1):
            story += [CondPageBreak(22 * mm), _card([Paragraph(f"{idx:02d}", S_SEC_NUM), Spacer(1, 1 * mm), Paragraph(item, S_FIELD_BODY)], width, WHITE, LIME), Spacer(1, 2.5 * mm)]
    else:
        story += [Paragraph("Revisit your dimension profile above and choose one small habit to try this week. Progress comes from reflection followed by action, not from a single score.", S_BODY), Spacer(1, 4 * mm)]
    story += [
        Spacer(1, 8 * mm),
        _card([
            Paragraph("ABOUT THIS REPORT", S_FIELD_LABEL),
            Spacer(1, 1.5 * mm),
            Paragraph("Traitence is a self-discovery platform. This report reflects your responses on this attempt and is not a clinical diagnosis, IQ certification, or a fixed measure of ability. Shares are private to your account.", S_DISCLAIMER),
            Spacer(1, 2 * mm),
            Paragraph("traitence.me  |  Terms and Conditions: traitence.me/tac  |  Support: hey@traitence.me", S_DISCLAIMER),
        ], width, WARM, GOLD),
    ]

    doc.build(story)
    return buffer.getvalue()
