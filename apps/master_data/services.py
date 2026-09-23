"""Master data services: keeping derived master data in step with the source."""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.core.constants import AuditAction, ProcessCode

from .models import Process, Routing, RoutingStep


@transaction.atomic
def sync_painting_routing(product, *, actor=None, request=None) -> Routing | None:
    """
    Make the product's routing agree with the coating lines picked at
    registration.

    Ticking Powder Coating or CED is the whole instruction: the Painting step
    appears in the routing by itself, which is what puts Painting in front of
    the machine user.  Unticking removes it again.  Steps for every other
    process are left exactly as the Master Data Admin arranged them.
    """
    from apps.audit.services import record_audit

    painting = Process.objects.filter(code=ProcessCode.PAINTING).first()
    if painting is None:
        return None

    chosen = list(product.painting_operations.filter(is_active=True).order_by("sequence", "code"))
    routing = product.active_routing
    if routing is None:
        if not chosen:
            return None
        routing = Routing.objects.create(
            product=product, revision="01", created_by=actor,
            remarks="Opened by the painting option chosen at registration.",
        )

    existing = {
        step.operation_id: step
        for step in routing.steps.filter(process=painting)
    }
    wanted = {operation.pk: operation for operation in chosen}

    removed = [step for op_id, step in existing.items() if op_id not in wanted]
    for step in removed:
        step.delete()

    added = []
    for op_id, operation in wanted.items():
        if op_id in existing:
            continue
        step = RoutingStep.objects.create(
            routing=routing,
            step_no=_next_step_no(routing, painting),
            process=painting,
            operation=operation,
            standard_time_min=operation.standard_time_min,
        )
        added.append(step)

    if added or removed:
        _renumber(routing)
        record_audit(
            user=actor, request=request, obj=product, module="Master Data",
            action=AuditAction.UPDATE, reason="Painting routing synchronised",
            new_value={
                "product": product.product_code,
                "added": [s.operation.name for s in added],
                "removed": [s.operation.name for s in removed if s.operation],
            },
        )
    return routing


def _next_step_no(routing: Routing, process: Process) -> int:
    """
    Slot the new step where its process belongs in the manufacturing route -
    after the last earlier process, not blindly at the end.
    """
    earlier = routing.steps.select_related("process").filter(
        process__sequence__lt=process.sequence
    ).order_by("-step_no").first()
    position = (earlier.step_no + 1) if earlier else 1
    # Make room by pushing everything at or after that position down one.
    for step in routing.steps.filter(step_no__gte=position).order_by("-step_no"):
        RoutingStep.objects.filter(pk=step.pk).update(step_no=step.step_no + 1)
    return position


def _renumber(routing: Routing) -> None:
    """Close any gaps left by a removed step."""
    for index, step in enumerate(routing.steps.order_by("step_no"), start=1):
        if step.step_no != index:
            RoutingStep.objects.filter(pk=step.pk).update(step_no=index)
    routing.effective_date = routing.effective_date or timezone.localdate()
