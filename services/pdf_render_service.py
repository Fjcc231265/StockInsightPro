"""Render report models to PDF bytes (reportlab + Plotly/kaleido images)."""

from __future__ import annotations

import io
from datetime import datetime
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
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


def figure_to_png_bytes(fig: Any, *, width: int = 900, height: int = 520) -> bytes | None:
    """Export a Plotly figure to PNG bytes. Returns None when kaleido/export fails."""
    if fig is None:
        return None
    try:
        return fig.to_image(format="png", width=width, height=height, scale=1.25)
    except Exception:  # noqa: BLE001 - chart export must never abort the PDF
        try:
            import plotly.io as pio

            return pio.to_image(fig, format="png", width=width, height=height, scale=1.25)
        except Exception:  # noqa: BLE001
            return None


def render_report_pdf(report: dict[str, Any]) -> bytes:
    """Render a structured report dict into PDF bytes."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.7 * inch,
        rightMargin=0.7 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.65 * inch,
        title=str(report.get("title") or "StockInsightPro Report"),
        author="StockInsightPro",
    )
    styles = _styles()
    story: list[Any] = []

    story.append(Paragraph(str(report.get("title") or "StockInsightPro Report"), styles["CoverTitle"]))
    story.append(Spacer(1, 0.15 * inch))
    meta_bits = [
        str(report.get("subtitle") or ""),
        f"Generated: {report.get('generated_at') or datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"Depth: {report.get('depth') or 'Light'}",
    ]
    if report.get("direction"):
        meta_bits.append(f"Net lean: {report['direction']}")
    story.append(Paragraph(" · ".join(bit for bit in meta_bits if bit), styles["Meta"]))
    story.append(Spacer(1, 0.2 * inch))
    story.append(
        Paragraph(
            "Analytical commentary only — not investment advice. "
            "Mock/synthetic filler is disabled for report chapters.",
            styles["Disclaimer"],
        )
    )
    story.append(Spacer(1, 0.25 * inch))

    story.append(Paragraph("Executive Summary", styles["Heading1"]))
    for paragraph in report.get("executive_summary") or []:
        story.append(Paragraph(_escape(str(paragraph)), styles["Body"]))
        story.append(Spacer(1, 0.08 * inch))

    if report.get("scorecards"):
        story.append(Spacer(1, 0.1 * inch))
        story.append(_scorecard_table(report["scorecards"], styles))
        story.append(Spacer(1, 0.15 * inch))

    for chapter in report.get("chapters") or []:
        story.append(PageBreak())
        story.append(Paragraph(_escape(str(chapter.get("title") or "Chapter")), styles["Heading1"]))
        if chapter.get("subtitle"):
            story.append(Paragraph(_escape(str(chapter["subtitle"])), styles["Meta"]))
            story.append(Spacer(1, 0.08 * inch))
        for paragraph in chapter.get("paragraphs") or []:
            story.append(Paragraph(_escape(str(paragraph)), styles["Body"]))
            story.append(Spacer(1, 0.06 * inch))
        bullets = chapter.get("bullets") or []
        if bullets:
            items = [
                ListItem(Paragraph(_escape(str(item)), styles["Body"]), leftIndent=12, bulletColor=colors.HexColor("#1e3a5f"))
                for item in bullets
            ]
            story.append(ListFlowable(items, bulletType="bullet", start="•"))
            story.append(Spacer(1, 0.08 * inch))
        for table in chapter.get("tables") or []:
            story.append(_data_table(table, styles))
            story.append(Spacer(1, 0.12 * inch))
        for image in chapter.get("images") or []:
            png = image.get("png")
            caption = image.get("caption") or ""
            if not png:
                story.append(
                    Paragraph(
                        _escape(caption or "Chart unavailable for this chapter."),
                        styles["ChartNote"],
                    )
                )
                continue
            block = []
            try:
                img = Image(io.BytesIO(png), width=6.8 * inch, height=3.9 * inch)
                block.append(img)
            except Exception:  # noqa: BLE001
                block.append(Paragraph(_escape("Chart image could not be embedded."), styles["ChartNote"]))
            if caption:
                block.append(Paragraph(_escape(str(caption)), styles["ChartNote"]))
            story.append(KeepTogether(block))
            story.append(Spacer(1, 0.12 * inch))

    doc.build(story)
    return buffer.getvalue()


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "CoverTitle": ParagraphStyle(
            "CoverTitle",
            parent=base["Heading1"],
            fontSize=18,
            leading=22,
            textColor=colors.HexColor("#1e3a5f"),
            alignment=TA_CENTER,
            spaceAfter=6,
        ),
        "Heading1": ParagraphStyle(
            "H1Custom",
            parent=base["Heading1"],
            fontSize=14,
            leading=18,
            textColor=colors.HexColor("#1e3a5f"),
            spaceBefore=4,
            spaceAfter=8,
        ),
        "Body": ParagraphStyle(
            "BodyCustom",
            parent=base["BodyText"],
            fontSize=10,
            leading=14,
            alignment=TA_JUSTIFY,
            spaceAfter=4,
        ),
        "Meta": ParagraphStyle(
            "MetaCustom",
            parent=base["BodyText"],
            fontSize=9,
            leading=12,
            textColor=colors.HexColor("#5a6a7a"),
            alignment=TA_CENTER,
        ),
        "Disclaimer": ParagraphStyle(
            "DisclaimerCustom",
            parent=base["BodyText"],
            fontSize=8,
            leading=11,
            textColor=colors.HexColor("#6b7c93"),
            alignment=TA_CENTER,
        ),
        "ChartNote": ParagraphStyle(
            "ChartNoteCustom",
            parent=base["BodyText"],
            fontSize=8,
            leading=10,
            textColor=colors.HexColor("#6b7c93"),
            alignment=TA_LEFT,
            spaceBefore=2,
            spaceAfter=6,
        ),
        "TableCell": ParagraphStyle(
            "TableCellCustom",
            parent=base["BodyText"],
            fontSize=8,
            leading=10,
        ),
    }


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )


def _scorecard_table(scorecards: list[dict[str, Any]], styles: dict[str, ParagraphStyle]) -> Table:
    header = [
        Paragraph("<b>Pillar</b>", styles["TableCell"]),
        Paragraph("<b>Lean</b>", styles["TableCell"]),
        Paragraph("<b>Score</b>", styles["TableCell"]),
    ]
    rows = [header]
    for card in scorecards:
        rows.append(
            [
                Paragraph(_escape(str(card.get("pillar") or "")), styles["TableCell"]),
                Paragraph(_escape(str(card.get("label") or "")), styles["TableCell"]),
                Paragraph(_escape(f"{float(card.get('score') or 0):+.1f}"), styles["TableCell"]),
            ]
        )
    table = Table(rows, colWidths=[2.2 * inch, 2.2 * inch, 1.2 * inch])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d8dee6")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    return table


def _data_table(table_spec: dict[str, Any], styles: dict[str, ParagraphStyle]) -> Table:
    columns = [str(col) for col in table_spec.get("columns") or []]
    data_rows = table_spec.get("rows") or []
    header = [Paragraph(f"<b>{_escape(col)}</b>", styles["TableCell"]) for col in columns]
    body = []
    for row in data_rows:
        body.append([Paragraph(_escape(str(cell)), styles["TableCell"]) for cell in row])
    table = Table([header, *body], repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#d8dee6")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return table
