"""Shared database-backed protection against repeated password guesses."""
from datetime import timedelta

from django.contrib.auth.backends import ModelBackend
from django.utils import timezone

from apps.accounts.models import LoginAudit
from apps.core.utils import client_ip


class RateLimitedBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        employee_id = username or kwargs.get("employee_id", "")
        attempts = LoginAudit.objects.filter(
            successful=False, created_at__gte=timezone.now() - timedelta(minutes=15)
        )
        # Both limits are shared across serverless instances and login endpoints.
        if attempts.filter(employee_id__iexact=employee_id[:40]).count() >= 10:
            return None
        ip = client_ip(request) if request else None
        if ip and attempts.filter(ip_address=ip).count() >= 30:
            return None
        return super().authenticate(request, username=username, password=password, **kwargs)
