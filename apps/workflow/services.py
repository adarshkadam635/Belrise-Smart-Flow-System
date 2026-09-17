"""Workflow engine services: transition validation and gate overrides."""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.audit.services import record_audit
from apps.core.constants import AuditAction

from .models import GateOverride, StateTransition, WorkflowEntity


def allowed_transitions(entity: str, from_status: str) -> list[str]:
    return list(
        StateTransition.objects.filter(entity=entity, from_status=from_status)
        .values_list("to_status", flat=True)
    )


def can_transition(entity: str, from_status: str, to_status: str) -> bool:
    if from_status == to_status:
        return True
    if not StateTransition.objects.filter(entity=entity).exists():
        # No configuration loaded yet - fall back to permissive behaviour so a
        # fresh install is still usable; seeding installs the real edges.
        return True
    return StateTransition.objects.filter(
        entity=entity, from_status=from_status, to_status=to_status
    ).exists()


def assert_transition(entity: str, from_status: str, to_status: str) -> None:
    if not can_transition(entity, from_status, to_status):
        raise ValidationError(
            f"Transition {from_status} -> {to_status} is not permitted for {entity}."
        )


@transaction.atomic
def record_override(*, production_order, production_process=None, gate: str,
                    blocking_reasons: list[str], reason: str, user, request=None) -> GateOverride:
    """Authorised users may pass a blocked gate; the override is audited."""
    if not reason or not reason.strip():
        raise ValidationError("A reason is required to override a quality gate.")
    override = GateOverride.objects.create(
        production_order=production_order,
        production_process=production_process,
        gate=gate,
        blocking_reasons=blocking_reasons,
        reason=reason.strip(),
        overridden_by=user,
    )
    record_audit(
        action=AuditAction.OVERRIDE, module="Workflow Engine", obj=production_order,
        new_value={"gate": gate, "blocking_reasons": blocking_reasons},
        reason=reason, user=user, request=request,
        production_id=production_order.production_id,
    )
    return override


PRODUCTION_ENTITY = WorkflowEntity.PRODUCTION_ORDER
