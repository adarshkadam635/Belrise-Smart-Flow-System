"""Keep a UserProfile alive for every user and audit authentication."""
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db.models.signals import post_save
from django.dispatch import receiver

from apps.core.constants import AuditAction
from apps.core.utils import client_ip

from .models import LoginAudit, UserProfile

User = get_user_model()


@receiver(post_save, sender=User)
def ensure_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.get_or_create(user=instance)


@receiver(user_logged_in)
def on_login(sender, request, user, **kwargs):
    from apps.audit.services import record_audit

    LoginAudit.objects.create(
        employee_id=user.employee_id,
        user=user,
        successful=True,
        ip_address=client_ip(request) or None,
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:300],
    )
    record_audit(user=user, action=AuditAction.LOGIN, module="Accounts", obj=user, request=request)


@receiver(user_logged_out)
def on_logout(sender, request, user, **kwargs):
    from apps.audit.services import record_audit

    if user:
        record_audit(
            user=user, action=AuditAction.LOGOUT, module="Accounts", obj=user, request=request
        )


@receiver(user_login_failed)
def on_login_failed(sender, credentials, request=None, **kwargs):
    employee_id = (credentials or {}).get("username") or ""
    LoginAudit.objects.create(
        employee_id=employee_id[:40],
        successful=False,
        ip_address=client_ip(request) if request else None,
        user_agent=(request.META.get("HTTP_USER_AGENT", "")[:300] if request else ""),
    )
