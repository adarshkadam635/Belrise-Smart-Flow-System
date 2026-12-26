"""Core middleware: scoped multi-session isolation and idle session timeout."""
from __future__ import annotations

import time

from django.conf import settings
from django.contrib.auth import login, logout
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.middleware import SessionMiddleware
from django.shortcuts import redirect
from django.utils.cache import patch_vary_headers
from django.utils.http import http_date


class AutoLoginMiddleware:
    """
    Sign-in is disabled: every request is auto-authenticated as a standing
    Super Admin account so the app is usable without a login step.
    """

    AUTO_EMPLOYEE_ID = "AUTO-ADMIN"

    def __init__(self, get_response):
        self.get_response = get_response
        self._user_id = None

    def __call__(self, request):
        if not request.user.is_authenticated:
            user = self._get_auto_user()
            if user is not None:
                login(request, user)
                request.user = user
        return self.get_response(request)

    def _get_auto_user(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        if self._user_id is not None:
            try:
                return User.objects.get(pk=self._user_id)
            except User.DoesNotExist:
                self._user_id = None
        user, created = User.objects.get_or_create(
            employee_id=self.AUTO_EMPLOYEE_ID,
            defaults={
                "first_name": "Auto",
                "last_name": "Admin",
                "is_staff": True,
                "is_superuser": True,
                "is_active": True,
            },
        )
        if created:
            user.set_unusable_password()
            user.save(update_fields=["password"])
        self._user_id = user.pk
        return user


class ScopedSessionMiddleware(SessionMiddleware):
    """
    Independent session cookies for Admin portal vs Operator portal.

    - Operator portal (/operator/*): uses ``OPERATOR_SESSION_COOKIE_NAME`` (default: "op_sessionid").
    - Admin portal (all other paths): uses ``SESSION_COOKIE_NAME`` (default: "sessionid").

    This allows administrators and shop-floor operators to be signed in simultaneously
    in different browser tabs without overwriting or logging each other out.
    """

    def get_cookie_name(self, request) -> str:
        if request.path.startswith("/operator/"):
            op_name = getattr(settings, "OPERATOR_SESSION_COOKIE_NAME", "op_sessionid")
            # Always isolate on operator login and logout endpoints
            if request.path.rstrip("/") in ("/operator/login", "/operator/logout"):
                return op_name
            # If operator session cookie is present, use it
            if op_name in request.COOKIES:
                return op_name
            # Fallback to standard session cookie (e.g. Django test client or Super Admin)
            if settings.SESSION_COOKIE_NAME in request.COOKIES:
                return settings.SESSION_COOKIE_NAME
            return op_name
        return settings.SESSION_COOKIE_NAME

    def process_request(self, request):
        cookie_name = self.get_cookie_name(request)
        request._session_cookie_name = cookie_name
        session_key = request.COOKIES.get(cookie_name)
        request.session = self.SessionStore(session_key)

    def process_response(self, request, response):
        try:
            accessed = request.session.accessed
            modified = request.session.modified
            empty = request.session.is_empty()
        except AttributeError:
            return response

        cookie_name = getattr(request, "_session_cookie_name", self.get_cookie_name(request))

        if cookie_name in request.COOKIES and empty:
            response.delete_cookie(
                cookie_name,
                path=settings.SESSION_COOKIE_PATH,
                domain=settings.SESSION_COOKIE_DOMAIN,
                samesite=settings.SESSION_COOKIE_SAMESITE,
            )
            patch_vary_headers(response, ("Cookie",))
        else:
            if accessed:
                patch_vary_headers(response, ("Cookie",))
            if (modified or settings.SESSION_SAVE_EVERY_REQUEST) and not empty:
                if request.session.get_expire_at_browser_close():
                    max_age = None
                    expires = None
                else:
                    max_age = request.session.get_expiry_age()
                    expires_time = time.time() + max_age
                    expires = http_date(expires_time)
                if response.status_code < 500:
                    try:
                        request.session.save()
                    except UpdateError:
                        raise SessionInterrupted(
                            "The request's session was deleted before the "
                            "request completed. The user may have logged "
                            "out in a concurrent request, for example."
                        )
                    response.set_cookie(
                        cookie_name,
                        request.session.session_key,
                        max_age=max_age,
                        expires=expires,
                        domain=settings.SESSION_COOKIE_DOMAIN,
                        path=settings.SESSION_COOKIE_PATH,
                        secure=settings.SESSION_COOKIE_SECURE or None,
                        httponly=settings.SESSION_COOKIE_HTTPONLY or None,
                        samesite=settings.SESSION_COOKIE_SAMESITE,
                    )
        return response


class SessionTimeoutMiddleware:
    """Logs a user out after ``SESSION_COOKIE_AGE`` seconds of inactivity."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.timeout = getattr(settings, "SESSION_COOKIE_AGE", 3600)

    def __call__(self, request):
        if request.user.is_authenticated:
            now = time.time()
            last = request.session.get("_last_activity")
            if last and now - last > self.timeout:
                logout(request)
                login_url = "portal:op_login" if request.path.startswith("/operator/") else settings.LOGIN_URL
                return redirect(login_url)
            request.session["_last_activity"] = now
        return self.get_response(request)
