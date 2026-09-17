"""In-app + email notification centre."""
from __future__ import annotations

from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedModel


class NotificationEvent(models.TextChoices):
    PRODUCTION_ORDER_CREATED = "PRODUCTION_ORDER_CREATED", "New Production Order"
    PRODUCTION_STARTED = "PRODUCTION_STARTED", "Production Started"
    INSPECTION_FAILED = "INSPECTION_FAILED", "Inspection Failed"
    NCR_CREATED = "NCR_CREATED", "NCR Created"
    NCR_ASSIGNED = "NCR_ASSIGNED", "NCR Assigned"
    MAINTENANCE_DUE = "MAINTENANCE_DUE", "Maintenance Due"
    MACHINE_BREAKDOWN = "MACHINE_BREAKDOWN", "Machine Breakdown"
    LOW_STOCK = "LOW_STOCK", "Low Stock"
    PDI_PENDING = "PDI_PENDING", "PDI Pending"
    DISPATCH_DELAYED = "DISPATCH_DELAYED", "Dispatch Delayed"
    DOCUMENT_APPROVAL_REQUIRED = "DOCUMENT_APPROVAL_REQUIRED", "Document Approval Required"


class Notification(TimeStampedModel):
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    event = models.CharField(max_length=40, choices=NotificationEvent.choices, db_index=True)
    title = models.CharField(max_length=160)
    message = models.TextField(blank=True)
    url = models.CharField(max_length=300, blank=True)
    production_id = models.CharField(max_length=40, blank=True, db_index=True)
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    emailed = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.title} -> {self.recipient.employee_id}"
