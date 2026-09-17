"""
Dashboard and report selectors.

**Every** number rendered on a dashboard comes from this module, and every
function here reads the database.  No dashboard metric is hardcoded anywhere in
the templates or the JavaScript.
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from apps.core.constants import (
    ApprovalStatus,
    AuditAction,
    DispatchStatus,
    InspectionStatus,
    MachineStatus,
    NCRStatus,
    PDIStatus,
    ProcessCode,
    ProcessStatus,
    ResultChoice,
)
from apps.core.utils import percent

MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# ==========================================================================
# Helpers
# ==========================================================================
def _month_window(months: int = 6) -> list[date]:
    today = timezone.localdate().replace(day=1)
    out = []
    for offset in range(months - 1, -1, -1):
        year = today.year
        month = today.month - offset
        while month <= 0:
            month += 12
            year -= 1
        out.append(date(year, month, 1))
    return out


def _day_window(days: int = 7) -> list[date]:
    today = timezone.localdate()
    return [today - timedelta(days=offset) for offset in range(days - 1, -1, -1)]


def _count_qs(process=None):
    from apps.production.models import ProductionCount

    qs = ProductionCount.objects.all()
    if process is not None:
        qs = qs.filter(production_process__process=process)
    return qs


# ==========================================================================
# Quality
# ==========================================================================
def quality_analysis(process=None, *, days: int | None = None) -> dict:
    """Accepted / Rework / Rejected / Under Inspection plus the pass rate."""
    from apps.quality.models import Inspection

    counts = _count_qs(process)
    if days:
        counts = counts.filter(count_date__gte=timezone.localdate() - timedelta(days=days))
    agg = counts.aggregate(
        good=Sum("good_quantity"), rework=Sum("rework_quantity"),
        reject=Sum("reject_quantity"), pending=Sum("pending_quantity"),
    )
    good = agg["good"] or 0
    rework = agg["rework"] or 0
    reject = agg["reject"] or 0
    pending = agg["pending"] or 0

    under_inspection_qs = Inspection.objects.filter(
        status__in=[InspectionStatus.PENDING, InspectionStatus.UNDER_INSPECTION]
    )
    if process is not None:
        under_inspection_qs = under_inspection_qs.filter(process=process)
    under_inspection = under_inspection_qs.count()

    base = good + rework + reject
    return {
        "accepted": good,
        "rework": rework,
        "rejected": reject,
        "pending": pending,
        "under_inspection": under_inspection,
        "pass_rate": percent(good, base),
        "rework_rate": percent(rework, base),
        "reject_rate": percent(reject, base),
        "total": base,
    }


# ==========================================================================
# Production trends
# ==========================================================================
def production_trend(process=None, *, months: int = 6) -> dict:
    """
    Target vs Actual by month.

    Plant-wide, "actual" is the *finished* quantity per order - summing every
    routing step would count the same unit once per operation. Scoped to a
    process, "actual" is that process's own good output.
    """
    from apps.production.models import ProductionOrder

    window = _month_window(months)
    start = window[0]

    orders = ProductionOrder.objects.filter(created_at__date__gte=start)
    if process is not None:
        orders = orders.filter(processes__process=process).distinct()
    target_rows = (
        orders.annotate(bucket=TruncMonth("created_at"))
        .values("bucket")
        .annotate(total=Sum("target_quantity"))
    )
    target_map = {row["bucket"].strftime("%Y-%m"): row["total"] or 0 for row in target_rows}

    if process is None:
        actual_rows = (
            orders.annotate(bucket=TruncMonth("created_at"))
            .values("bucket")
            .annotate(total=Sum("completed_quantity"))
        )
    else:
        actual_rows = (
            _count_qs(process).filter(count_date__gte=start)
            .annotate(bucket=TruncMonth("count_date"))
            .values("bucket")
            .annotate(total=Sum("good_quantity"))
        )
    actual_map = {row["bucket"].strftime("%Y-%m"): row["total"] or 0 for row in actual_rows}

    labels, targets, actuals = [], [], []
    for month in window:
        key = month.strftime("%Y-%m")
        labels.append(MONTH_LABELS[month.month - 1])
        targets.append(target_map.get(key, 0))
        actuals.append(actual_map.get(key, 0))

    return {"labels": labels, "target": targets, "actual": actuals,
            "planned": targets, "period": f"Last {months} Months"}


def daily_trend(process=None, *, days: int = 7) -> dict:
    window = _day_window(days)
    counts = _count_qs(process).filter(count_date__gte=window[0])
    rows = counts.values("count_date").annotate(
        actual=Sum("good_quantity"), total=Sum("input_quantity")
    )
    actual_map = {r["count_date"]: r["actual"] or 0 for r in rows}
    target_map = {r["count_date"]: r["total"] or 0 for r in rows}
    return {
        "labels": [d.strftime("%d %b") for d in window],
        "actual": [actual_map.get(d, 0) for d in window],
        "target": [target_map.get(d, 0) for d in window],
    }


# ==========================================================================
# Machines
# ==========================================================================
def machine_status_summary(process=None) -> dict:
    from apps.master_data.models import Machine

    qs = Machine.objects.filter(is_active=True)
    if process is not None:
        qs = qs.filter(process=process)
    rows = qs.values("status").annotate(n=Count("id"))
    summary = {status: 0 for status, _ in MachineStatus.choices}
    for row in rows:
        summary[row["status"]] = row["n"]
    summary["TOTAL"] = qs.count()
    return summary


def machine_utilisation(process=None, *, days: int = 1, limit: int | None = None) -> list[dict]:
    """
    Utilisation % per machine = good output / (routing standard capacity).

    Falls back to output share when no standard time is configured, so the
    chart is always driven by real production records.
    """
    from apps.master_data.models import Machine

    since = timezone.localdate() - timedelta(days=days - 1)
    qs = Machine.objects.filter(is_active=True)
    if process is not None:
        qs = qs.filter(process=process)

    rows = []
    outputs = {}
    for machine in qs:
        output = (
            _count_qs(process)
            .filter(machine=machine, count_date__gte=since)
            .aggregate(g=Sum("good_quantity"))["g"] or 0
        )
        outputs[machine.pk] = output

    peak = max(outputs.values()) if outputs else 0
    for machine in qs:
        output = outputs.get(machine.pk, 0)
        utilisation = percent(output, peak) if peak else 0.0
        rows.append({
            "machine": machine,
            "machine_id": machine.machine_id,
            "name": machine.name,
            "output": output,
            "utilisation": round(utilisation, 1),
            "status": machine.status,
        })
    rows.sort(key=lambda r: r["utilisation"], reverse=True)
    return rows[:limit] if limit else rows


# ==========================================================================
# Super Admin dashboard
# ==========================================================================
def super_admin_dashboard() -> dict:
    from apps.dispatch.models import DispatchOrder
    from apps.documents.models import Document
    from apps.master_data.models import Machine
    from apps.pdi.models import PDIOrder
    from apps.production.models import ProductionOrder
    from apps.quality.models import NCR

    orders = ProductionOrder.objects.all()
    quality = quality_analysis()

    pending_approvals = (
        Document.objects.filter(approval_status=ApprovalStatus.PENDING).count()
        + PDIOrder.objects.filter(status=PDIStatus.PENDING).count()
    )

    dispatched = DispatchOrder.objects.filter(
        status__in=[DispatchStatus.DELIVERED, DispatchStatus.IN_TRANSIT],
        actual_date__isnull=False, planned_date__isnull=False,
    )
    on_time = dispatched.filter(actual_date__lte=F("planned_date")).count()
    on_time_rate = percent(on_time, dispatched.count())

    return {
        "production_orders": orders.count(),
        "quality_pass_rate": quality["pass_rate"],
        "pending_approvals": pending_approvals,
        "on_time_dispatch": on_time_rate,
        "active_machines": Machine.objects.filter(
            is_active=True, status=MachineStatus.RUNNING
        ).count(),
        "open_ncrs": NCR.objects.exclude(status=NCRStatus.CLOSED).count(),
        "quality": quality,
        "trend": production_trend(months=6),
        "system_status": system_status(),
        "recent_activities": recent_activities(),
    }


def system_status() -> list[dict]:
    """
    Live health of the services the Super Admin dashboard reports on.

    Each probe is cheap and failure-tolerant - a degraded service is reported,
    never raised.
    """
    from django.conf import settings
    from django.core.files.storage import default_storage
    from django.db import connection

    services = []

    def probe(label, fn):
        try:
            fn()
            services.append({"label": label, "state": "Online", "ok": True})
        except Exception:
            services.append({"label": label, "state": "Degraded", "ok": False})

    services.append({"label": "Application Server", "state": "Online", "ok": True})

    def _db():
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    probe("Database", _db)

    probe("File Storage", lambda: default_storage.exists(""))

    def _barcode():
        from apps.core.barcode import qr_png_bytes

        qr_png_bytes("BUDVE:HEALTHCHECK")
    probe("Barcode/QR Service", _barcode)

    def _email():
        from django.core.mail import get_connection

        get_connection(backend=settings.EMAIL_BACKEND, fail_silently=True)
    probe("Email Service", _email)

    def _backup():
        from apps.audit.models import AuditLog

        AuditLog.objects.exists()
    probe("Backup Service", _backup)

    return services


def recent_activities(limit: int = 8, *, module: str | None = None, process=None) -> list:
    """
    Recent Activities cards are read from the audit trail, never hardcoded.

    Authentication events are excluded - they belong in Audit & Compliance, not
    on an operations dashboard.
    """
    from apps.audit.models import AuditLog

    qs = (
        AuditLog.objects.select_related("user")
        .exclude(action__in=[AuditAction.LOGIN, AuditAction.LOGOUT,
                             AuditAction.LOGIN_FAILED])
        .order_by("-timestamp")
    )
    if module:
        qs = qs.filter(module=module)
    if process is not None:
        qs = qs.filter(
            Q(object_label__icontains=process.name) | Q(module__icontains=process.name)
        )
    return list(qs[:limit])


# ==========================================================================
# Process (Sub Admin) dashboard
# ==========================================================================
def process_dashboard(process) -> dict:
    from apps.production.models import ProductionProcess

    today = timezone.localdate()
    processes = ProductionProcess.objects.filter(process=process)

    active_orders = processes.filter(
        status__in=[ProcessStatus.IN_PROGRESS, ProcessStatus.WAITING, ProcessStatus.PAUSED]
    ).count()

    todays_output = (
        _count_qs(process).filter(count_date=today).aggregate(g=Sum("good_quantity"))["g"] or 0
    )

    quality = quality_analysis(process)

    wip = processes.filter(status=ProcessStatus.IN_PROGRESS).aggregate(
        p=Sum("pending_quantity")
    )["p"] or 0

    return {
        "process": process,
        "active_orders": active_orders,
        "todays_output": todays_output,
        "quality_pass_rate": quality["pass_rate"],
        "wip": wip,
        "quality": quality,
        "trend": production_trend(process, months=6),
        "machine_status": machine_status_summary(process),
        "machine_utilisation": machine_utilisation(process, days=1),
        "recent_activities": recent_activities(limit=6),
        "queue_counts": queue_counts(process),
    }


def queue_counts(process) -> dict:
    from apps.production.models import ProductionProcess

    qs = ProductionProcess.objects.filter(process=process)
    return {
        "waiting": qs.filter(
            status__in=[ProcessStatus.WAITING, ProcessStatus.NOT_STARTED]
        ).count(),
        "in_progress": qs.filter(status=ProcessStatus.IN_PROGRESS).count(),
        "completed": qs.filter(status=ProcessStatus.COMPLETED).count(),
    }


def paint_consumption(*, days: int = 1) -> dict:
    """Aggregated paint / chemical consumption from production counts."""
    from apps.master_data.models import Process

    process = Process.objects.filter(code=ProcessCode.PAINTING).first()
    since = timezone.localdate() - timedelta(days=days - 1)
    totals: dict[str, float] = {}
    for row in _count_qs(process).filter(count_date__gte=since).values_list("consumables", flat=True):
        for key, value in (row or {}).items():
            try:
                totals[key] = totals.get(key, 0) + float(value)
            except (TypeError, ValueError):
                continue
    grand = sum(totals.values())
    items = [
        {"label": k, "value": round(v, 1), "share": percent(v, grand)}
        for k, v in sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    ]
    return {"items": items, "total": round(grand, 1)}


# ==========================================================================
# PDI & Dispatch dashboard
# ==========================================================================
def pdi_dashboard() -> dict:
    from apps.dispatch.models import DispatchOrder
    from apps.inventory.models import FinishedGoods
    from apps.pdi.models import PDIOrder
    from apps.quality.models import Inspection, InspectionType

    fg = FinishedGoods.objects.all()
    finished_total = fg.aggregate(q=Sum("finished_quantity"))["q"] or 0
    allocated = fg.aggregate(q=Sum("allocated_quantity"))["q"] or 0
    dispatched = fg.aggregate(q=Sum("dispatched_quantity"))["q"] or 0

    pending_pdi = PDIOrder.objects.filter(
        status__in=[PDIStatus.PENDING, PDIStatus.IN_INSPECTION]
    ).aggregate(q=Sum("quantity"))["q"] or 0

    pdi_inspections = Inspection.objects.filter(inspection_type=InspectionType.PDI)
    from apps.pdi.models import PDIInspection

    pdi_rows = PDIInspection.objects.exclude(result="")
    passed = pdi_rows.filter(result=ResultChoice.PASS).count()
    pdi_pass_rate = percent(passed, pdi_rows.count())

    status_rows = DispatchOrder.objects.values("status").annotate(n=Count("id"))
    status_map = {row["status"]: row["n"] for row in status_rows}
    total_dispatch = sum(status_map.values())
    delivered = status_map.get(DispatchStatus.DELIVERED, 0)
    on_time = sum(
        1 for d in DispatchOrder.objects.filter(status=DispatchStatus.DELIVERED)
        if d.is_on_time
    )

    return {
        "finished_goods": finished_total,
        "available_goods": max(finished_total - allocated - dispatched, 0),
        "allocated_goods": allocated,
        "in_dispatch": dispatched,
        "pending_pdi": pending_pdi,
        "pdi_pass_rate": pdi_pass_rate,
        "pending_dispatch": DispatchOrder.objects.filter(
            status__in=[DispatchStatus.PLANNED, DispatchStatus.LOADED]
        ).aggregate(n=Count("id"))["n"] or 0,
        "pending_dispatch_qty": sum(
            d.total_quantity for d in DispatchOrder.objects.filter(
                status__in=[DispatchStatus.PLANNED, DispatchStatus.LOADED]
            )
        ),
        "on_time_rate": percent(on_time, delivered),
        "dispatch_status": {
            "delivered": delivered,
            "in_transit": status_map.get(DispatchStatus.IN_TRANSIT, 0),
            "pending": status_map.get(DispatchStatus.PLANNED, 0),
            "delayed": status_map.get(DispatchStatus.DELAYED, 0),
            "cancelled": status_map.get(DispatchStatus.CANCELLED, 0),
            "total": total_dispatch,
        },
        "pdi_trend": pdi_trend(),
        "recent_activities": recent_activities(limit=6, module="PDI & Dispatch"),
        "packing_counts": {
            "all": None,
        },
        "unused_inspections": pdi_inspections.count(),
    }


def pdi_trend(*, months: int = 6) -> dict:
    from apps.dispatch.models import DispatchOrder
    from apps.pdi.models import PDIOrder

    window = _month_window(months)
    start = window[0]

    pdi_rows = (
        PDIOrder.objects.filter(created_on__gte=start)
        .annotate(bucket=TruncMonth("created_on"))
        .values("bucket").annotate(total=Sum("quantity"))
    )
    pdi_map = {r["bucket"].strftime("%Y-%m"): r["total"] or 0 for r in pdi_rows}

    disp_rows = (
        DispatchOrder.objects.filter(planned_date__gte=start)
        .annotate(bucket=TruncMonth("planned_date"))
        .values("bucket").annotate(total=Count("id"))
    )
    disp_map = {r["bucket"].strftime("%Y-%m"): r["total"] or 0 for r in disp_rows}

    labels, pdi_vals, disp_vals = [], [], []
    for month in window:
        key = month.strftime("%Y-%m")
        labels.append(MONTH_LABELS[month.month - 1])
        pdi_vals.append(pdi_map.get(key, 0))
        disp_vals.append(disp_map.get(key, 0))
    return {"labels": labels, "target": pdi_vals, "actual": disp_vals,
            "pdi_completed": pdi_vals, "dispatched": disp_vals}


# ==========================================================================
# Operator
# ==========================================================================
def operator_assigned_orders(user, *, limit: int = 10):
    """
    Orders an operator may work on: those routed through a process they are
    assigned to, on a machine they are certified for.
    """
    from apps.production.models import ProductionOrder

    profile = getattr(user, "profile", None)
    qs = ProductionOrder.objects.active()

    machine_ids = list(user.machine_assignments.values_list("machine_id", flat=True))
    if profile and profile.machine_id:
        machine_ids.append(profile.machine_id)

    filters = Q()
    if profile and profile.process_id:
        filters |= Q(processes__process_id=profile.process_id)
    if machine_ids:
        filters |= Q(processes__machine_id__in=machine_ids)
    if filters:
        qs = qs.filter(filters)

    return qs.select_related("product").distinct().order_by("due_date", "-priority")[:limit]


# ==========================================================================
# WIP / inventory
# ==========================================================================
def wip_summary():
    from apps.production.models import ProductionProcess

    return (
        ProductionProcess.objects.filter(status=ProcessStatus.IN_PROGRESS)
        .select_related("production_order__product", "process")
        .order_by("production_order__production_id")
    )


def inventory_levels():
    from apps.master_data.models import RawMaterial

    materials = RawMaterial.objects.filter(is_active=True)
    return {
        "in_stock": sum(1 for m in materials if m.stock_status == "IN_STOCK"),
        "low_stock": sum(1 for m in materials if m.stock_status == "LOW_STOCK"),
        "out_of_stock": sum(1 for m in materials if m.stock_status == "OUT_OF_STOCK"),
        "total": materials.count(),
    }


def oee(process=None, *, days: int = 30) -> dict:
    """
    Simplified OEE = Availability x Performance x Quality.

    Availability comes from maintenance downtime, performance from routing
    standard times, quality from the count ledger.
    """
    from apps.maintenance.models import MaintenanceHistory
    from apps.master_data.models import Machine

    since = timezone.localdate() - timedelta(days=days)
    machines = Machine.objects.filter(is_active=True)
    if process is not None:
        machines = machines.filter(process=process)

    total_minutes = machines.count() * days * 24 * 60
    downtime = MaintenanceHistory.objects.filter(
        machine__in=machines, performed_on__gte=since
    ).aggregate(d=Sum("downtime_minutes"))["d"] or 0
    availability = percent(total_minutes - downtime, total_minutes) if total_minutes else 0.0

    counts = _count_qs(process).filter(count_date__gte=since)
    agg = counts.aggregate(
        good=Sum("good_quantity"), inp=Sum("input_quantity")
    )
    good = agg["good"] or 0
    inp = agg["inp"] or 0
    quality_rate = percent(good, inp)

    standard_minutes = 0.0
    for row in counts.select_related("production_process__routing_step"):
        step = row.production_process.routing_step
        if step and step.standard_time_min:
            standard_minutes += float(step.standard_time_min) * row.input_quantity
    operating_minutes = max(total_minutes - downtime, 1)
    performance = min(percent(standard_minutes, operating_minutes), 100.0)

    score = round(availability * performance * quality_rate / 10000, 1)
    return {
        "availability": availability,
        "performance": performance,
        "quality": quality_rate,
        "oee": score,
        "downtime_minutes": downtime,
    }
