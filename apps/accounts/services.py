"""User administration services used by the Super Admin portal and the API."""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import transaction

from apps.audit.services import record_audit
from apps.core.constants import AuditAction

from .models import Role, RoleAssignment, UserMachineAssignment, UserPlantAssignment, UserProfile

User = get_user_model()


@transaction.atomic
def create_user(
    *,
    employee_id: str,
    password: str,
    first_name: str = "",
    last_name: str = "",
    email: str = "",
    phone: str = "",
    roles: list[str] | None = None,
    plant=None,
    department=None,
    process=None,
    machine=None,
    shift=None,
    designation: str = "",
    organization=None,
    actor=None,
    request=None,
    must_change_password: bool = True,
):
    """Create a user with role, plant, department, process and machine assignment."""
    user = User.objects.create_user(
        employee_id=employee_id,
        password=password,
        first_name=first_name,
        last_name=last_name,
        email=email,
        phone=phone,
        must_change_password=must_change_password,
    )
    assign_roles(user, roles or [], actor=actor, request=request)

    profile, _ = UserProfile.objects.get_or_create(user=user)
    profile.organization = organization
    profile.plant = plant
    profile.department = department
    profile.process = process
    profile.machine = machine
    profile.shift = shift
    profile.designation = designation
    profile.save()

    if plant:
        UserPlantAssignment.objects.get_or_create(user=user, plant=plant)
    if machine:
        UserMachineAssignment.objects.get_or_create(user=user, machine=machine)

    record_audit(
        user=actor, action=AuditAction.CREATE, module="HR & Access", obj=user,
        new_value={"employee_id": user.employee_id, "roles": roles or []}, request=request,
    )
    return user


@transaction.atomic
def assign_roles(user, role_codes: list[str], *, actor=None, request=None):
    previous = sorted(user.role_codes)
    RoleAssignment.objects.filter(user=user).delete()
    for index, code in enumerate(role_codes):
        role = Role.objects.filter(code=code).first()
        if role:
            RoleAssignment.objects.create(user=user, role=role, is_primary=(index == 0))
    current = sorted(user.role_codes)
    if previous != current:
        record_audit(
            user=actor, action=AuditAction.UPDATE, module="HR & Access", obj=user,
            old_value={"roles": previous}, new_value={"roles": current},
            reason="Role assignment changed", request=request,
        )
    return user


@transaction.atomic
def set_user_active(user, active: bool, *, actor=None, request=None, reason: str = ""):
    old = user.is_active
    user.is_active = active
    user.save(update_fields=["is_active"])
    record_audit(
        user=actor, action=AuditAction.UPDATE, module="HR & Access", obj=user,
        old_value={"is_active": old}, new_value={"is_active": active},
        reason=reason or ("Enabled" if active else "Disabled"), request=request,
    )
    return user


@transaction.atomic
def reset_password(user, new_password: str, *, actor=None, request=None, force_change=True):
    user.set_password(new_password)
    user.must_change_password = force_change
    user.save(update_fields=["password", "must_change_password", "last_password_change"])
    record_audit(
        user=actor, action=AuditAction.UPDATE, module="HR & Access", obj=user,
        reason="Password reset", request=request,
    )
    return user
