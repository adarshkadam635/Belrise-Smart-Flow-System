"""PDI, approval-chain and packing services with server-side release rules."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.core.constants import (
    AuditAction,
    InspectionStatus,
    PackageStatus,
    PackingStatus,
    PDIStatus,
    ProductionOrderStatus,
    ResultChoice,
    RoleCode,
)
from apps.core.utils import next_sequence
from apps.notifications.models import NotificationEvent
from apps.notifications.services import notify_roles

from .models import (
    PackingOrder,
    PackingPackage,
    PDIApproval,
    PDIInspection,
    PDIInspectionItem,
    PDIOrder,
)

APPROVAL_CHAIN = [
    (PDIApproval.Step.INSPECTION_COMPLETED, 1),
    (PDIApproval.Step.PDI_REVIEW, 2),
    (PDIApproval.Step.PDI_APPROVED, 3),
    (PDIApproval.Step.READY_FOR_PACKING, 4),
]


@transaction.atomic
def create_pdi_order(*, production_order, quantity: int, batch=None, actor=None, request=None,
                     pdi_id: str | None = None) -> PDIOrder:
    """A PDI order may only be raised once production is complete."""
    if production_order.status in {
        ProductionOrderStatus.CREATED, ProductionOrderStatus.APPROVED,
        ProductionOrderStatus.QUEUED,
    }:
        raise ValidationError(
            f"{production_order.production_id} has not entered production yet."
        )

    order = PDIOrder.objects.create(
        pdi_id=pdi_id or next_sequence(PDIOrder, "pdi_id", "PDI"),
        production_order=production_order,
        product=production_order.product,
        customer=production_order.customer,
        quantity=quantity,
        batch=batch,
        created_by=actor,
    )
    for step, seq in APPROVAL_CHAIN:
        PDIApproval.objects.create(pdi_order=order, step=step, sequence=seq)

    record_audit(
        action=AuditAction.CREATE, module="PDI & Dispatch", obj=order,
        new_value={"quantity": quantity}, user=actor, request=request,
        production_id=production_order.production_id,
    )
    notify_roles(
        [RoleCode.PDI_SUB_ADMIN],
        event=NotificationEvent.PDI_PENDING,
        title=f"PDI pending: {order.pdi_id}",
        message=f"{production_order.production_id} - {quantity} units awaiting inspection.",
        production_id=production_order.production_id,
    )
    return order


@transaction.atomic
def submit_pdi_inspection(pdi_order: PDIOrder, *, rows: list[dict], inspector=None,
                          remarks: str = "", request=None) -> PDIInspection:
    """
    Record the PDI checklist.  Each row: ``{parameter, specification,
    lower_limit, upper_limit, actual_value}``.  PASS/FAIL is recomputed here.
    """
    inspection, _ = PDIInspection.objects.get_or_create(
        pdi_order=pdi_order,
        defaults={"inspector": inspector, "created_by": inspector},
    )
    inspection.inspector = inspector or inspection.inspector
    inspection.remarks = remarks
    inspection.inspection_date = timezone.localdate()
    inspection.save()

    inspection.items.all().delete()
    for index, row in enumerate(rows, start=1):
        PDIInspectionItem.objects.create(
            inspection=inspection,
            sequence=index,
            parameter=row.get("parameter", ""),
            specification=row.get("specification", ""),
            lower_limit=row.get("lower_limit"),
            upper_limit=row.get("upper_limit"),
            actual_value=str(row.get("actual_value", "")),
        )

    result = inspection.recompute_result()
    pdi_order.inspection_status = (
        InspectionStatus.PASS if result == ResultChoice.PASS else InspectionStatus.FAIL
    )
    pdi_order.status = PDIStatus.IN_INSPECTION
    pdi_order.save(update_fields=["inspection_status", "status", "updated_at"])

    _complete_step(pdi_order, PDIApproval.Step.INSPECTION_COMPLETED, inspector)

    record_audit(
        action=AuditAction.SUBMIT, module="PDI & Dispatch", obj=pdi_order,
        new_value={"result": result}, reason=remarks, user=inspector, request=request,
        production_id=pdi_order.production_id,
        object_label=f"{pdi_order.pdi_id} inspection",
    )
    return inspection


def _complete_step(pdi_order: PDIOrder, step, actor, comments: str = ""):
    approval = pdi_order.approvals.filter(step=step).first()
    if approval and not approval.is_complete:
        approval.is_complete = True
        approval.actor = actor
        approval.decided_at = timezone.now()
        approval.comments = comments
        approval.save(update_fields=["is_complete", "actor", "decided_at", "comments"])
    return approval


@transaction.atomic
def review_pdi(pdi_order: PDIOrder, *, reviewer, comments: str = "", request=None):
    _complete_step(pdi_order, PDIApproval.Step.PDI_REVIEW, reviewer, comments)
    record_audit(
        action=AuditAction.SUBMIT, module="PDI & Dispatch", obj=pdi_order,
        reason=comments or "PDI reviewed", user=reviewer, request=request,
        production_id=pdi_order.production_id,
    )
    return pdi_order


@transaction.atomic
def approve_pdi(pdi_order: PDIOrder, *, approver, comments: str = "", request=None) -> PDIOrder:
    """PDI cannot be approved when the inspection failed or is missing."""
    inspection = getattr(pdi_order, "inspection", None)
    if inspection is None or inspection.result != ResultChoice.PASS:
        raise ValidationError(
            "PDI cannot be approved: the inspection has not passed."
        )
    previous = pdi_order.status
    pdi_order.status = PDIStatus.APPROVED
    pdi_order.save(update_fields=["status", "updated_at"])
    _complete_step(pdi_order, PDIApproval.Step.PDI_APPROVED, approver, comments)
    _complete_step(pdi_order, PDIApproval.Step.READY_FOR_PACKING, approver)

    order = pdi_order.production_order
    if order.status != ProductionOrderStatus.PDI:
        from apps.production.services import set_order_status

        try:
            set_order_status(order, ProductionOrderStatus.PDI, actor=approver,
                             note=f"{pdi_order.pdi_id} approved")
        except Exception:
            pass

    record_audit(
        action=AuditAction.APPROVE, module="PDI & Dispatch", obj=pdi_order,
        old_value={"status": previous}, new_value={"status": PDIStatus.APPROVED},
        reason=comments, user=approver, request=request,
        production_id=pdi_order.production_id,
    )
    return pdi_order


@transaction.atomic
def reject_pdi(pdi_order: PDIOrder, *, approver, comments: str = "", request=None) -> PDIOrder:
    previous = pdi_order.status
    pdi_order.status = PDIStatus.REJECTED
    pdi_order.save(update_fields=["status", "updated_at"])
    record_audit(
        action=AuditAction.REJECT, module="PDI & Dispatch", obj=pdi_order,
        old_value={"status": previous}, new_value={"status": PDIStatus.REJECTED},
        reason=comments, user=approver, request=request,
        production_id=pdi_order.production_id,
    )
    return pdi_order


# ==========================================================================
# Packing
# ==========================================================================
@transaction.atomic
def create_packing_order(*, production_order, quantity: int, package_type: str = "Carton Box",
                         units_per_package: int = 50, pdi_order: PDIOrder | None = None,
                         actor=None, request=None, packing_id: str | None = None) -> PackingOrder:
    """Packing may only start once the Production ID has an approved PDI."""
    pdi_order = pdi_order or production_order.pdi_orders.filter(
        status__in=[PDIStatus.APPROVED, PDIStatus.COMPLETED]
    ).first()
    if pdi_order is None:
        raise ValidationError(
            f"{production_order.production_id} has no approved PDI; packing cannot start."
        )

    packing = PackingOrder.objects.create(
        packing_id=packing_id or next_sequence(PackingOrder, "packing_id", "PACK"),
        production_order=production_order,
        pdi_order=pdi_order,
        product=production_order.product,
        customer=production_order.customer,
        package_quantity=quantity,
        package_type=package_type,
        units_per_package=units_per_package,
        created_by=actor,
    )
    generate_packages(packing, actor=actor)
    record_audit(
        action=AuditAction.CREATE, module="PDI & Dispatch", obj=packing,
        new_value={"quantity": quantity, "package_type": package_type},
        user=actor, request=request, production_id=production_order.production_id,
    )
    return packing


@transaction.atomic
def generate_packages(packing: PackingOrder, *, actor=None) -> list[PackingPackage]:
    """Split the packing quantity into packages and mint their label codes."""
    from apps.core.barcode import build_package_payload

    packing.packages.all().delete()
    remaining = packing.package_quantity
    per = max(packing.units_per_package, 1)
    prefix = "".join(w[0] for w in packing.package_type.split())[:2].upper() or "PK"
    created = []
    index = 1
    while remaining > 0:
        qty = min(per, remaining)
        package_no = f"{prefix}-{str(index).zfill(3)}"
        pkg = PackingPackage.objects.create(
            packing_order=packing, sequence=index, package_no=package_no, quantity=qty,
            label_code=f"{packing.packing_id}/{package_no}",
            qr_payload=build_package_payload(packing, package_no),
        )
        created.append(pkg)
        remaining -= qty
        index += 1
    return created


@transaction.atomic
def mark_package_packed(package: PackingPackage, *, actor=None, request=None):
    package.status = PackageStatus.PACKED
    package.save(update_fields=["status", "updated_at"])
    packing = package.packing_order
    if packing.status == PackingStatus.PENDING:
        packing.status = PackingStatus.IN_PACKING
        packing.save(update_fields=["status", "updated_at"])
    return package


@transaction.atomic
def complete_packing(packing: PackingOrder, *, actor=None, request=None) -> PackingOrder:
    pending = packing.packages.exclude(status=PackageStatus.PACKED)
    if pending.exists():
        raise ValidationError(
            f"{pending.count()} package(s) are still pending; packing cannot be completed."
        )
    packing.status = PackingStatus.COMPLETED
    packing.packed_on = timezone.localdate()
    packing.save(update_fields=["status", "packed_on", "updated_at"])

    from apps.production.services import set_order_status

    try:
        set_order_status(packing.production_order, ProductionOrderStatus.PACKED, actor=actor,
                         note=f"{packing.packing_id} completed")
    except Exception:
        pass

    record_audit(
        action=AuditAction.COMPLETE, module="PDI & Dispatch", obj=packing,
        new_value={"status": PackingStatus.COMPLETED}, user=actor, request=request,
        production_id=packing.production_id,
    )
    return packing
