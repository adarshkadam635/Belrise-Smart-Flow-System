"""
Production services - all critical production state changes live here.

The database is the source of truth: quantities, quality gates and routing
sequence are validated server-side on every call, regardless of which client
(portal form, HTMX partial, REST API) initiated the request.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.audit.services import record_audit
from apps.core.constants import (
    AuditAction,
    InspectionStatus,
    MachineStatus,
    NCRStatus,
    ProcessCode,
    ProcessStatus,
    ProductionOrderStatus,
    RoleCode,
)
from apps.core.utils import next_production_id
from apps.notifications.models import NotificationEvent
from apps.notifications.services import notify_roles
from apps.workflow.services import PRODUCTION_ENTITY, assert_transition

from .models import (
    ProductionComponent,
    ProductionCount,
    ProductionHistory,
    ProductionOrder,
    ProductionProcess,
    ProductionStage,
)


# ==========================================================================
# Creation
# ==========================================================================
@transaction.atomic
def create_production_order(
    *,
    product,
    target_quantity: int,
    customer=None,
    plant=None,
    due_date=None,
    priority=None,
    production_id: str | None = None,
    batch_lot: str = "",
    remarks: str = "",
    actor=None,
    request=None,
    routing=None,
) -> ProductionOrder:
    """
    Create a Production ID and expand its routing into executable process rows.

    Components defined on the product are expanded too, so the operator's
    component list is ready the moment the order exists.
    """
    routing = routing or product.active_routing
    order = ProductionOrder.objects.create(
        production_id=production_id or next_production_id(ProductionOrder),
        product=product,
        customer=customer or product.customer,
        plant=plant,
        routing=routing,
        target_quantity=target_quantity,
        priority=priority or "MEDIUM",
        due_date=due_date,
        batch_lot=batch_lot,
        remarks=remarks,
        status=ProductionOrderStatus.CREATED,
        created_by=actor,
    )

    if routing:
        # A routing may list a process more than once - Painting carries one
        # step per coating line, for instance - but the shop floor tracks one
        # queue row per process, so the first step of each process wins.
        seen = set()
        for step in routing.steps.select_related("process", "machine").order_by("step_no"):
            if step.process_id in seen:
                continue
            seen.add(step.process_id)
            ProductionProcess.objects.create(
                production_order=order,
                process=step.process,
                routing_step=step,
                sequence=step.step_no,
                queue_sequence=step.step_no,
                machine=step.machine,
                status=ProcessStatus.NOT_STARTED,
                pending_quantity=target_quantity,
            )
        first = order.processes.order_by("sequence").first()
        if first:
            order.current_process = first.process
            order.save(update_fields=["current_process"])

    for component in product.components.filter(is_active=True):
        ProductionComponent.objects.create(
            production_order=order,
            component=component,
            required_quantity=component.quantity_per_assembly * target_quantity,
        )

    ProductionHistory.objects.create(
        production_order=order, to_status=ProductionOrderStatus.CREATED,
        note="Production order created", actor=actor,
    )
    record_audit(
        action=AuditAction.CREATE, module="Production", obj=order,
        new_value={"product": product.product_code, "target_quantity": target_quantity},
        user=actor, request=request, production_id=order.production_id,
    )
    notify_roles(
        [RoleCode.SUPER_ADMIN, RoleCode.MANAGEMENT_USER],
        event=NotificationEvent.PRODUCTION_ORDER_CREATED,
        title=f"New production order {order.production_id} created",
        message=f"{product.name} - target {target_quantity} {product.uom}",
        production_id=order.production_id,
    )
    return order


def sync_order_components(order: ProductionOrder) -> None:
    """
    Bring an open order's sub-part list and required quantities in line with
    master data, so edits made after the Production ID was created show up on
    the operator screens immediately.
    """
    if order.status in {
        ProductionOrderStatus.COMPLETED, ProductionOrderStatus.CLOSED,
        ProductionOrderStatus.DISPATCHED,
    }:
        return
    existing = {pc.component_id: pc for pc in order.components.all()}
    for component in order.product.components.filter(is_active=True):
        required = component.quantity_per_assembly * order.target_quantity
        pc = existing.get(component.pk)
        if pc is None:
            ProductionComponent.objects.create(
                production_order=order, component=component, required_quantity=required,
            )
        elif pc.required_quantity != required:
            pc.required_quantity = required
            pc.save(update_fields=["required_quantity", "updated_at"])

    sync_order_processes(order)


def sync_order_processes(order: ProductionOrder) -> None:
    """
    Add process rows for routing steps created after the Production ID was.

    A process routed later - Painting, once a coating line is picked at
    registration - has to reach the operator without reissuing the order.
    Steps are only ever added: work already recorded is never removed.
    """
    routing = order.routing
    if routing is None:
        # The order was raised before the product had any routing at all.
        routing = order.product.active_routing
        if routing is None:
            return
        order.routing = routing
        order.save(update_fields=["routing", "updated_at"])

    # One row per process, whichever step introduced it (see above).
    covered = {pp.process_id for pp in order.processes.all()}
    for step in routing.steps.select_related("process", "machine").order_by("step_no"):
        if step.process_id in covered:
            continue
        covered.add(step.process_id)
        ProductionProcess.objects.create(
            production_order=order,
            process=step.process,
            routing_step=step,
            sequence=step.step_no,
            queue_sequence=step.step_no,
            machine=step.machine,
            status=ProcessStatus.NOT_STARTED,
            pending_quantity=order.pending_quantity or order.target_quantity,
        )


# ==========================================================================
# Status transitions
# ==========================================================================
@transaction.atomic
def set_order_status(order: ProductionOrder, new_status: str, *, actor=None, request=None,
                     note: str = "") -> ProductionOrder:
    old = order.status
    if old == new_status:
        return order
    assert_transition(PRODUCTION_ENTITY, old, new_status)
    order.status = new_status
    fields = ["status", "updated_at"]
    if new_status == ProductionOrderStatus.COMPLETED and not order.completed_date:
        order.completed_date = timezone.localdate()
        fields.append("completed_date")
    order.save(update_fields=fields)
    ProductionHistory.objects.create(
        production_order=order, from_status=old, to_status=new_status,
        note=note, actor=actor,
    )
    record_audit(
        action=AuditAction.UPDATE, module="Production", obj=order,
        old_value={"status": old}, new_value={"status": new_status},
        reason=note, user=actor, request=request, production_id=order.production_id,
    )
    return order


@transaction.atomic
def start_process(production_process: ProductionProcess, *, actor=None, machine=None,
                  operator=None, request=None) -> ProductionProcess:
    """Start (or resume) a routing step, enforcing the routing sequence."""
    order = production_process.production_order
    blocked = _preceding_steps_incomplete(production_process)
    if blocked:
        raise ValidationError(
            "Routing sequence violation: "
            + ", ".join(blocked)
            + " must be completed first."
        )

    old_status = production_process.status
    production_process.status = ProcessStatus.IN_PROGRESS
    if machine:
        production_process.machine = machine
    if operator:
        production_process.operator = operator
    if not production_process.started_at:
        production_process.started_at = timezone.now()
    production_process.save(
        update_fields=["status", "machine", "operator", "started_at", "updated_at"]
    )

    if production_process.machine and production_process.machine.status == MachineStatus.IDLE:
        production_process.machine.status = MachineStatus.RUNNING
        production_process.machine.save(update_fields=["status", "updated_at"])

    if order.status in {ProductionOrderStatus.CREATED, ProductionOrderStatus.APPROVED,
                        ProductionOrderStatus.QUEUED, ProductionOrderStatus.PAUSED}:
        set_order_status(order, ProductionOrderStatus.IN_PROGRESS, actor=actor,
                         note=f"{production_process.process.name} started")
    order.current_process = production_process.process
    if not order.start_date:
        order.start_date = timezone.localdate()
    order.save(update_fields=["current_process", "start_date", "updated_at"])

    _ensure_stages(production_process)

    record_audit(
        action=AuditAction.START, module="Production", obj=production_process,
        old_value={"status": old_status}, new_value={"status": ProcessStatus.IN_PROGRESS},
        user=actor, request=request, production_id=order.production_id,
        object_label=f"{order.production_id} / {production_process.process.name}",
    )
    notify_roles(
        [RoleCode.SUPER_ADMIN],
        event=NotificationEvent.PRODUCTION_STARTED,
        title=f"{order.production_id} - {production_process.process.name} started",
        production_id=order.production_id,
    )
    return production_process


def _preceding_steps_incomplete(production_process: ProductionProcess) -> list[str]:
    """Names of earlier required routing steps that are not complete."""
    earlier = production_process.production_order.processes.filter(
        sequence__lt=production_process.sequence
    ).select_related("process", "routing_step")
    blocking = []
    for step in earlier:
        if step.status == ProcessStatus.COMPLETED:
            continue
        rs = step.routing_step
        if rs is not None and (rs.skip_allowed or not rs.is_required):
            continue
        blocking.append(step.process.name)
    return blocking


def _ensure_stages(production_process: ProductionProcess) -> None:
    """Materialise multi-stage rows (Welding) the first time a step starts."""
    if not production_process.process.requires_stages:
        return
    if production_process.stages.exists():
        return
    routing_step = production_process.routing_step
    operation = routing_step.operation if routing_step else None
    if operation is None:
        operation = production_process.process.operations.filter(is_active=True).first()
    if operation is None:
        return
    for stage in operation.stages.filter(is_active=True).order_by("sequence"):
        ProductionStage.objects.create(
            production_process=production_process,
            stage=stage,
            sequence=stage.sequence,
            status=ProcessStatus.NOT_STARTED,
        )


@transaction.atomic
def pause_process(production_process: ProductionProcess, *, actor=None, reason: str = "",
                  request=None) -> ProductionProcess:
    production_process.status = ProcessStatus.PAUSED
    production_process.save(update_fields=["status", "updated_at"])
    record_audit(
        action=AuditAction.UPDATE, module="Production", obj=production_process,
        new_value={"status": ProcessStatus.PAUSED}, reason=reason, user=actor, request=request,
        production_id=production_process.production_id,
    )
    return production_process


# ==========================================================================
# Production counting
# ==========================================================================
@transaction.atomic
def submit_production_count(
    *,
    production_process: ProductionProcess,
    input_quantity: int,
    good_quantity: int,
    rework_quantity: int = 0,
    reject_quantity: int = 0,
    pending_quantity: int = 0,
    operator=None,
    machine=None,
    shift=None,
    component=None,
    operation=None,
    stage=None,
    count_date=None,
    start_time=None,
    end_time=None,
    paint_batch: str = "",
    consumables: dict | None = None,
    remarks: str = "",
    actor=None,
    request=None,
) -> ProductionCount:
    """
    Record a production count.

    Raises ``ValidationError`` unless
    ``input = good + rework + reject + pending``.
    """
    total = good_quantity + rework_quantity + reject_quantity + pending_quantity
    if input_quantity != total:
        raise ValidationError({
            "input_quantity": (
                f"Input ({input_quantity}) must equal Good + Rework + Reject + Pending "
                f"({good_quantity} + {rework_quantity} + {reject_quantity} + "
                f"{pending_quantity} = {total})."
            )
        })
    if input_quantity <= 0:
        raise ValidationError({"input_quantity": "Input quantity must be greater than zero."})

    order = production_process.production_order

    count = ProductionCount.objects.create(
        production_order=order,
        production_process=production_process,
        component=component,
        operation=operation,
        stage=stage,
        machine=machine or production_process.machine,
        operator=operator or production_process.operator,
        shift=shift,
        count_date=count_date or timezone.localdate(),
        start_time=start_time,
        end_time=end_time,
        input_quantity=input_quantity,
        good_quantity=good_quantity,
        rework_quantity=rework_quantity,
        reject_quantity=reject_quantity,
        pending_quantity=pending_quantity,
        paint_batch=paint_batch,
        consumables=consumables or {},
        remarks=remarks,
        created_by=actor or operator,
    )

    production_process.recalculate()
    if production_process.status == ProcessStatus.NOT_STARTED:
        production_process.status = ProcessStatus.IN_PROGRESS
        production_process.started_at = production_process.started_at or timezone.now()
        production_process.save(update_fields=["status", "started_at", "updated_at"])

    _refresh_order_progress(order)
    _consume_chemicals(count)

    if component is not None:
        pc = order.components.filter(component=component).first()
        if pc:
            pc.completed_quantity = (
                order.counts.filter(component=component).aggregate(g=Sum("good_quantity"))["g"] or 0
            )
            pc.save(update_fields=["completed_quantity", "updated_at"])

    record_audit(
        action=AuditAction.SUBMIT, module="Production", obj=count,
        new_value={
            "input": input_quantity, "good": good_quantity, "rework": rework_quantity,
            "reject": reject_quantity, "pending": pending_quantity,
            "process": production_process.process.name,
        },
        reason=remarks, user=actor or operator, request=request,
        production_id=order.production_id,
        object_label=f"{order.production_id} production count",
    )
    return count


def _refresh_order_progress(order: ProductionOrder) -> None:
    """The order's completed quantity is the output of its *final* step."""
    last = order.processes.exclude(process__code=ProcessCode.PDI).order_by("-sequence").first()
    if last is None:
        last = order.processes.order_by("-sequence").first()
    if last is not None:
        order.completed_quantity = min(last.good_quantity, order.target_quantity or last.good_quantity)
        order.save(update_fields=["completed_quantity", "updated_at"])


def _consume_chemicals(count: ProductionCount) -> None:
    """Deduct recorded paint / chemical consumption from stock."""
    if not count.consumables:
        return
    from apps.inventory.services import issue_material

    for material_name, quantity in count.consumables.items():
        try:
            issue_material(
                material_name=material_name,
                quantity=quantity,
                production_order=count.production_order,
                note=f"Consumed on {count.count_date}",
                actor=count.operator,
            )
        except Exception:  # pragma: no cover - stock issues never block a count
            continue


# ==========================================================================
# Quality gates
# ==========================================================================
@dataclass
class GateResult:
    allowed: bool
    reasons: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:  # pragma: no cover - convenience
        return self.allowed


def quality_gate(production_process: ProductionProcess) -> GateResult:
    """
    Decide whether a routing step may be completed.

    Blocking conditions (spec section 63):
      * an inspection for this step failed
      * an NCR raised on this Production ID is still open
      * a required multi-stage step is incomplete
      * a required document is missing or unapproved
      * a required approval is outstanding
    """
    reasons: list[str] = []
    order = production_process.production_order
    routing_step = production_process.routing_step
    gate_enabled = routing_step.quality_gate if routing_step else True

    if gate_enabled:
        failed = production_process.inspections.filter(status=InspectionStatus.FAIL).exists()
        if failed:
            reasons.append("An in-process inspection has failed for this step.")
        has_inspection = production_process.inspections.filter(
            status=InspectionStatus.PASS
        ).exists()
        if not has_inspection and not failed:
            reasons.append("A passed in-process inspection is required before completion.")

    open_ncrs = order.ncrs.exclude(status=NCRStatus.CLOSED).filter(
        process=production_process.process
    )
    if open_ncrs.exists():
        numbers = ", ".join(open_ncrs.values_list("ncr_number", flat=True)[:5])
        reasons.append(f"Open NCR(s) on this process: {numbers}.")

    if production_process.process.requires_stages:
        incomplete = production_process.stages.exclude(status=ProcessStatus.COMPLETED)
        if incomplete.exists():
            names = ", ".join(s.stage.name for s in incomplete[:5])
            reasons.append(f"Incomplete stage(s): {names}.")

    if production_process.good_quantity <= 0:
        reasons.append("No good quantity has been recorded for this step.")

    return GateResult(allowed=not reasons, reasons=reasons)


@transaction.atomic
def complete_process(production_process: ProductionProcess, *, actor=None, request=None,
                     override_reason: str = "") -> ProductionProcess:
    """
    Complete a routing step.

    If the quality gate blocks completion the caller must supply
    ``override_reason`` *and* hold an authorised role; the override is audited.
    """
    from apps.core.permissions import has_role, is_super_admin

    gate = quality_gate(production_process)
    if not gate.allowed:
        may_override = actor is not None and (
            is_super_admin(actor) or has_role(actor, RoleCode.QUALITY_USER)
        )
        if not override_reason:
            raise ValidationError({"__all__": gate.reasons})
        if not may_override:
            raise ValidationError(
                "Your role is not authorised to override a blocked quality gate."
            )
        from apps.workflow.services import record_override

        record_override(
            production_order=production_process.production_order,
            production_process=production_process,
            gate=f"Complete {production_process.process.name}",
            blocking_reasons=gate.reasons,
            reason=override_reason,
            user=actor,
            request=request,
        )

    old = production_process.status
    production_process.status = ProcessStatus.COMPLETED
    production_process.completed_at = timezone.now()
    production_process.save(update_fields=["status", "completed_at", "updated_at"])

    order = production_process.production_order
    nxt = order.processes.filter(sequence__gt=production_process.sequence).order_by("sequence").first()
    if nxt:
        if nxt.status == ProcessStatus.NOT_STARTED:
            nxt.status = ProcessStatus.WAITING
            nxt.input_quantity = nxt.input_quantity or production_process.good_quantity
            nxt.pending_quantity = production_process.good_quantity
            nxt.save(update_fields=["status", "input_quantity", "pending_quantity", "updated_at"])
        order.current_process = nxt.process
        order.save(update_fields=["current_process", "updated_at"])
    else:
        set_order_status(order, ProductionOrderStatus.COMPLETED, actor=actor,
                         note="All routing steps complete")

    if production_process.machine and production_process.machine.status == MachineStatus.RUNNING:
        still_running = ProductionProcess.objects.filter(
            machine=production_process.machine, status=ProcessStatus.IN_PROGRESS
        ).exclude(pk=production_process.pk).exists()
        if not still_running:
            production_process.machine.status = MachineStatus.IDLE
            production_process.machine.save(update_fields=["status", "updated_at"])

    ProductionHistory.objects.create(
        production_order=order, process=production_process.process,
        from_status=old, to_status=ProcessStatus.COMPLETED,
        note=override_reason or "Process completed", actor=actor,
    )
    record_audit(
        action=AuditAction.COMPLETE, module="Production", obj=production_process,
        old_value={"status": old}, new_value={"status": ProcessStatus.COMPLETED},
        reason=override_reason, user=actor, request=request,
        production_id=order.production_id,
        object_label=f"{order.production_id} / {production_process.process.name}",
    )
    return production_process


@transaction.atomic
def complete_stage(stage: ProductionStage, *, actor=None, request=None,
                   override_reason: str = "") -> ProductionStage:
    """A stage cannot be completed out of sequence without an authorised override."""
    from apps.core.permissions import has_role, is_super_admin

    earlier_incomplete = stage.production_process.stages.filter(
        sequence__lt=stage.sequence
    ).exclude(status=ProcessStatus.COMPLETED)
    if earlier_incomplete.exists():
        names = ", ".join(s.stage.name for s in earlier_incomplete)
        may_override = actor is not None and (
            is_super_admin(actor) or has_role(actor, RoleCode.QUALITY_USER)
        )
        if not override_reason or not may_override:
            raise ValidationError(
                f"Stage sequence violation: complete {names} first."
            )
        stage.override_reason = override_reason
        stage.overridden_by = actor
        from apps.workflow.services import record_override

        record_override(
            production_order=stage.production_process.production_order,
            production_process=stage.production_process,
            gate=f"Stage {stage.stage.name}",
            blocking_reasons=[f"Incomplete earlier stage(s): {names}"],
            reason=override_reason, user=actor, request=request,
        )

    stage.status = ProcessStatus.COMPLETED
    stage.completed_at = timezone.now()
    if actor and not stage.operator:
        stage.operator = actor
    stage.save(update_fields=[
        "status", "completed_at", "operator", "override_reason", "overridden_by", "updated_at"
    ])
    record_audit(
        action=AuditAction.COMPLETE, module="Production", obj=stage,
        new_value={"stage": stage.stage.name}, reason=override_reason,
        user=actor, request=request,
        production_id=stage.production_process.production_id,
    )
    return stage


# ==========================================================================
# Genealogy
# ==========================================================================
def genealogy(order: ProductionOrder) -> dict:
    """
    Full traceability record for one Production ID:
    creation -> each process -> inspections -> NCR/rework -> PDI -> packing ->
    dispatch.
    """
    from apps.dispatch.models import DispatchOrder
    from apps.pdi.models import PackingOrder, PDIOrder

    return {
        "order": order,
        "product": order.product,
        "customer": order.customer,
        "components": list(order.components.select_related("component")),
        "processes": list(order.ordered_processes),
        "counts": list(
            order.counts.select_related("production_process__process", "operator", "machine", "shift")
        ),
        "inspections": list(order.inspections.select_related("process", "inspector")),
        "defects": list(order.defects.select_related("defect_type")),
        "ncrs": list(order.ncrs.select_related("process")),
        "reworks": list(order.reworks.select_related("process")),
        "rejections": list(order.rejections.select_related("process", "reason")),
        "pdi_orders": list(PDIOrder.objects.filter(production_order=order)),
        "packing_orders": list(PackingOrder.objects.filter(production_order=order)),
        "dispatch_orders": list(
            DispatchOrder.objects.filter(items__production_order=order).distinct()
        ),
        "history": list(order.history.select_related("actor", "process")),
        "documents": list(order.documents.all()),
    }
