"""
Configurable workflow engine.

Process transitions are *data*, not code: a Super Admin can change which
statuses may follow which, and which approvals a document / NCR / PDI / master
data change requires, without a deployment.
"""
from __future__ import annotations

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models

from apps.core.constants import ApprovalStatus
from apps.core.models import ActivatableModel, AuthoredModel, TimeStampedModel


class WorkflowEntity(models.TextChoices):
    PRODUCTION_ORDER = "PRODUCTION_ORDER", "Production Order"
    DOCUMENT = "DOCUMENT", "Document"
    NCR = "NCR", "NCR"
    PDI = "PDI", "PDI"
    MASTER_DATA = "MASTER_DATA", "Master Data"


class Workflow(ActivatableModel, AuthoredModel):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    entity = models.CharField(max_length=30, choices=WorkflowEntity.choices, db_index=True)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["entity", "name"]

    def __str__(self) -> str:
        return self.name


class WorkflowStep(models.Model):
    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="steps")
    sequence = models.PositiveIntegerField()
    name = models.CharField(max_length=120)
    approver_role = models.ForeignKey(
        "accounts.Role", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="workflow_steps",
    )
    is_required = models.BooleanField(default=True)
    allows_return = models.BooleanField(default=True)
    sla_hours = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["workflow", "sequence"]
        constraints = [
            models.UniqueConstraint(fields=["workflow", "sequence"], name="uniq_workflow_step")
        ]

    def __str__(self) -> str:
        return f"{self.workflow.code} / {self.sequence}. {self.name}"


class WorkflowApproval(TimeStampedModel):
    """A decision recorded against any object taking part in a workflow."""

    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="approvals")
    step = models.ForeignKey(
        WorkflowStep, null=True, blank=True, on_delete=models.SET_NULL, related_name="approvals"
    )
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=60)
    target = GenericForeignKey("content_type", "object_id")
    status = models.CharField(
        max_length=20, choices=ApprovalStatus.choices,
        default=ApprovalStatus.PENDING, db_index=True,
    )
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="workflow_approvals",
    )
    comments = models.TextField(blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["content_type", "object_id"])]

    def __str__(self) -> str:
        return f"{self.workflow.code} {self.status}"


class StateTransition(models.Model):
    """
    Allowed status transitions for an entity.

    ``ProductionOrder`` moves Created -> Approved -> Queued -> In Progress ->
    ... -> Closed; the permitted edges live here rather than in an ``if`` tree.
    """

    entity = models.CharField(max_length=30, choices=WorkflowEntity.choices, db_index=True)
    from_status = models.CharField(max_length=30)
    to_status = models.CharField(max_length=30)
    requires_role = models.ForeignKey(
        "accounts.Role", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="transitions",
    )
    requires_quality_pass = models.BooleanField(default=False)
    description = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["entity", "from_status", "to_status"]
        constraints = [
            models.UniqueConstraint(
                fields=["entity", "from_status", "to_status"], name="uniq_state_transition"
            )
        ]

    def __str__(self) -> str:
        return f"{self.entity}: {self.from_status} -> {self.to_status}"


class GateOverride(TimeStampedModel):
    """
    An authorised override of a blocked quality gate.

    Every override records who, why and when - and raises an audit event.
    """

    production_order = models.ForeignKey(
        "production.ProductionOrder", on_delete=models.CASCADE, related_name="gate_overrides"
    )
    production_process = models.ForeignKey(
        "production.ProductionProcess", null=True, blank=True,
        on_delete=models.CASCADE, related_name="gate_overrides",
    )
    gate = models.CharField(max_length=80)
    blocking_reasons = models.JSONField(default=list, blank=True)
    reason = models.TextField()
    overridden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="gate_overrides",
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Override {self.gate} on {self.production_order.production_id}"
