"""
Role-based access control helpers shared by the portal and the REST API.

Every rule here is enforced server-side.  The frontend only ever *reflects*
these decisions; it never makes them.
"""
from __future__ import annotations

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from apps.core.constants import SUB_ADMIN_PROCESS, RoleCode


def user_roles(user) -> set[str]:
    if not user.is_authenticated:
        return set()
    return set(user.role_assignments.values_list("role__code", flat=True))


def has_role(user, *codes: str) -> bool:
    return bool(user_roles(user) & set(codes))


def is_super_admin(user) -> bool:
    return user.is_authenticated and (user.is_superuser or has_role(user, RoleCode.SUPER_ADMIN))


def is_operator(user) -> bool:
    return has_role(user, RoleCode.MACHINE_USER)


def sub_admin_processes(user) -> set[str]:
    """Process codes this user may administer (empty for non Sub Admins)."""
    codes = user_roles(user)
    return {str(SUB_ADMIN_PROCESS[r]) for r in SUB_ADMIN_PROCESS if r in codes}


def accessible_processes(user) -> set[str] | None:
    """
    ``None`` means *every* process (Super Admin, Quality, Management).
    Otherwise the explicit set the user is allowed to see.
    """
    if is_super_admin(user):
        return None
    if has_role(user, RoleCode.QUALITY_USER, RoleCode.MANAGEMENT_USER,
                RoleCode.MASTER_DATA_ADMIN, RoleCode.MAINTENANCE_USER):
        return None
    codes = sub_admin_processes(user)
    profile = getattr(user, "profile", None)
    if profile and profile.process_id:
        codes.add(profile.process.code)
    return codes


def can_access_process(user, process_code: str) -> bool:
    allowed = accessible_processes(user)
    return allowed is None or process_code in allowed


def role_required(*codes: str, allow_super_admin: bool = True):
    """View decorator enforcing that the user carries one of ``codes``."""

    def decorator(view_func):
        @wraps(view_func)
        @login_required
        def _wrapped(request, *args, **kwargs):
            if allow_super_admin and is_super_admin(request.user):
                return view_func(request, *args, **kwargs)
            if not has_role(request.user, *codes):
                raise PermissionDenied("Your role does not grant access to this area.")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


def process_required(view_func):
    """
    For Sub Admin workspace views taking a ``process`` URL kwarg.

    A Bending Sub Admin cannot open the Welding workspace.
    """

    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        process_code = (kwargs.get("process") or "").upper()
        if not can_access_process(request.user, process_code):
            raise PermissionDenied(
                f"You are not assigned to the {process_code.title()} process."
            )
        return view_func(request, *args, **kwargs)

    return _wrapped
