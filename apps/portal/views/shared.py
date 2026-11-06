"""Helpers shared by every portal view: pagination, filters, exports."""
from __future__ import annotations

import csv
from io import BytesIO
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.http import HttpResponse
from django.urls import reverse


def paginate(request, queryset, per_page: int = 25):
    """
    Server-side pagination.

    Large tables are never shipped whole to the browser - the page size is
    capped and the query is sliced in the database.
    """
    try:
        per_page = min(int(request.GET.get("page_size", per_page)), 200)
    except (TypeError, ValueError):
        per_page = 25
    paginator = Paginator(queryset, per_page)
    page = paginator.get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    querystring = urlencode(params, doseq=True)
    if querystring:
        querystring += "&"
    return page, querystring


def crumbs(*parts):
    """``crumbs(("Master Data", url), ("Products", None))``"""
    out = []
    for part in parts:
        if isinstance(part, (tuple, list)):
            label, url = (part + (None,))[:2] if len(part) == 1 else part
        else:
            label, url = part, None
        out.append({"label": label, "url": url})
    return out


def url(name, *args, **kwargs):
    return reverse(f"portal:{name}", args=args, kwargs=kwargs)


def search_filter(queryset, request, fields: list[str]):
    """Apply a simple ``icontains`` OR-search across ``fields``."""
    from django.db.models import Q

    term = (request.GET.get("q") or "").strip()
    if not term:
        return queryset
    clause = Q()
    for field in fields:
        clause |= Q(**{f"{field}__icontains": term})
    return queryset.filter(clause)


def apply_choice_filters(queryset, request, mapping: dict[str, str]):
    """``{"status": "status", "process": "process__code"}`` -> filtered qs."""
    for param, field in mapping.items():
        value = request.GET.get(param)
        if value:
            queryset = queryset.filter(**{field: value})
    return queryset


# ==========================================================================
# Exports
# ==========================================================================
def csv_response(filename: str, headers: list[str], rows) -> HttpResponse:
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'
    writer = csv.writer(response)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(row)
    return response


def xlsx_response(filename: str, headers: list[str], rows, *, title: str = "Report") -> HttpResponse:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]

    header_fill = PatternFill("solid", fgColor="0B2239")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    ws.append(headers)
    for idx, _ in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center")
    ws.freeze_panes = "A2"

    for row in rows:
        ws.append(list(row))

    for idx, header in enumerate(headers, start=1):
        width = max(len(str(header)) + 4, 12)
        for row in ws.iter_rows(min_col=idx, max_col=idx, min_row=2):
            for cell in row:
                width = max(width, min(len(str(cell.value or "")) + 3, 48))
        ws.column_dimensions[get_column_letter(idx)].width = width

    buffer = BytesIO()
    wb.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    return response


def pdf_response(filename: str, title: str, headers: list[str], rows,
                 *, subtitle: str = "") -> HttpResponse:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4),
        leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
        title=title, author="EnterpriseOne",
    )
    styles = getSampleStyleSheet()
    story = [
        Paragraph("<b>EnterpriseOne</b> &nbsp;|&nbsp; Enterprise Resource Planning + QMS + PMS", styles["Normal"]),
        Spacer(1, 4 * mm),
        Paragraph(f"<b>{title}</b>", styles["Heading2"]),
    ]
    if subtitle:
        story.append(Paragraph(subtitle, styles["Normal"]))
    story.append(Spacer(1, 4 * mm))

    data = [headers] + [[str(c) if c is not None else "" for c in row] for row in rows]
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B2239")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E2E8F0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(table)
    doc.build(story)

    response = HttpResponse(buffer.getvalue(), content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}.pdf"'
    return response


def export_dispatch(request, *, filename: str, title: str, headers: list[str], rows):
    """Route ``?export=csv|xlsx|pdf`` to the right writer, with an audit event."""
    from apps.audit.services import record_audit
    from apps.core.constants import AuditAction

    fmt = (request.GET.get("export") or "").lower()
    if fmt not in {"csv", "xlsx", "pdf"}:
        return None
    record_audit(
        action=AuditAction.EXPORT, module="Reports & Analytics", obj=None,
        object_label=title, new_value={"format": fmt}, user=request.user, request=request,
    )
    if fmt == "csv":
        return csv_response(filename, headers, rows)
    if fmt == "xlsx":
        return xlsx_response(filename, headers, rows, title=title)
    return pdf_response(filename, title, headers, rows)
