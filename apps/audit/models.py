"""Immutable audit trail - every critical change is recorded here."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.constants import AuditAction
from apps.core.models import TimeStampedModel


class AuditLog(TimeStampedModel):
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="audit_entries",
    )
    role = models.CharField(max_length=80, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    action = models.CharField(max_length=20, choices=AuditAction.choices, db_index=True)
    module = models.CharField(max_length=60, db_index=True)
    object_type = models.CharField(max_length=80, blank=True)
    object_id = models.CharField(max_length=60, blank=True, db_index=True)
    object_label = models.CharField(max_length=200, blank=True)
    production_id = models.CharField(max_length=40, blank=True, db_index=True)
    old_value = models.JSONField(null=True, blank=True)
    new_value = models.JSONField(null=True, blank=True)
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-timestamp"]
        verbose_name = "Audit log"
        indexes = [
            models.Index(fields=["module", "-timestamp"]),
            models.Index(fields=["object_type", "object_id"]),
        ]

    def __str__(self) -> str:
        return f"[{self.timestamp:%Y-%m-%d %H:%M}] {self.user_display} {self.get_action_display()} {self.object_label}"

    @property
    def user_display(self) -> str:
        return self.user.full_name if self.user else "System"

    @property
    def headline(self) -> str:
        """Short sentence used by the "Recent Activities" cards."""
        label = self.object_label or self.object_type
        return f"{label} {self.get_action_display().lower()}"
