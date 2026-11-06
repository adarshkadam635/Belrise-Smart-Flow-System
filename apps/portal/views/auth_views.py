"""Authentication: admin login, operator login, logout, landing router."""
from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.utils.http import url_has_allowed_host_and_scheme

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
            if not url_has_allowed_host_and_scheme(
                nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()
            ):
                nxt = None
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
    if request.user.is_authenticated and (is_operator(request.user) or is_super_admin(request.user)):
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
        elif not (is_operator(user) or is_super_admin(user)):
            error = "This login screen is for shop-floor operators. Please use the Admin Portal login."
        else:
            login(request, user)
            return redirect("portal:op_dashboard")

    return render(request, "auth/operator_login.html", {
        "error": error,
        "employee_id": employee_id,
        "seed_operators": _seed_operator_hint(),
    })


@never_cache
def operator_logout(request):
    """The dedicated shop-floor Operator Logout (clears operator session)."""
    logout(request)
    messages.info(request, "You have been signed out.")
    return redirect("portal:op_login")


def logout_view(request):
    was_operator = request.user.is_authenticated and is_operator(request.user)
    logout(request)
    messages.info(request, "You have been signed out.")
    return redirect("portal:op_login" if was_operator else "portal:login")


@never_cache
def home(request):
    """Landing router: directs authenticated sessions to their respective portal."""
    if request.user.is_authenticated:
        return redirect(_landing_url(request.user))
    # If not authenticated on the admin session, check if an operator session is active
    from django.conf import settings
    op_name = getattr(settings, "OPERATOR_SESSION_COOKIE_NAME", "op_sessionid")
    if op_name in request.COOKIES:
        from importlib import import_module
        from django.contrib.auth import SESSION_KEY
        engine = import_module(settings.SESSION_ENGINE)
        op_session = engine.SessionStore(request.COOKIES.get(op_name))
        if SESSION_KEY in op_session:
            return redirect("portal:op_dashboard")
    return redirect("portal:login")


def _seed_hint():
    """
    Development seed credentials shown on the admin login card.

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
    ]


def _seed_operator_hint():
    """Seed credentials shown on the operator login card."""
    from django.conf import settings

    if not settings.DEBUG:
        return []
    return [
        ("Bending Operator", "OP-BND-001"),
    ]
