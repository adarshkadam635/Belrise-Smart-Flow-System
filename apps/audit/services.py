"""The single entry point for writing audit events."""
from __future__ import annotations

import logging
from typing import Any

from apps.core.constants import AuditAction
from apps.core.utils import client_ip

from .middleware import get_current_request, get_current_user
from .models import AuditLog

logger = logging.getLogger("budve.audit")


def _serialise(value: Any):
    """Make arbitrary values JSON-safe."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _serialise(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_serialise(v) for v in value]
    return str(value)


def record_audit(
    *,
    action: str,
    module: str,
    obj=None,
    user=None,
    request=None,
    old_value=None,
    new_value=None,
    reason: str = "",
    object_label: str = "",
    production_id: str = "",
) -> AuditLog | None:
    """
    Write one audit row.  Never raises - auditing must not break a transaction
    that is otherwise valid, but failures are logged loudly.
    """
    try:
        request = request or get_current_request()
        user = user or get_current_user()
        role = ""
        if user is not None:
            role = user.role_label

        object_type = obj.__class__.__name__ if obj is not None else ""
        object_id = str(getattr(obj, "pk", "") or "")
        label = object_label or (str(obj) if obj is not None else "")

        if not production_id and obj is not None:
            candidate = getattr(obj, "production_id", None)
            if isinstance(candidate, str):
                production_id = candidate
            else:
                order = getattr(obj, "production_order", None)
                if order is not None:
                    production_id = getattr(order, "production_id", "") or ""

        return AuditLog.objects.create(
            user=user if getattr(user, "pk", None) else None,
            role=role,
            ip_address=client_ip(request) if request else None,
            action=action,
            module=module,
            object_type=object_type,
            object_id=object_id,
            object_label=label[:200],
            production_id=(production_id or "")[:40],
            old_value=_serialise(old_value),
            new_value=_serialise(new_value),
            reason=reason,
        )
    except Exception:  # pragma: no cover - defensive
        logger.exception("Failed to write audit log for %s/%s", module, action)
        return None


def snapshot(instance, fields: list[str]) -> dict:
    """Capture selected field values for before/after comparison."""
    data = {}
    for field in fields:
        value = getattr(instance, field, None)
        data[field] = _serialise(value)
    return data


def audit_change(instance, fields: list[str], before: dict, *, module: str, reason: str = "",
                 user=None, request=None):
    """Record an UPDATE only when something actually changed."""
    after = snapshot(instance, fields)
    changed_before = {k: v for k, v in before.items() if after.get(k) != v}
    changed_after = {k: v for k, v in after.items() if before.get(k) != v}
    if not changed_after:
        return None
    return record_audit(
        action=AuditAction.UPDATE, module=module, obj=instance,
        old_value=changed_before, new_value=changed_after,
        reason=reason, user=user, request=request,
    )
