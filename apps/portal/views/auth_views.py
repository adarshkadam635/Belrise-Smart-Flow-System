"""Authentication: admin login, operator login, logout, landing router."""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

from apps.core.constants import ProcessCode, RoleCode
from apps.core.permissions import has_role, is_operator, is_super_admin, sub_admin_processes


def _landing_url(user) -> str:
    """Send each role to the portal it owns."""
    from django.urls import reverse

    if is_super_admin(user) or has_role(user, RoleCode.MASTER_DATA_ADMIN,
                                        RoleCode.MANAGEMENT_USER, RoleCode.QUALITY_USER,
                                        RoleCode.MAINTENANCE_USER):
        return reverse("portal:sa_dashboard")
    if has_role(user, RoleCode.PDI_SUB_ADMIN):
        return reverse("portal:pdi_dashboard")
    owned = sub_admin_processes(user) - {str(ProcessCode.PDI)}
    if owned:
        from apps.master_data.models import Process

        process = Process.objects.filter(code__in=owned).order_by("sequence").first()
        if process:
            return reverse("portal:ws_dashboard", kwargs={"process": process.slug})
    if is_operator(user):
        return reverse("portal:op_dashboard")
    return reverse("portal:sa_dashboard")


@never_cache
@csrf_protect
def login_view(request):
    """Administrative login (Super Admin, Master Data Admin, Sub Admins)."""
    if request.user.is_authenticated:
        return redirect(_landing_url(request.user))

    error = ""
    employee_id = ""
    if request.method == "POST":
        employee_id = (request.POST.get("employee_id") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(request, username=employee_id, password=password)
        if user is None:
            error = "Invalid User ID or password."
        elif not user.is_active:
            error = "This account has been disabled. Contact your Super Admin."
        else:
            login(request, user)
            nxt = request.GET.get("next")
            return redirect(nxt or _landing_url(user))

    return render(request, "auth/login.html", {
        "error": error,
        "employee_id": employee_id,
        "seed_users": _seed_hint(),
    })


@never_cache
@csrf_protect
def operator_login(request):
    """The dedicated shop-floor Operator Login screen."""
    if request.user.is_authenticated and is_operator(request.user):
        return redirect("portal:op_dashboard")

    error = ""
    employee_id = ""
    if request.method == "POST":
        employee_id = (request.POST.get("employee_id") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(request, username=employee_id, password=password)
        if user is None:
            error = "Invalid User ID or password."
        elif not user.is_active:
            error = "This account has been disabled. Contact your supervisor."
        else:
            login(request, user)
            if is_operator(user) or is_super_admin(user):
                return redirect("portal:op_dashboard")
            return redirect(_landing_url(user))

    return render(request, "auth/operator_login.html", {
        "error": error, "employee_id": employee_id,
    })


def logout_view(request):
    was_operator = request.user.is_authenticated and is_operator(request.user)
    logout(request)
    messages.info(request, "You have been signed out.")
    return redirect("portal:op_login" if was_operator else "portal:login")


@login_required
def home(request):
    return redirect(_landing_url(request.user))


def _seed_hint():
    """
    Development seed credentials shown on the login card.

    Only rendered when DEBUG is on - production deployments must rotate these.
    """
    from django.conf import settings

    if not settings.DEBUG:
        return []
    return [
        ("Super Admin", "SA-001"),
        ("Master Data Admin", "MD-001"),
        ("Bending Sub Admin", "BS-001"),
        ("Pressing Sub Admin", "PS-001"),
        ("Welding Sub Admin", "WS-001"),
        ("Painting Sub Admin", "PT-001"),
        ("PDI Sub Admin", "PD-001"),
        ("Operator", "OP-BND-001"),
    ]
