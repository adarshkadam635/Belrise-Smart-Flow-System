"""Preventive, breakdown and corrective maintenance with downtime tracking."""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.constants import MaintenanceStatus, MaintenanceType, Priority
from apps.core.models import AuthoredModel


class MaintenanceRequest(AuthoredModel):
    request_no = models.CharField(max_length=40, unique=True, db_index=True)
    machine = models.ForeignKey(
        "master_data.Machine", on_delete=models.CASCADE, related_name="maintenance_requests"
    )
    request_type = models.CharField(
        max_length=20, choices=MaintenanceType.choices, default=MaintenanceType.PREVENTIVE
    )
    priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
    issue = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="maintenance_requested",
    )
    assigned_technician = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="maintenance_assigned",
    )
    start_time = models.DateTimeField(null=True, blank=True)
    end_time = models.DateTimeField(null=True, blank=True)
    downtime_minutes = models.PositiveIntegerField(default=0)
    resolution = models.TextField(blank=True)
    status = models.CharField(
        max_length=20, choices=MaintenanceStatus.choices,
        default=MaintenanceStatus.REQUESTED, db_index=True,
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.request_no} - {self.machine.machine_id}"

    def compute_downtime(self) -> int:
        if self.start_time and self.end_time:
            delta = self.end_time - self.start_time
            return max(int(delta.total_seconds() // 60), 0)
        return self.downtime_minutes

    @property
    def downtime_label(self) -> str:
        minutes = self.compute_downtime()
        hours, mins = divmod(minutes, 60)
        return f"{hours}h {mins}m" if hours else f"{mins}m"


class MaintenanceHistory(AuthoredModel):
    machine = models.ForeignKey(
        "master_data.Machine", on_delete=models.CASCADE, related_name="maintenance_history"
    )
    request = models.ForeignKey(
        MaintenanceRequest, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="history",
    )
    maintenance_type = models.CharField(
        max_length=20, choices=MaintenanceType.choices, default=MaintenanceType.PREVENTIVE
    )
    performed_on = models.DateField(default=timezone.localdate)
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="maintenance_performed",
    )
    downtime_minutes = models.PositiveIntegerField(default=0)
    work_done = models.TextField(blank=True)
    next_due = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-performed_on"]
        verbose_name = "Maintenance history"
        verbose_name_plural = "Maintenance history"

    def __str__(self) -> str:
        return f"{self.machine.machine_id} {self.performed_on}"
