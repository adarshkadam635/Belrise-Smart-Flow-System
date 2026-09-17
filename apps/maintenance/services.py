"""Maintenance services: request lifecycle and machine availability."""
from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record_audit
from apps.core.constants import (
    AuditAction,
    MachineStatus,
    MaintenanceStatus,
    MaintenanceType,
    RoleCode,
)
from apps.core.utils import next_sequence, percent
from apps.notifications.models import NotificationEvent
from apps.notifications.services import notify_roles

from .models import MaintenanceHistory, MaintenanceRequest


@transaction.atomic
def raise_request(*, machine, issue: str, request_type: str = MaintenanceType.PREVENTIVE,
                  priority: str = "MEDIUM", description: str = "", actor=None, request=None):
    mr = MaintenanceRequest.objects.create(
        request_no=next_sequence(MaintenanceRequest, "request_no", "MR"),
        machine=machine, request_type=request_type, priority=priority,
        issue=issue, description=description, requested_by=actor, created_by=actor,
    )
    if request_type == MaintenanceType.BREAKDOWN:
        machine.status = MachineStatus.BREAKDOWN
        machine.save(update_fields=["status", "updated_at"])
        notify_roles(
            [RoleCode.SUPER_ADMIN, RoleCode.MAINTENANCE_USER],
            event=NotificationEvent.MACHINE_BREAKDOWN,
            title=f"Machine breakdown: {machine.machine_id}",
            message=issue,
        )
    else:
        notify_roles(
            [RoleCode.MAINTENANCE_USER],
            event=NotificationEvent.MAINTENANCE_DUE,
            title=f"Maintenance requested: {machine.machine_id}",
            message=issue,
        )
    record_audit(
        action=AuditAction.CREATE, module="Maintenance", obj=mr,
        new_value={"machine": machine.machine_id, "type": request_type},
        user=actor, request=request,
    )
    return mr


@transaction.atomic
def complete_request(mr: MaintenanceRequest, *, resolution: str, actor=None, request=None,
                     next_due=None):
    mr.status = MaintenanceStatus.COMPLETED
    mr.end_time = mr.end_time or timezone.now()
    mr.start_time = mr.start_time or mr.created_at
    mr.downtime_minutes = mr.compute_downtime()
    mr.resolution = resolution
    mr.save(update_fields=[
        "status", "start_time", "end_time", "downtime_minutes", "resolution", "updated_at"
    ])

    machine = mr.machine
    today = timezone.localdate()
    machine.last_maintenance = today
    machine.next_maintenance = next_due or (
        today + timedelta(days=machine.maintenance_interval_days or 90)
    )
    machine.status = MachineStatus.IDLE
    machine.save(update_fields=[
        "last_maintenance", "next_maintenance", "status", "updated_at"
    ])

    MaintenanceHistory.objects.create(
        machine=machine, request=mr, maintenance_type=mr.request_type,
        performed_on=today, performed_by=mr.assigned_technician or actor,
        downtime_minutes=mr.downtime_minutes, work_done=resolution,
        next_due=machine.next_maintenance, created_by=actor,
    )
    record_audit(
        action=AuditAction.COMPLETE, module="Maintenance", obj=mr,
        new_value={"downtime_minutes": mr.downtime_minutes}, reason=resolution,
        user=actor, request=request,
    )
    return mr


def machine_availability(machine, *, days: int = 30) -> float:
    """Availability % = (calendar minutes - downtime) / calendar minutes."""
    since = timezone.localdate() - timedelta(days=days)
    downtime = sum(
        h.downtime_minutes
        for h in machine.maintenance_history.filter(performed_on__gte=since)
    )
    total = days * 24 * 60
    return percent(total - downtime, total)
