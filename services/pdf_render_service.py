"""Render report models to professional PDF bytes (reportlab + Plotly/kaleido)."""

from __future__ import annotations

import io
import re
from datetime import datetime
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    HRFlowable,
    Image,
    KeepTogether,
    ListFlowable,
    ListItem,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

NAVY = colors.HexColor("#0f2744")
STEEL = colors.HexColor("#1e3a5f")
SLATE = colors.HexColor("#5a6a7a")
RULE = colors.HexColor("#c5d0dc")
ROW_ALT = colors.HexColor("#f4f7fb")
HEADER_BG = colors.HexColor("#e8eef5")
ACCENT_GREEN = colors.HexColor("#1f7a4c")
ACCENT_RED = colors.HexColor("#b42318")
ACCENT_AMBER = colors.HexColor("#b78103")
SIGNAL_SUPPORT_BG = colors.HexColor("#e7f6ee")
SIGNAL_SUPPORT_FG = colors.HexColor("#1a7f4e")
SIGNAL_DEFENSE_BG = colors.HexColor("#fdecea")
SIGNAL_DEFENSE_FG = colors.HexColor("#c0392b")
SIGNAL_MIXED_BG = colors.HexColor("#fff7e0")
SIGNAL_MIXED_FG = colors.HexColor("#a67c00")


def figure_to_png_bytes(fig: Any, *, width: int = 960, height: int = 560) -> bytes | None:
    """Export a Plotly figure to PNG bytes. Returns None when kaleido/export fails."""
    if fig is None:
        return None
    try:
        return fig.to_image(format="png", width=width, height=height, scale=1.35)
    except Exception:  # noqa: BLE001 - chart export must never abort the PDF
        try:
            import plotly.io as pio

            return pio.to_image(fig, format="png", width=width, height=height, scale=1.35)
        except Exception:  # noqa: BLE001
            return None


def render_report_pdf(report: dict[str, Any]) -> bytes:
    """Render a structured report dict into PDF bytes."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.7 * inch,
        bottomMargin=0.7 * inch,
        title=str(report.get("title") or "StockInsightPro Report"),
        author="StockInsightPro",
    )
    styles = _styles()
    story: list[Any] = []

    _append_cover(story, report, styles)
    story.append(PageBreak())

    story.append(Paragraph("Executive Summary", styles["Heading1"]))
    story.append(HRFlowable(width="100%", thickness=1, color=STEEL, spaceAfter=10))
    for paragraph in report.get("executive_summary") or []:
        story.append(Paragraph(_rich_text(str(paragraph)), styles["Body"]))
        story.append(Spacer(1, 0.08 * inch))

    if report.get("scorecards"):
        story.append(Spacer(1, 0.06 * inch))
        story.append(Paragraph("Pillar scorecard", styles["Heading2"]))
        story.append(_scorecard_table(report["scorecards"], styles))
        story.append(Spacer(1, 0.12 * inch))

    toc = [str(ch.get("title") or "Chapter") for ch in (report.get("chapters") or [])]
    if toc:
        story.append(Paragraph("Contents", styles["Heading2"]))
        for index, title in enumerate(toc, start=1):
            story.append(Paragraph(_rich_text(f"{index}. {title}"), styles["TOCItem"]))
        story.append(Spacer(1, 0.08 * inch))

    for chapter in report.get("chapters") or []:
        story.append(PageBreak())
        _append_chapter(story, chapter, styles)

    def _on_page(canvas, doc_):
        canvas.saveState()
        canvas.setStrokeColor(RULE)
        canvas.setLineWidth(0.6)
        canvas.line(0.65 * inch, letter[1] - 0.45 * inch, letter[0] - 0.65 * inch, letter[1] - 0.45 * inch)
        canvas.line(0.65 * inch, 0.45 * inch, letter[0] - 0.65 * inch, 0.45 * inch)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(SLATE)
        header = str(report.get("title") or "StockInsightPro")
        canvas.drawString(0.65 * inch, letter[1] - 0.35 * inch, header[:90])
        canvas.drawRightString(
            letter[0] - 0.65 * inch,
            letter[1] - 0.35 * inch,
            f"{report.get('depth') or ''} · {report.get('generated_at') or ''}",
        )
        canvas.drawCentredString(letter[0] / 2.0, 0.28 * inch, f"Page {doc_.page}")
        canvas.drawString(0.65 * inch, 0.28 * inch, "StockInsightPro · Analytical commentary only")
        canvas.restoreState()

    doc.build(story, onFirstPage=_on_page, onLaterPages=_on_page)
    return buffer.getvalue()


def _append_cover(story: list[Any], report: dict[str, Any], styles: dict[str, ParagraphStyle]) -> None:
    story.append(Spacer(1, 0.35 * inch))
    story.append(
        Table(
            [[Paragraph("<b>STOCKINSIGHTPRO</b>", styles["Brand"])]],
            colWidths=[7.2 * inch],
        )
    )
    story[-1].setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), NAVY),
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                ("TOPPADDING", (0, 0), (-1, -1), 12),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 12),
            ]
        )
    )
    story.append(Spacer(1, 0.35 * inch))
    story.append(Paragraph(_escape(str(report.get("title") or "Research Report")), styles["CoverTitle"]))
    if report.get("subtitle"):
        story.append(Paragraph(_escape(str(report["subtitle"])), styles["CoverSubtitle"]))
    story.append(Spacer(1, 0.2 * inch))

    direction = str(report.get("direction") or "")
    if direction:
        badge_color = {
            "green": ACCENT_GREEN,
            "red": ACCENT_RED,
            "yellow": ACCENT_AMBER,
        }.get(str(report.get("color") or "yellow"), ACCENT_AMBER)
        score = float(report.get("score") or 0.0)
        story.append(
            _direction_banner(
                direction,
                score,
                badge_color,
                styles,
            )
        )
        story.append(Spacer(1, 0.2 * inch))

    meta_rows = [
        ["Generated", str(report.get("generated_at") or datetime.now().strftime("%Y-%m-%d %H:%M"))],
        ["Report depth", str(report.get("depth") or "Light")],
    ]
    if report.get("ticker"):
        meta_rows.insert(0, ["Symbol", str(report["ticker"])])
    meta = Table(
        [
            [
                Paragraph(f"<b>{_escape(label)}</b>", styles["MetaLabel"]),
                Paragraph(_escape(value), styles["MetaValue"]),
            ]
            for label, value in meta_rows
        ],
        colWidths=[1.6 * inch, 5.4 * inch],
    )
    meta.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), HEADER_BG),
                ("BOX", (0, 0), (-1, -1), 0.5, RULE),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, RULE),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(meta)
    story.append(Spacer(1, 0.25 * inch))
    story.append(
        Paragraph(
            "This document consolidates live technical, fundamental, options, and news research "
            "produced by StockInsightPro. It is analytical commentary only and not investment advice. "
            "Sections without live data are omitted or marked unavailable — synthetic filler is not used.",
            styles["Disclaimer"],
        )
    )


def _direction_banner(
    direction: str,
    score: float,
    badge_color: Any,
    styles: dict[str, ParagraphStyle],
) -> Table:
    cell = Paragraph(
        f"<font color='white'><b>Net lean: {_escape(direction)}</b> &nbsp;&nbsp; "
        f"Composite score: {score:+.1f}</font>",
        styles["BannerText"],
    )
    table = Table([[cell]], colWidths=[7.2 * inch])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), badge_color),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
            ]
        )
    )
    return table


def _append_chapter(story: list[Any], chapter: dict[str, Any], styles: dict[str, ParagraphStyle]) -> None:
    story.append(Paragraph(_escape(str(chapter.get("title") or "Chapter")), styles["Heading1"]))
    story.append(HRFlowable(width="100%", thickness=1.2, color=STEEL, spaceAfter=8))
    if chapter.get("subtitle"):
        story.append(Paragraph(_rich_text(str(chapter["subtitle"])), styles["ChapterSubtitle"]))
        story.append(Spacer(1, 0.08 * inch))

    _append_block_content(story, chapter, styles)

    for section in chapter.get("sections") or []:
        heading = str(section.get("heading") or "").strip()
        if heading:
            story.append(Spacer(1, 0.1 * inch))
            story.append(Paragraph(_escape(heading), styles["Heading2"]))
            story.append(HRFlowable(width="100%", thickness=0.5, color=RULE, spaceAfter=6))
        _append_block_content(story, section, styles)


def _append_block_content(story: list[Any], block: dict[str, Any], styles: dict[str, ParagraphStyle]) -> None:
    for paragraph in block.get("paragraphs") or []:
        text = str(paragraph).strip()
        if not text:
            continue
        _append_markdown_text(story, text, styles)

    bullets = block.get("bullets") or []
    if bullets:
        items = []
        for item in bullets:
            text, tone = _bullet_parts(item)
            if not text:
                continue
            if tone:
                fg = _tone_fg(tone)
                para_html = f"<font color='{_hex_color(fg)}'>{_rich_text(text)}</font>"
                bullet_color = fg
            else:
                para_html = _rich_text(text)
                bullet_color = STEEL
            items.append(
                ListItem(
                    Paragraph(para_html, styles["Body"]),
                    leftIndent=10,
                    bulletColor=bullet_color,
                )
            )
        if items:
            story.append(ListFlowable(items, bulletType="bullet", start="•", leftIndent=12))
            story.append(Spacer(1, 0.08 * inch))

    for table in block.get("tables") or []:
        title = table.get("title")
        if title:
            story.append(Paragraph(_escape(str(title)), styles["TableTitle"]))
        story.append(_data_table(table, styles))
        story.append(Spacer(1, 0.12 * inch))

    for image in block.get("images") or []:
        png = image.get("png")
        caption = image.get("caption") or ""
        if not png:
            story.append(
                Paragraph(
                    _escape(caption or "Chart unavailable for this section."),
                    styles["ChartNote"],
                )
            )
            continue
        width_in = float(image.get("width_in") or 6.9)
        height_in = float(image.get("height_in") or 4.0)
        block_flow: list[Any] = []
        try:
            block_flow.append(Image(io.BytesIO(png), width=width_in * inch, height=height_in * inch))
        except Exception:  # noqa: BLE001
            block_flow.append(Paragraph(_escape("Chart image could not be embedded."), styles["ChartNote"]))
        if caption:
            block_flow.append(Paragraph(_escape(str(caption)), styles["ChartNote"]))
        story.append(KeepTogether(block_flow))
        story.append(Spacer(1, 0.12 * inch))


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "Brand": ParagraphStyle(
            "Brand",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=13,
            leading=16,
            textColor=colors.white,
            alignment=TA_LEFT,
        ),
        "CoverTitle": ParagraphStyle(
            "CoverTitle",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=20,
            leading=24,
            textColor=NAVY,
            alignment=TA_LEFT,
            spaceAfter=6,
        ),
        "CoverSubtitle": ParagraphStyle(
            "CoverSubtitle",
            parent=base["Normal"],
            fontSize=11,
            leading=14,
            textColor=SLATE,
            alignment=TA_LEFT,
            spaceAfter=4,
        ),
        "BannerText": ParagraphStyle(
            "BannerText",
            parent=base["Normal"],
            fontSize=11,
            leading=14,
            textColor=colors.white,
        ),
        "Heading1": ParagraphStyle(
            "H1Custom",
            parent=base["Heading1"],
            fontName="Helvetica-Bold",
            fontSize=14,
            leading=18,
            textColor=NAVY,
            spaceBefore=2,
            spaceAfter=4,
        ),
        "Heading2": ParagraphStyle(
            "H2Custom",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=11,
            leading=14,
            textColor=STEEL,
            spaceBefore=6,
            spaceAfter=4,
        ),
        "Heading3": ParagraphStyle(
            "H3Custom",
            parent=base["Heading3"] if "Heading3" in base else base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=10,
            leading=13,
            textColor=STEEL,
            spaceBefore=8,
            spaceAfter=3,
        ),
        "ChapterSubtitle": ParagraphStyle(
            "ChapterSubtitle",
            parent=base["Normal"],
            fontSize=9.5,
            leading=12,
            textColor=SLATE,
        ),
        "Body": ParagraphStyle(
            "BodyCustom",
            parent=base["BodyText"],
            fontSize=9.5,
            leading=13,
            alignment=TA_JUSTIFY,
            textColor=colors.HexColor("#1c2430"),
            spaceAfter=3,
        ),
        "TOCItem": ParagraphStyle(
            "TOCItem",
            parent=base["Normal"],
            fontSize=9.5,
            leading=13,
            textColor=colors.HexColor("#1c2430"),
            leftIndent=8,
            spaceAfter=2,
        ),
        "MetaLabel": ParagraphStyle(
            "MetaLabel",
            parent=base["Normal"],
            fontSize=9,
            leading=11,
            textColor=STEEL,
        ),
        "MetaValue": ParagraphStyle(
            "MetaValue",
            parent=base["Normal"],
            fontSize=9,
            leading=11,
            textColor=colors.HexColor("#1c2430"),
        ),
        "Disclaimer": ParagraphStyle(
            "DisclaimerCustom",
            parent=base["BodyText"],
            fontSize=8,
            leading=11,
            textColor=SLATE,
            alignment=TA_LEFT,
        ),
        "ChartNote": ParagraphStyle(
            "ChartNoteCustom",
            parent=base["BodyText"],
            fontSize=8,
            leading=10,
            textColor=SLATE,
            alignment=TA_LEFT,
            spaceBefore=2,
            spaceAfter=4,
        ),
        "TableTitle": ParagraphStyle(
            "TableTitle",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9,
            leading=11,
            textColor=STEEL,
            spaceBefore=4,
            spaceAfter=4,
        ),
        "TableCell": ParagraphStyle(
            "TableCellCustom",
            parent=base["BodyText"],
            fontSize=8,
            leading=10,
            textColor=colors.HexColor("#1c2430"),
        ),
        # Paragraph textColor wins over TableStyle TEXTCOLOR — headers must be white explicitly.
        "TableHeader": ParagraphStyle(
            "TableHeaderCustom",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10,
            textColor=colors.white,
        ),
    }


def _escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )


def _rich_text(text: str) -> str:
    """Escape HTML then restore simple markdown bold markers."""
    cleaned = _strip_inline_markdown_noise(str(text))
    escaped = _escape(cleaned)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)


def _strip_inline_markdown_noise(text: str) -> str:
    """Remove leftover heading markers if a line was not split as a heading."""
    return re.sub(r"^#{1,6}\s*", "", text.strip())


def _append_markdown_text(
    story: list[Any],
    text: str,
    styles: dict[str, ParagraphStyle],
) -> None:
    """Render markdown-ish narrative (headings, bullets, paragraphs) into PDF flowables."""
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    bullet_buffer: list[str] = []

    def flush_bullets() -> None:
        nonlocal bullet_buffer
        if not bullet_buffer:
            return
        items = [
            ListItem(
                Paragraph(_rich_text(item), styles["Body"]),
                leftIndent=10,
                bulletColor=STEEL,
            )
            for item in bullet_buffer
        ]
        story.append(ListFlowable(items, bulletType="bullet", start="•", leftIndent=12))
        story.append(Spacer(1, 0.06 * inch))
        bullet_buffer = []

    for raw_line in lines:
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            flush_bullets()
            continue

        heading_match = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading_match:
            flush_bullets()
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            style_name = "Heading1" if level <= 2 else "Heading2" if level == 3 else "Heading3"
            story.append(Paragraph(_rich_text(title), styles[style_name]))
            if level <= 3:
                story.append(HRFlowable(width="100%", thickness=0.4, color=RULE, spaceAfter=4))
            else:
                story.append(Spacer(1, 0.04 * inch))
            continue

        bullet_match = re.match(r"^[-*•]\s+(.*)$", stripped)
        if bullet_match:
            bullet_buffer.append(bullet_match.group(1).strip())
            continue

        flush_bullets()
        story.append(Paragraph(_rich_text(stripped), styles["Body"]))
        story.append(Spacer(1, 0.05 * inch))

    flush_bullets()


def _scorecard_table(scorecards: list[dict[str, Any]], styles: dict[str, ParagraphStyle]) -> Table:
    header = [
        Paragraph("<b>Pillar</b>", styles["TableCell"]),
        Paragraph("<b>Lean</b>", styles["TableCell"]),
        Paragraph("<b>Signal</b>", styles["TableCell"]),
        Paragraph("<b>Score</b>", styles["TableCell"]),
    ]
    rows = [header]
    tones: list[str] = []
    for card in scorecards:
        score = float(card.get("score") or 0.0)
        tone = _tone_from_score(score)
        tones.append(tone)
        fg = _tone_fg(tone)
        rows.append(
            [
                Paragraph(_escape(str(card.get("pillar") or "")), styles["TableCell"]),
                Paragraph(_escape(str(card.get("label") or "")), styles["TableCell"]),
                Paragraph(
                    f"<font color='{_hex_color(fg)}'><b>{_escape(_signal_marker(tone))}</b></font>",
                    styles["TableCell"],
                ),
                Paragraph(
                    f"<font color='{_hex_color(fg)}'><b>{_escape(f'{score:+.1f}')}</b></font>",
                    styles["TableCell"],
                ),
            ]
        )
    table = Table(rows, colWidths=[2.15 * inch, 2.35 * inch, 1.25 * inch, 0.85 * inch])
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), HEADER_BG),
        ("TEXTCOLOR", (0, 0), (-1, 0), STEEL),
        ("BOX", (0, 0), (-1, -1), 0.6, RULE),
        ("INNERGRID", (0, 0), (-1, -1), 0.35, RULE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]
    for idx, tone in enumerate(tones, start=1):
        style_cmds.append(("BACKGROUND", (0, idx), (-1, idx), _tone_bg(tone)))
    table.setStyle(TableStyle(style_cmds))
    return table


def _data_table(table_spec: dict[str, Any], styles: dict[str, ParagraphStyle]) -> Table:
    columns = [str(col) for col in table_spec.get("columns") or []]
    data_rows = table_spec.get("rows") or []
    row_tones = list(table_spec.get("row_tones") or [])
    header_style = styles.get("TableHeader") or styles["TableCell"]
    header = [Paragraph(_escape(col), header_style) for col in columns]
    body = []
    for row_idx, row in enumerate(data_rows):
        tone = row_tones[row_idx] if row_idx < len(row_tones) else ""
        fg = _tone_fg(tone) if tone else None
        cells = []
        for cell_idx, cell in enumerate(row):
            text = str(cell)
            if fg is not None and cell_idx == 0:
                cells.append(
                    Paragraph(
                        f"<font color='{_hex_color(fg)}'><b>{_escape(text)}</b></font>",
                        styles["TableCell"],
                    )
                )
            else:
                cells.append(Paragraph(_escape(text), styles["TableCell"]))
        body.append(cells)
    table = Table([header, *body], repeatRows=1)
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("BOX", (0, 0), (-1, -1), 0.5, RULE),
        ("INNERGRID", (0, 0), (-1, -1), 0.3, RULE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]
    for idx in range(1, len(body) + 1):
        tone = row_tones[idx - 1] if idx - 1 < len(row_tones) else ""
        if tone:
            style_cmds.append(("BACKGROUND", (0, idx), (-1, idx), _tone_bg(tone)))
        elif idx % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, idx), (-1, idx), ROW_ALT))
    table.setStyle(TableStyle(style_cmds))
    return table


def _tone_from_score(score: float) -> str:
    if score >= 0.25:
        return "Supportive"
    if score <= -0.25:
        return "Defensive"
    return "Mixed"


def _signal_marker(tone: str) -> str:
    return {
        "Supportive": "GREEN · Supportive",
        "Defensive": "RED · Defensive",
        "Mixed": "AMBER · Mixed",
    }.get(str(tone), "AMBER · Mixed")


def _tone_bg(tone: str) -> Any:
    return {
        "Supportive": SIGNAL_SUPPORT_BG,
        "Defensive": SIGNAL_DEFENSE_BG,
        "Mixed": SIGNAL_MIXED_BG,
    }.get(str(tone), SIGNAL_MIXED_BG)


def _tone_fg(tone: str) -> Any:
    return {
        "Supportive": SIGNAL_SUPPORT_FG,
        "Defensive": SIGNAL_DEFENSE_FG,
        "Mixed": SIGNAL_MIXED_FG,
    }.get(str(tone), SIGNAL_MIXED_FG)


def _hex_color(color_obj: Any) -> str:
    try:
        raw = str(color_obj.hexval()).lower().replace("0x", "")
        raw = raw[-6:].rjust(6, "0")
        return f"#{raw}"
    except Exception:  # noqa: BLE001
        return "#1c2430"


def _bullet_parts(item: Any) -> tuple[str, str | None]:
    if isinstance(item, dict):
        return str(item.get("text") or "").strip(), str(item.get("tone") or "Mixed")
    return str(item or "").strip(), None
