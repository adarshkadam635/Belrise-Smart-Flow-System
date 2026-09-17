"""Core middleware: idle session timeout."""
from __future__ import annotations

import time

from django.conf import settings
from django.contrib.auth import logout
from django.shortcuts import redirect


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
                return redirect(settings.LOGIN_URL)
            request.session["_last_activity"] = now
        return self.get_response(request)
