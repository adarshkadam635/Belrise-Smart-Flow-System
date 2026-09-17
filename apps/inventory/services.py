"""Inventory services: receipts, issues and finished-goods posting."""
from __future__ import annotations

from decimal import Decimal

from django.db import transaction

from apps.audit.services import record_audit
from apps.core.constants import AuditAction, MovementType, RoleCode
from apps.master_data.models import RawMaterial
from apps.notifications.models import NotificationEvent
from apps.notifications.services import notify_roles

from .models import BatchLot, FinishedGoods, StockMovement


def _to_decimal(value) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0")


@transaction.atomic
def receive_material(*, material: RawMaterial, quantity, batch: BatchLot | None = None,
                     supplier=None, reference: str = "", note: str = "", actor=None):
    qty = _to_decimal(quantity)
    material.current_stock = (material.current_stock or Decimal("0")) + qty
    material.save(update_fields=["current_stock", "updated_at"])
    movement = StockMovement.objects.create(
        material=material, movement_type=MovementType.RECEIPT, quantity=qty,
        batch=batch, reference=reference, note=note, created_by=actor,
    )
    record_audit(
        action=AuditAction.CREATE, module="Inventory", obj=movement,
        new_value={"material": material.material_code, "quantity": str(qty)},
        user=actor,
    )
    return movement


@transaction.atomic
def issue_material(*, material: RawMaterial | None = None, material_name: str = "",
                   quantity=0, production_order=None, batch=None, note: str = "", actor=None):
    """
    Issue stock to production.  ``material_name`` is accepted so painting
    consumption (keyed by "Primer", "Top Coat", ...) resolves to the master.
    """
    if material is None and material_name:
        material = (
            RawMaterial.objects.filter(name__iexact=material_name).first()
            or RawMaterial.objects.filter(name__icontains=material_name).first()
        )
    if material is None:
        return None

    qty = _to_decimal(quantity)
    material.current_stock = max((material.current_stock or Decimal("0")) - qty, Decimal("0"))
    material.save(update_fields=["current_stock", "updated_at"])

    movement = StockMovement.objects.create(
        material=material, movement_type=MovementType.ISSUE, quantity=qty,
        batch=batch, production_order=production_order, note=note, created_by=actor,
    )
    if material.stock_status != "IN_STOCK":
        notify_roles(
            [RoleCode.SUPER_ADMIN, RoleCode.MASTER_DATA_ADMIN],
            event=NotificationEvent.LOW_STOCK,
            title=f"Low stock: {material.material_code} - {material.name}",
            message=f"Current stock {material.current_stock} {material.uom} "
                    f"(minimum {material.minimum_stock}).",
        )
    return movement


@transaction.atomic
def post_finished_goods(*, production_order, quantity: int, batch: BatchLot | None = None,
                        location=None, actor=None) -> FinishedGoods:
    """Move completed good quantity into finished-goods inventory."""
    fg, created = FinishedGoods.objects.get_or_create(
        production_order=production_order, batch=batch,
        defaults={
            "product": production_order.product,
            "location": location,
            "finished_quantity": quantity,
            "created_by": actor,
        },
    )
    if not created:
        fg.finished_quantity = quantity
        if location:
            fg.location = location
        fg.save(update_fields=["finished_quantity", "location", "updated_at"])

    StockMovement.objects.create(
        product=production_order.product, movement_type=MovementType.RECEIPT,
        quantity=Decimal(quantity), batch=batch, production_order=production_order,
        to_location=location, reference=production_order.production_id,
        note="Finished goods posted", created_by=actor,
    )
    record_audit(
        action=AuditAction.CREATE, module="Inventory", obj=fg,
        new_value={"finished_quantity": quantity},
        user=actor, production_id=production_order.production_id,
    )
    return fg


@transaction.atomic
def allocate_finished_goods(fg: FinishedGoods, quantity: int, *, actor=None):
    if quantity > fg.available_quantity:
        from django.core.exceptions import ValidationError

        raise ValidationError(
            f"Only {fg.available_quantity} units are available on "
            f"{fg.production_id}; cannot allocate {quantity}."
        )
    fg.allocated_quantity += quantity
    fg.save(update_fields=["allocated_quantity", "updated_at"])
    return fg
