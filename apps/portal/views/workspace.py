"""
Process Sub Admin workspaces: Bending, Pressing, Welding, Painting.

One code path, five process identities.  Every label, machine list, operation
catalogue, defect catalogue, tolerance set and tagline is read from the
``Process`` master record, so the Bending workspace never says "Fabrication"
and the Welding workspace keeps its weld-specific screens.
"""
from __future__ import annotations

import json

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.core.constants import (
    DocumentType,
    InspectionStatus,
    MachineStatus,
    MaterialType,
    NCRStatus,
    ProcessCode,
    ProcessStatus,
    RejectionStatus,
    ReworkStatus,
    Severity,
)
from apps.core.permissions import process_required
from apps.documents.models import Document
from apps.maintenance.models import MaintenanceRequest
from apps.master_data.models import (
    DefectType,
    Machine,
    Operation,
    Process,
    Product,
    RawMaterial,
)
from apps.organizations.models import Shift
from apps.production.models import ProductionCount, ProductionOrder, ProductionProcess
from apps.quality.models import NCR, Defect, Inspection, Rejection, Rework
from apps.reporting import selectors

from .shared import apply_choice_filters, crumbs, export_dispatch, paginate, search_filter

# --------------------------------------------------------------------------


def _process(slug: str) -> Process:
    return get_object_or_404(Process, code=slug.upper())


def _base(process: Process, title: str, *trail) -> dict:
    """Common template context with process-specific breadcrumbs."""
    return {
        "process": process,
        "page_title": title,
        "crumbs": crumbs(*trail) if trail else crumbs((title, None)),
    }


def _ws_url(name, process, **kwargs):
    from django.urls import reverse

    return reverse(f"portal:{name}", kwargs={"process": process.slug, **kwargs})


# ==========================================================================
# Dashboard
# ==========================================================================
@process_required
def dashboard(request, process):
    proc = _process(process)
    data = selectors.process_dashboard(proc)
    quality = data["quality"]
    trend = data["trend"]

    kpis = [
        {"label": "Active Orders" if proc.code != ProcessCode.PRESSING else "Active Production",
         "value": data["active_orders"], "icon_name": "clipboard-list", "tone": "green"},
        {"label": "Today's Production" if proc.code == ProcessCode.BENDING else "Today's Output",
         "value": f"{data['todays_output']:,}", "icon_name": "trending-up", "tone": "blue"},
        {"label": "Quality Pass Rate", "value": f"{data['quality_pass_rate']}%",
         "icon_name": "shield-check", "tone": "green"},
        {"label": f"WIP in {proc.name}", "value": data["wip"],
         "icon_name": "boxes", "tone": "amber"},
    ]

    context = _base(proc, f"{proc.name} Dashboard")
    context.update({
        "kpis": kpis,
        "quality": quality,
        "trend_json": json.dumps({
            "labels": trend["labels"], "target": trend["target"], "actual": trend["actual"],
        }),
        "quality_json": json.dumps({
            "labels": ["Pass", "Rework", "Reject", "Under Inspection"],
            "values": [quality["accepted"], quality["rework"], quality["rejected"],
                       quality["under_inspection"]],
            "colors": ["#16A34A", "#F59E0B", "#EF4444", "#2563EB"],
        }),
        "machine_utilisation": data["machine_utilisation"][:5],
        "machine_status": data["machine_status"],
        "recent_activities": data["recent_activities"],
        "queue_counts": data["queue_counts"],
        "today": timezone.localdate(),
        "paint": selectors.paint_consumption() if proc.tracks_consumables else None,
        "quick_actions": [
            {"label": "Enter Production ID", "url": _ws_url("ws_enter_id", proc),
             "icon": "scan-line", "tone": "green"},
            {"label": f"{proc.name} Queue", "url": _ws_url("ws_queue", proc),
             "icon": "list-ordered", "tone": "blue"},
            {"label": "Add Production Count", "url": _ws_url("ws_count", proc),
             "icon": "calculator", "tone": "amber"},
            {"label": "View Reports", "url": _ws_url("ws_reports", proc),
             "icon": "bar-chart-3", "tone": "teal"},
        ],
    })
    return render(request, "workspace/dashboard.html", context)


# ==========================================================================
# Master data (read-only views scoped to this process)
# ==========================================================================
def _master_tabs(proc: Process, active: str):
    tabs = [
        ("Products", "ws_products"), ("Raw Materials", "ws_materials"),
    ]
    if proc.tracks_consumables:
        tabs.append(("Paint / Chemicals", "ws_chemicals"))
    tabs += [
        ("Machines", "ws_machines"), ("Processes", "ws_processes"),
        ("Operations", "ws_operations"), ("BOM", "ws_bom"), ("Routing", "ws_routing"),
    ]
    return [
        {"label": label, "url": _ws_url(name, proc), "active": name == active}
        for label, name in tabs
    ]


@process_required
def products(request, process):
    proc = _process(process)
    qs = Product.objects.select_related("customer").order_by("product_code")
    qs = search_filter(qs, request, ["product_code", "name", "category"])
    page, querystring = paginate(request, qs)
    ctx = _base(proc, "Products", ("Master Data", None), ("Products", None))
    ctx.update({"page_obj": page, "querystring": querystring,
                "master_tabs": _master_tabs(proc, "ws_products")})
    return render(request, "workspace/products.html", ctx)


@process_required
def materials(request, process):
    proc = _process(process)
    qs = RawMaterial.objects.raw().select_related("supplier").order_by("material_code")
    qs = search_filter(qs, request, ["material_code", "name"])
    page, querystring = paginate(request, qs)
    ctx = _base(proc, "Raw Materials", ("Master Data", None), ("Raw Materials", None))
    ctx.update({"page_obj": page, "querystring": querystring,
                "master_tabs": _master_tabs(proc, "ws_materials")})
    return render(request, "workspace/materials.html", ctx)


@process_required
def chemicals(request, process):
    """Painting's Paint / Chemicals master."""
    proc = _process(process)
    qs = RawMaterial.objects.chemicals().select_related("supplier").order_by("material_code")
    qs = search_filter(qs, request, ["material_code", "name"])
    qs = apply_choice_filters(qs, request, {"type": "material_type"})
    page, querystring = paginate(request, qs)
    ctx = _base(proc, "Paint / Chemicals", ("Master Data", None), ("Paint / Chemicals", None))
    ctx.update({
        "page_obj": page, "querystring": querystring,
        "master_tabs": _master_tabs(proc, "ws_chemicals"),
        "material_types": [
            (value, label) for value, label in MaterialType.choices
            if value not in {MaterialType.RAW, MaterialType.CONSUMABLE}
        ],
        "consumption": selectors.paint_consumption(),
    })
    return render(request, "workspace/chemicals.html", ctx)


@process_required
def machines(request, process):
    proc = _process(process)
    qs = Machine.objects.filter(process=proc).order_by("machine_id")
    qs = search_filter(qs, request, ["machine_id", "name", "machine_type", "location"])
    qs = apply_choice_filters(qs, request, {"status": "status"})
    page, querystring = paginate(request, qs)
    ctx = _base(proc, f"{proc.name} Machines", ("Master Data", None),
                ("Machines", None), (f"{proc.name} Machines", None))
    ctx.update({
        "page_obj": page, "querystring": querystring,
        "master_tabs": _master_tabs(proc, "ws_machines"),
        "statuses": MachineStatus.choices,
    })
    return render(request, "workspace/machines.html", ctx)


@process_required
def processes(request, process):
    proc = _process(process)
    ctx = _base(proc, "Processes", ("Master Data", None), ("Processes", None))
    ctx.update({
        "master_tabs": _master_tabs(proc, "ws_processes"),
        "processes": Process.objects.annotate(
            machine_count=Count("machines", distinct=True),
            operation_count=Count("operations", distinct=True),
        ).order_by("sequence"),
    })
    return render(request, "workspace/processes.html", ctx)


@process_required
def operations(request, process):
    proc = _process(process)
    qs = Operation.objects.filter(process=proc).order_by("code")
    qs = search_filter(qs, request, ["code", "name"])
    page, querystring = paginate(request, qs)
    ctx = _base(proc, "Operations", ("Master Data", None), ("Operations", None))
    ctx.update({"page_obj": page, "querystring": querystring,
                "master_tabs": _master_tabs(proc, "ws_operations")})
    return render(request, "workspace/operations.html", ctx)


def _selected_product(request):
    code = request.GET.get("product")
    if code:
        return Product.objects.filter(product_code=code).first()
    return Product.objects.active().order_by("product_code").first()


@process_required
def bom(request, process):
    proc = _process(process)
    product = _selected_product(request)
    active_bom = product.active_bom if product else None
    ctx = _base(proc, "BOM", ("Master Data", None), ("BOM", None))
    ctx.update({
        "master_tabs": _master_tabs(proc, "ws_bom"),
        "products": Product.objects.active().order_by("product_code"),
        "product": product, "bom": active_bom,
        "items": active_bom.items.select_related("material") if active_bom else [],
    })
    return render(request, "workspace/bom.html", ctx)


@process_required
def routing(request, process):
    proc = _process(process)
    product = _selected_product(request)
    active_routing = product.active_routing if product else None
    ctx = _base(proc, "Routing", ("Master Data", None), ("Routing", None))
    ctx.update({
        "master_tabs": _master_tabs(proc, "ws_routing"),
        "products": Product.objects.active().order_by("product_code"),
        "product": product, "routing": active_routing,
        "steps": active_routing.steps.select_related("process", "operation", "machine")
        if active_routing else [],
    })
    return render(request, "workspace/routing.html", ctx)


# ==========================================================================
# Production
# ==========================================================================
@process_required
def enter_id(request, process):
    proc = _process(process)
    error = ""
    if request.method == "POST":
        from apps.core.barcode import parse_payload

        raw = (request.POST.get("production_id") or "").strip()
        parsed = parse_payload(raw)
        pid = parsed.get("production_id") or raw.upper()
        order = ProductionOrder.objects.filter(production_id=pid).first()
        if order is None:
            error = f"Production ID '{raw}' was not found."
        elif not order.processes.filter(process=proc).exists():
            error = f"{pid} is not routed through {proc.name}."
        else:
            return redirect(f"{_ws_url('ws_count', proc)}?pid={order.production_id}")
    ctx = _base(proc, "Enter / Scan Production ID",
                (f"{proc.name} Production", None), ("Enter Production ID", None))
    ctx.update({
        "error": error,
        "active_orders": ProductionOrder.objects.active()
        .filter(processes__process=proc).select_related("product").distinct()[:8],
    })
    return render(request, "workspace/enter_id.html", ctx)


@process_required
def active(request, process):
    proc = _process(process)
    qs = ProductionProcess.objects.filter(process=proc).select_related(
        "production_order__product", "machine", "operator"
    ).exclude(status=ProcessStatus.COMPLETED).order_by("queue_sequence")
    qs = search_filter(qs, request, [
        "production_order__production_id", "production_order__product__name",
    ])
    qs = apply_choice_filters(qs, request, {"status": "status"})
    page, querystring = paginate(request, qs)
    ctx = _base(proc, "Active Production",
                (f"{proc.name} Production", None), ("Active Production", None))
    ctx.update({"page_obj": page, "querystring": querystring,
                "statuses": ProcessStatus.choices})
    return render(request, "workspace/active.html", ctx)


@process_required
def queue(request, process):
    proc = _process(process)
    status_map = {
        "waiting": [ProcessStatus.WAITING, ProcessStatus.NOT_STARTED],
        "in_progress": [ProcessStatus.IN_PROGRESS, ProcessStatus.PAUSED],
        "completed": [ProcessStatus.COMPLETED],
    }
    tab = request.GET.get("tab", "waiting")

    if request.method == "POST":
        from apps.production.services import start_process

        pp = get_object_or_404(ProductionProcess, pk=request.POST.get("pp"), process=proc)
        try:
            start_process(pp, actor=request.user, request=request)
            messages.success(request, f"{pp.production_id} started on {proc.name}.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect(f"{_ws_url('ws_queue', proc)}?tab=in_progress")

    qs = ProductionProcess.objects.filter(
        process=proc, status__in=status_map.get(tab, status_map["waiting"])
    ).select_related("production_order__product", "machine").order_by("queue_sequence")
    page, querystring = paginate(request, qs)
    counts = {
        key: ProductionProcess.objects.filter(process=proc, status__in=val).count()
        for key, val in status_map.items()
    }
    ctx = _base(proc, f"{proc.name} Queue",
                (f"{proc.name} Production", None), (f"{proc.name} Queue", None))
    ctx.update({"page_obj": page, "querystring": querystring, "tab": tab, "counts": counts})
    return render(request, "workspace/queue.html", ctx)


@process_required
def count(request, process):
    """Production Count screen with server-side reconciliation."""
    proc = _process(process)
    pid = (request.GET.get("pid") or request.POST.get("production_id") or "").strip().upper()
    order = ProductionOrder.objects.filter(production_id=pid).first() if pid else None
    if order is None:
        order = (
            ProductionOrder.objects.active()
            .filter(processes__process=proc)
            .select_related("product").order_by("-created_at").first()
        )
    pp = order.processes.filter(process=proc).first() if order else None

    if request.method == "POST" and pp is not None:
        from apps.production.services import submit_production_count

        consumables = {}
        for key in ("Primer", "Top Coat", "Thinner", "Hardener"):
            raw = request.POST.get(f"consume_{key.replace(' ', '_').lower()}")
            if raw:
                try:
                    consumables[key] = float(raw)
                except ValueError:
                    pass
        try:
            submit_production_count(
                production_process=pp,
                input_quantity=int(request.POST.get("input_quantity") or 0),
                good_quantity=int(request.POST.get("good_quantity") or 0),
                rework_quantity=int(request.POST.get("rework_quantity") or 0),
                reject_quantity=int(request.POST.get("reject_quantity") or 0),
                pending_quantity=int(request.POST.get("pending_quantity") or 0),
                machine=Machine.objects.filter(pk=request.POST.get("machine")).first(),
                operator=_user_or_none(request.POST.get("operator")),
                shift=Shift.objects.filter(pk=request.POST.get("shift")).first(),
                count_date=request.POST.get("count_date") or None,
                start_time=request.POST.get("start_time") or None,
                end_time=request.POST.get("end_time") or None,
                paint_batch=request.POST.get("paint_batch", ""),
                consumables=consumables,
                remarks=request.POST.get("remarks", ""),
                actor=request.user, request=request,
            )
            messages.success(request, f"Production count submitted for {order.production_id}.")
            return redirect(f"{_ws_url('ws_history', proc)}")
        except ValidationError as exc:
            for msg in exc.messages:
                messages.error(request, msg)

    from django.contrib.auth import get_user_model

    User = get_user_model()
    ctx = _base(proc, "Production Count",
                (f"{proc.name} Production", None), ("Production Count", None))
    ctx.update({
        "order": order, "pp": pp,
        "machines": Machine.objects.filter(process=proc, is_active=True),
        "operators": User.objects.filter(
            is_active=True, role_assignments__role__code="MACHINE_USER"
        ).distinct(),
        "shifts": Shift.objects.active(),
        "today": timezone.localdate(),
        "orders": ProductionOrder.objects.active().filter(processes__process=proc)
        .select_related("product").distinct()[:50],
    })
    return render(request, "workspace/count.html", ctx)


def _user_or_none(pk):
    from django.contrib.auth import get_user_model

    return get_user_model().objects.filter(pk=pk).first() if pk else None


@process_required
def history(request, process):
    proc = _process(process)
    qs = ProductionCount.objects.filter(production_process__process=proc).select_related(
        "production_order__product", "operator", "machine", "shift"
    )
    qs = search_filter(qs, request, ["production_order__production_id"])
    date_from, date_to = request.GET.get("from"), request.GET.get("to")
    if date_from:
        qs = qs.filter(count_date__gte=date_from)
    if date_to:
        qs = qs.filter(count_date__lte=date_to)

    export = export_dispatch(
        request, filename=f"{proc.slug}-production-history",
        title=f"{proc.name} Production History",
        headers=["Date", "Production ID", "Process", "Input", "Good", "Rejected",
                 "Rework", "Pending", "Operator", "Shift"],
        rows=[(c.count_date, c.production_id, proc.name, c.input_quantity, c.good_quantity,
               c.reject_quantity, c.rework_quantity, c.pending_quantity,
               c.operator.full_name if c.operator else "",
               c.shift.name if c.shift else "") for c in qs],
    )
    if export:
        return export

    page, querystring = paginate(request, qs)
    ctx = _base(proc, "Production History",
                (f"{proc.name} Production", None), ("Production History", None))
    ctx.update({"page_obj": page, "querystring": querystring})
    return render(request, "workspace/history.html", ctx)


# ==========================================================================
# Quality
# ==========================================================================
@process_required
def quality(request, process):
    """In-process inspection entry + history for this process."""
    proc = _process(process)
    pid = (request.GET.get("pid") or request.POST.get("production_id") or "").strip().upper()
    order = ProductionOrder.objects.filter(production_id=pid).first() if pid else None
    if order is None:
        order = (
            ProductionOrder.objects.active().filter(processes__process=proc)
            .select_related("product").order_by("-created_at").first()
        )
    pp = order.processes.filter(process=proc).first() if order else None

    from apps.quality.services import checksheet_parameters

    parameters = list(checksheet_parameters(
        product=order.product if order else None, process=proc,
    ))

    if request.method == "POST" and order is not None:
        from apps.quality.services import submit_inspection

        rows = []
        for param in parameters:
            actual = request.POST.get(f"actual_{param.pk}")
            if actual in (None, ""):
                continue
            rows.append({
                "parameter_id": param.pk, "parameter_name": param.name,
                "specification": param.specification,
                "lower_limit": param.lower_limit, "upper_limit": param.upper_limit,
                "actual_value": actual, "sequence": param.sequence,
            })
        if not rows:
            messages.error(request, "Record at least one measured parameter.")
        else:
            inspection = submit_inspection(
                production_order=order, production_process=pp, process=proc,
                rows=rows, inspector=request.user,
                sample_size=int(request.POST.get("sample_size") or 0),
                accepted_quantity=int(request.POST.get("accepted_quantity") or 0),
                rejected_quantity=int(request.POST.get("rejected_quantity") or 0),
                remarks=request.POST.get("remarks", ""), request=request,
            )
            if inspection.status == InspectionStatus.FAIL:
                messages.warning(
                    request,
                    f"{inspection.inspection_no} recorded as FAIL - the process is on QC hold.",
                )
            else:
                messages.success(request, f"{inspection.inspection_no} submitted - PASS.")
            return redirect(f"{_ws_url('ws_quality', proc)}?pid={order.production_id}")

    ctx = _base(proc, f"{proc.name} Quality",
                (f"{proc.name} Quality", None), ("In-Process Inspection", None))
    ctx.update({
        "order": order, "pp": pp, "parameters": parameters,
        "recent": Inspection.objects.filter(process=proc).select_related(
            "production_order", "inspector"
        )[:10],
        "orders": ProductionOrder.objects.active().filter(processes__process=proc)
        .select_related("product").distinct()[:50],
        "today": timezone.localdate(),
    })
    return render(request, "workspace/quality.html", ctx)


@process_required
def defects(request, process):
    proc = _process(process)
    label = {
        ProcessCode.WELDING: "Weld Defects",
        ProcessCode.PAINTING: "Paint Defects",
    }.get(proc.code, "Defects")

    catalogue = DefectType.objects.filter(process=proc).order_by("code")
    occurrences = Defect.objects.filter(defect_type__process=proc).select_related(
        "defect_type", "production_order"
    )
    occurrences = search_filter(occurrences, request, [
        "production_order__production_id", "defect_type__name",
    ])
    page, querystring = paginate(request, occurrences)

    ctx = _base(proc, label, (f"{proc.name} Quality", None), (label, None))
    ctx.update({
        "catalogue": catalogue, "page_obj": page, "querystring": querystring,
        "defect_label": label,
    })
    return render(request, "workspace/defects.html", ctx)


@process_required
def ncr(request, process):
    proc = _process(process)

    if request.method == "POST":
        from apps.quality.services import create_ncr

        order = ProductionOrder.objects.filter(
            production_id=(request.POST.get("production_id") or "").strip().upper()
        ).first()
        issue = (request.POST.get("issue") or "").strip()
        if not issue:
            messages.error(request, "Describe the issue before raising an NCR.")
        else:
            created = create_ncr(
                issue=issue, quantity=int(request.POST.get("quantity") or 0),
                production_order=order, process=proc,
                defect_type=DefectType.objects.filter(pk=request.POST.get("defect_type")).first(),
                severity=request.POST.get("severity") or Severity.MAJOR,
                actor=request.user, request=request,
            )
            messages.success(request, f"{created.ncr_number} raised.")
        return redirect(_ws_url("ws_ncr", proc))

    qs = NCR.objects.filter(process=proc).select_related("production_order", "owner")
    qs = search_filter(qs, request, ["ncr_number", "issue", "production_order__production_id"])
    qs = apply_choice_filters(qs, request, {"status": "status"})
    page, querystring = paginate(request, qs)

    ctx = _base(proc, "NCR", (f"{proc.name} Quality", None), ("NCR", None))
    ctx.update({
        "page_obj": page, "querystring": querystring, "statuses": NCRStatus.choices,
        "defect_types": DefectType.objects.filter(process=proc, is_active=True),
        "severities": Severity.choices,
    })
    return render(request, "workspace/ncr.html", ctx)


@process_required
def rework(request, process):
    proc = _process(process)
    tab = request.GET.get("tab", "rework")

    if tab == "rejection":
        qs = Rejection.objects.filter(process=proc).select_related("production_order", "reason")
    else:
        qs = Rework.objects.filter(process=proc).select_related("production_order", "operator")
    qs = search_filter(qs, request, ["reference_no", "production_order__production_id"])
    page, querystring = paginate(request, qs)

    ctx = _base(proc, "Rework / Rejection", (f"{proc.name} Quality", None),
                ("Rework / Rejection", None))
    ctx.update({
        "tab": tab, "page_obj": page, "querystring": querystring,
        "rework_count": Rework.objects.filter(process=proc).exclude(
            status__in=[ReworkStatus.VERIFIED, ReworkStatus.REJECTED]
        ).count(),
        "rejection_count": Rejection.objects.filter(process=proc).exclude(
            status=RejectionStatus.CLOSED
        ).count(),
    })
    return render(request, "workspace/rework.html", ctx)


# ==========================================================================
# Documents / maintenance / reports / profile
# ==========================================================================
DOC_TABS = [
    ("SOPs", [DocumentType.SOP]),
    ("Work Instructions", [DocumentType.WORK_INSTRUCTION]),
    ("Drawings", [DocumentType.DRAWING]),
    ("Quality Standards", [DocumentType.QUALITY_STANDARD, DocumentType.CONTROL_PLAN]),
    ("Production Docs", [DocumentType.PRODUCTION_DOC, DocumentType.PFD, DocumentType.PFMEA]),
]


@process_required
def documents(request, process):
    proc = _process(process)
    tab = request.GET.get("tab", "SOPs")
    types = dict(DOC_TABS).get(tab, [DocumentType.SOP])

    qs = Document.objects.filter(
        Q(process=proc) | Q(process__isnull=True), document_type__in=types
    ).select_related("approved_by", "product")
    qs = search_filter(qs, request, ["document_id", "title"])
    page, querystring = paginate(request, qs)

    ctx = _base(proc, f"{proc.name} Documents", ("Documents", None),
                (f"{proc.name} Documents", None))
    ctx.update({
        "page_obj": page, "querystring": querystring, "tab": tab,
        "doc_tabs": [label for label, _ in DOC_TABS],
    })
    return render(request, "workspace/documents.html", ctx)


@process_required
def maintenance(request, process):
    proc = _process(process)

    if request.method == "POST":
        from apps.maintenance.services import raise_request

        machine = Machine.objects.filter(pk=request.POST.get("machine"), process=proc).first()
        if machine is None:
            messages.error(request, "Select a machine from this process.")
        else:
            mr = raise_request(
                machine=machine, issue=request.POST.get("issue", "Maintenance required"),
                request_type=request.POST.get("request_type") or "PREVENTIVE",
                priority=request.POST.get("priority") or "MEDIUM",
                description=request.POST.get("description", ""),
                actor=request.user, request=request,
            )
            messages.success(request, f"Maintenance request {mr.request_no} raised.")
        return redirect(_ws_url("ws_maintenance", proc))

    qs = Machine.objects.filter(process=proc).order_by("machine_id")
    qs = search_filter(qs, request, ["machine_id", "name"])
    page, querystring = paginate(request, qs)

    ctx = _base(proc, f"{proc.name} Machines", ("Maintenance", None),
                (f"{proc.name} Machines", None))
    ctx.update({
        "page_obj": page, "querystring": querystring,
        "requests": MaintenanceRequest.objects.filter(machine__process=proc)
        .select_related("machine")[:10],
        "machines": Machine.objects.filter(process=proc, is_active=True),
    })
    return render(request, "workspace/maintenance.html", ctx)


@process_required
def machine_status(request, process):
    proc = _process(process)
    ctx = _base(proc, "Machine Status", ("Maintenance", None), ("Machine Status", None))
    ctx.update({
        "summary": selectors.machine_status_summary(proc),
        "utilisation": selectors.machine_utilisation(proc, days=1),
    })
    return render(request, "workspace/machine_status.html", ctx)


@process_required
def reports(request, process):
    proc = _process(process)
    days = int(request.GET.get("days") or 7)
    trend = selectors.daily_trend(proc, days=days)
    machine_id = request.GET.get("machine")

    rows = ProductionCount.objects.filter(production_process__process=proc).select_related(
        "production_order__product", "machine", "operator"
    )
    if machine_id:
        rows = rows.filter(machine__machine_id=machine_id)
    date_from, date_to = request.GET.get("from"), request.GET.get("to")
    if date_from:
        rows = rows.filter(count_date__gte=date_from)
    if date_to:
        rows = rows.filter(count_date__lte=date_to)

    export = export_dispatch(
        request, filename=f"{proc.slug}-report", title=f"{proc.name} Production Report",
        headers=["Date", "Production ID", "Product", "Input", "Good", "Rejected",
                 "Rework", "Machine", "Operator"],
        rows=[(c.count_date, c.production_id, c.production_order.product.name,
               c.input_quantity, c.good_quantity, c.reject_quantity, c.rework_quantity,
               c.machine.machine_id if c.machine else "",
               c.operator.full_name if c.operator else "") for c in rows[:5000]],
    )
    if export:
        return export

    ctx = _base(proc, f"{proc.name} Reports", (f"{proc.name} Reports", None),
                ("Production Report", None))
    ctx.update({
        "trend_json": json.dumps({
            "labels": trend["labels"], "target": trend["target"], "actual": trend["actual"],
        }),
        "rows": rows[:100],
        "machines": Machine.objects.filter(process=proc, is_active=True),
        "days": days,
        "oee": selectors.oee(proc),
        "paint": selectors.paint_consumption(days=days) if proc.tracks_consumables else None,
        "quality": selectors.quality_analysis(proc),
    })
    return render(request, "workspace/reports.html", ctx)


@process_required
def profile(request, process):
    proc = _process(process)
    user = request.user
    if request.method == "POST":
        user.first_name = request.POST.get("first_name", user.first_name)
        user.last_name = request.POST.get("last_name", user.last_name)
        user.email = request.POST.get("email", user.email)
        user.phone = request.POST.get("phone", user.phone)
        user.save()
        messages.success(request, "Profile updated.")
        return redirect(_ws_url("ws_profile", proc))

    ctx = _base(proc, "My Profile", ("My Profile", None))
    ctx.update({"profile": getattr(user, "profile", None)})
    return render(request, "workspace/profile.html", ctx)
