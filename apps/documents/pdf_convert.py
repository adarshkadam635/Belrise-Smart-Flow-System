"""
Spreadsheet -> PDF, so an uploaded Excel / CSV file previews like any PDF.

Nothing is cut: every sheet gets pages wide enough to hold all of its columns
(the page grows instead of columns spilling onto other pages), long text wraps
inside its cell, and the column-letter header repeats on every page.
"""
from __future__ import annotations

import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

from apps.documents.preview import load_sheets

FONT = "Helvetica"
FONT_BOLD = "Helvetica-Bold"
FONT_SIZE = 8.0
MIN_FONT_SIZE = 5.0
MARGIN = 24
PAD = 3
MAX_COL_WIDTH = 260          # wider text wraps instead of stretching the column
MAX_PAGE_WIDTH = 14_400      # PDF readers' limit (200 in)
ROWS_PER_TABLE = 250         # large sheets are laid out in blocks for speed

HEADER_BG = colors.HexColor("#F3F4F6")
GRID = colors.HexColor("#CBD5E1")
MUTED = colors.HexColor("#64748B")


def spreadsheet_to_pdf(file_field, file_name: str = "", title: str = "") -> bytes:
    """Render every sheet of a spreadsheet to one PDF.  Raises on an unreadable file."""
    sheets = load_sheets(file_field, file_name)
    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, title=title or file_name, author="SmartFlow",
                          leftMargin=MARGIN, rightMargin=MARGIN,
                          topMargin=MARGIN, bottomMargin=MARGIN + 10)

    templates, story = [], []
    for index, sheet in enumerate(sheets):
        layout = _layout(sheet)
        page_w, page_h = layout["page"]
        frame = Frame(MARGIN, MARGIN + 10, page_w - 2 * MARGIN, page_h - 2 * MARGIN - 10,
                      leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        templates.append(PageTemplate(
            id=f"sheet{index}", frames=[frame], pagesize=(page_w, page_h),
            onPage=_footer(title or file_name, sheet["name"]),
        ))
        if index:
            story += [NextPageTemplate(f"sheet{index}"), PageBreak()]
        story += _sheet_story(sheet, layout)

    if not templates:  # a workbook with no sheets at all
        page_w, page_h = landscape(A4)
        templates.append(PageTemplate(id="empty", pagesize=(page_w, page_h), frames=[
            Frame(MARGIN, MARGIN, page_w - 2 * MARGIN, page_h - 2 * MARGIN)]))
        story.append(Paragraph("This workbook has no sheets.", ParagraphStyle("e")))

    doc.addPageTemplates(templates)
    doc.build(story)
    return buf.getvalue()


# --------------------------------------------------------------------------
def _layout(sheet: dict) -> dict:
    """Column widths, font size and page size that fit every column on the page."""
    rows, ncols = sheet["rows"], len(sheet["columns"])
    natural = [stringWidth(letter, FONT_BOLD, FONT_SIZE) for letter in sheet["columns"]]
    for row in rows:
        for c, value in enumerate(row):
            if value:
                longest = max(value.split("\n"), key=len)
                w = stringWidth(longest, FONT, FONT_SIZE)
                if w > natural[c]:
                    natural[c] = w
    widths = [min(max(w + 2 * PAD + 2, 22), MAX_COL_WIDTH) for w in natural]
    rownum_w = stringWidth(str(max(len(rows), 1)), FONT_BOLD, FONT_SIZE) + 2 * PAD + 4
    content_w = rownum_w + sum(widths)

    # Keep all columns on one page: grow the page, and past the PDF size limit
    # shrink the type instead.
    font = FONT_SIZE
    usable = MAX_PAGE_WIDTH - 2 * MARGIN
    if content_w > usable:
        scale = usable / content_w
        font = max(FONT_SIZE * scale, MIN_FONT_SIZE)
        scale = font / FONT_SIZE
        widths = [w * scale for w in widths]
        rownum_w *= scale
        content_w = rownum_w + sum(widths)

    base_w, base_h = landscape(A4)
    page_w = max(base_w, content_w + 2 * MARGIN)
    page_h = max(base_h, page_w * base_h / base_w)
    return {"widths": [rownum_w] + widths, "font": font, "page": (page_w, page_h),
            "ncols": ncols}


def _sheet_story(sheet: dict, layout: dict) -> list:
    font = layout["font"]
    heading = ParagraphStyle("sheet", fontName=FONT_BOLD, fontSize=font + 4, leading=font + 7,
                             spaceAfter=6)
    cell_style = ParagraphStyle("cell", fontName=FONT, fontSize=font, leading=font * 1.2,
                                wordWrap="CJK")
    story = [Paragraph(escape(sheet["name"]), heading)]

    if not sheet["rows"]:
        story.append(Paragraph("This sheet is empty.", cell_style))
        return story

    widths = layout["widths"]
    header = [""] + sheet["columns"]
    style = TableStyle([
        ("FONT", (0, 0), (-1, -1), FONT, font),
        ("FONT", (0, 0), (-1, 0), FONT_BOLD, font),
        ("FONT", (0, 0), (0, -1), FONT_BOLD, font),
        ("TEXTCOLOR", (0, 0), (-1, 0), MUTED),
        ("TEXTCOLOR", (0, 0), (0, -1), MUTED),
        ("BACKGROUND", (0, 0), (-1, 0), HEADER_BG),
        ("BACKGROUND", (0, 0), (0, -1), HEADER_BG),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.25, GRID),
        ("LEFTPADDING", (0, 0), (-1, -1), PAD),
        ("RIGHTPADDING", (0, 0), (-1, -1), PAD),
        ("TOPPADDING", (0, 0), (-1, -1), 1.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
    ])

    for start in range(0, len(sheet["rows"]), ROWS_PER_TABLE):
        block = [header]
        for offset, row in enumerate(sheet["rows"][start:start + ROWS_PER_TABLE]):
            line = [str(start + offset + 1)]
            for c, value in enumerate(row):
                line.append(_cell(value, widths[c + 1], font, cell_style))
            block.append(line)
        table = Table(block, colWidths=widths, repeatRows=1, hAlign="LEFT")
        table.setStyle(style)
        story.append(table)
    story.append(Spacer(1, 4))
    return story


def _cell(value: str, width: float, font: float, style: ParagraphStyle):
    """Plain text when it fits; a wrapping paragraph when it would be cut."""
    if not value:
        return ""
    if "\n" not in value and stringWidth(value, FONT, font) <= width - 2 * PAD:
        return value
    return Paragraph(escape(value).replace("\n", "<br/>"), style)


def _footer(title: str, sheet_name: str):
    def draw(canvas, doc):
        canvas.saveState()
        canvas.setFont(FONT, 7)
        canvas.setFillColor(MUTED)
        w, _h = canvas._pagesize
        canvas.drawString(MARGIN, MARGIN - 6, f"{title}  ·  {sheet_name}")
        canvas.drawRightString(w - MARGIN, MARGIN - 6, f"Page {doc.page}")
        canvas.restoreState()
    return draw
