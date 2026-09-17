"""Notification fan-out: in-app rows plus optional e-mail."""
from __future__ import annotations

import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.utils import timezone

from .models import Notification

logger = logging.getLogger("budve.notifications")
User = get_user_model()


def notify_users(users, *, event: str, title: str, message: str = "", url: str = "",
                 production_id: str = "", send_email: bool = False) -> list[Notification]:
    created = []
    for user in {u for u in users if u is not None}:
        created.append(
            Notification.objects.create(
                recipient=user, event=event, title=title, message=message,
                url=url, production_id=production_id,
            )
        )
    if send_email:
        recipients = [u.email for u in users if getattr(u, "email", "")]
        if recipients:
            try:
                send_mail(
                    subject=f"[BUDVE SmartFlow] {title}",
                    message=message or title,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=recipients,
                    fail_silently=True,
                )
                Notification.objects.filter(pk__in=[n.pk for n in created]).update(emailed=True)
            except Exception:  # pragma: no cover
                logger.exception("Notification e-mail failed")
    return created


def notify_roles(role_codes: list[str], **kwargs) -> list[Notification]:
    users = User.objects.filter(
        is_active=True, role_assignments__role__code__in=role_codes
    ).distinct()
    return notify_users(list(users), **kwargs)


def mark_read(user, ids=None) -> int:
    qs = user.notifications.filter(is_read=False)
    if ids:
        qs = qs.filter(pk__in=ids)
    return qs.update(is_read=True, read_at=timezone.now())
