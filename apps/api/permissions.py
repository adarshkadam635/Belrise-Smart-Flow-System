"""DRF permission classes mirroring the portal's RBAC rules."""
from __future__ import annotations

from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.core.constants import RoleCode
from apps.core.permissions import (
    accessible_processes,
    has_role,
    is_operator,
    is_super_admin,
)


class IsSuperAdmin(BasePermission):
    message = "Super Admin access is required."

    def has_permission(self, request, view):
        return is_super_admin(request.user)


class IsMasterDataMaintainer(BasePermission):
    """Read for all authenticated users; writes for Super / Master Data Admin."""

    message = "Master data may only be changed by a Master Data Admin."

    def has_permission(self, request, view):
        if not request.user.is_authenticated:
            return False
        if request.method in SAFE_METHODS:
            return True
        return is_super_admin(request.user) or has_role(
            request.user, RoleCode.MASTER_DATA_ADMIN
        )


class BlocksOperators(BasePermission):
    """Operators may never reach administrative endpoints."""

    message = "Operators do not have access to this resource."

    def has_permission(self, request, view):
        if not request.user.is_authenticated:
            return False
        return not (is_operator(request.user) and not is_super_admin(request.user))


class ProcessScoped(BasePermission):
    """
    A Sub Admin may only touch records belonging to their own process.

    Applies to any object exposing ``process``, ``production_process.process``
    or ``machine.process``.
    """

    message = "You are not assigned to this process."

    def has_object_permission(self, request, view, obj):
        allowed = accessible_processes(request.user)
        if allowed is None:
            return True
        code = _process_code(obj)
        if code is None:
            return True
        return code in allowed


def _process_code(obj) -> str | None:
    for attr in ("process", "primary_process"):
        value = getattr(obj, attr, None)
        if value is not None and hasattr(value, "code"):
            return value.code
    pp = getattr(obj, "production_process", None)
    if pp is not None and getattr(pp, "process", None) is not None:
        return pp.process.code
    machine = getattr(obj, "machine", None)
    if machine is not None and getattr(machine, "process", None) is not None:
        return machine.process.code
    return None
