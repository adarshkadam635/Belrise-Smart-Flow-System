"""
Dispatch services.

Final release rules (spec section 64) are enforced here, server-side:
finished goods cannot be dispatched until production is complete, final
inspection passed, PDI approved and packing completed.
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.core.constants import (
    AuditAction,
    DispatchStatus,
    InspectionStatus,
    PackingStatus,
    PDIStatus,
    ProcessStatus,
    ProductionOrderStatus,
    RoleCode,
)
from apps.core.utils import next_sequence
from apps.notifications.models import NotificationEvent
from apps.notifications.services import notify_roles

from .models import DispatchHistory, DispatchItem, DispatchOrder, Shipment


def release_check(production_order) -> list[str]:
    """Return the list of reasons this Production ID may not be dispatched."""
    reasons: list[str] = []

    incomplete = production_order.processes.exclude(
        process__code="PDI"
    ).exclude(status=ProcessStatus.COMPLETED)
    if incomplete.exists():
        names = ", ".join(p.process.name for p in incomplete)
        reasons.append(f"Production is not complete: {names} still open.")

    from apps.core.constants import ResultChoice
    from apps.quality.models import Inspection, InspectionType

    final_pass = Inspection.objects.filter(
        production_order=production_order,
        inspection_type__in=[InspectionType.FINAL, InspectionType.PDI],
        status=InspectionStatus.PASS,
    ).exists() or production_order.pdi_orders.filter(
        inspection__result=ResultChoice.PASS
    ).exists()
    if not final_pass:
        reasons.append("Final inspection has not passed.")

    pdi_ok = production_order.pdi_orders.filter(
        status__in=[PDIStatus.APPROVED, PDIStatus.COMPLETED]
    ).exists()
    if not pdi_ok:
        reasons.append("PDI approval is missing.")

    packed = production_order.packing_orders.filter(status=PackingStatus.COMPLETED).exists()
    if not packed:
        reasons.append("Packing has not been completed.")

    return reasons


@transaction.atomic
def create_dispatch_order(*, customer, items: list[dict], planned_date=None, vehicle_number: str = "",
                          transporter=None, driver_name: str = "", driver_contact: str = "",
                          route: str = "", remarks: str = "", actor=None, request=None,
                          dispatch_id: str | None = None, allow_override: bool = False,
                          override_reason: str = "") -> DispatchOrder:
    """
    ``items`` = ``[{"production_order": <obj>, "quantity": int,
    "packing_order": <obj|None>}]``
    """
    blocking: list[str] = []
    for item in items:
        reasons = release_check(item["production_order"])
        if reasons:
            blocking.append(
                f"{item['production_order'].production_id}: " + " ".join(reasons)
            )
    if blocking and not (allow_override and override_reason):
        raise ValidationError(blocking)

    order = DispatchOrder.objects.create(
        dispatch_id=dispatch_id or next_sequence(DispatchOrder, "dispatch_id", "DISP"),
        customer=customer,
        vehicle_number=vehicle_number,
        transporter=transporter,
        driver_name=driver_name,
        driver_contact=driver_contact,
        route=route,
        planned_date=planned_date,
        remarks=remarks,
        created_by=actor,
    )
    for item in items:
        packing = item.get("packing_order")
        DispatchItem.objects.create(
            dispatch_order=order,
            production_order=item["production_order"],
            product=item["production_order"].product,
            packing_order=packing,
            quantity=item["quantity"],
            package_count=packing.packages.count() if packing else 0,
        )
    Shipment.objects.create(dispatch_order=order, status=DispatchStatus.PLANNED, created_by=actor)
    DispatchHistory.objects.create(
        dispatch_order=order, to_status=DispatchStatus.PLANNED,
        note=override_reason or "Dispatch order created", actor=actor,
    )
    record_audit(
        action=AuditAction.CREATE, module="PDI & Dispatch", obj=order,
        new_value={"customer": customer.name, "items": len(items)},
        reason=override_reason, user=actor, request=request,
        production_id=order.primary_production_id,
    )
    if blocking:
        record_audit(
            action=AuditAction.OVERRIDE, module="PDI & Dispatch", obj=order,
            new_value={"blocking_reasons": blocking}, reason=override_reason,
            user=actor, request=request,
        )
    return order


@transaction.atomic
def set_dispatch_status(order: DispatchOrder, status: str, *, actor=None, request=None,
                        note: str = "") -> DispatchOrder:
    previous = order.status
    order.status = status
    fields = ["status", "updated_at"]
    now = timezone.now()

    shipment = getattr(order, "shipment", None)
    if shipment:
        shipment.status = status
        if status == DispatchStatus.LOADED and not shipment.loaded_at:
            shipment.loaded_at = now
        if status == DispatchStatus.IN_TRANSIT and not shipment.dispatched_at:
            shipment.dispatched_at = now
            order.actual_date = timezone.localdate()
            fields.append("actual_date")
        if status == DispatchStatus.DELIVERED and not shipment.delivered_at:
            shipment.delivered_at = now
        shipment.save()

    order.save(update_fields=fields)
    DispatchHistory.objects.create(
        dispatch_order=order, from_status=previous, to_status=status, note=note, actor=actor
    )

    if status in {DispatchStatus.IN_TRANSIT, DispatchStatus.DELIVERED}:
        from apps.production.services import set_order_status

        for item in order.items.select_related("production_order"):
            fg = item.production_order.finished_goods.first()
            if fg:
                fg.dispatched_quantity = min(
                    fg.dispatched_quantity + item.quantity, fg.finished_quantity
                )
                fg.allocated_quantity = max(fg.allocated_quantity - item.quantity, 0)
                fg.save(update_fields=["dispatched_quantity", "allocated_quantity", "updated_at"])
            try:
                set_order_status(
                    item.production_order, ProductionOrderStatus.DISPATCHED,
                    actor=actor, note=f"{order.dispatch_id} {status}",
                )
            except Exception:
                pass

    if status == DispatchStatus.DELAYED:
        notify_roles(
            [RoleCode.PDI_SUB_ADMIN, RoleCode.SUPER_ADMIN],
            event=NotificationEvent.DISPATCH_DELAYED,
            title=f"Dispatch delayed: {order.dispatch_id}",
            message=note,
        )

    record_audit(
        action=AuditAction.UPDATE, module="PDI & Dispatch", obj=order,
        old_value={"status": previous}, new_value={"status": status},
        reason=note, user=actor, request=request,
        production_id=order.primary_production_id,
    )
    return order
