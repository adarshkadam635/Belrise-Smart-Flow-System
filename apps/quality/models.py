"""
Quality: inspections, defects, NCR, rework, rejection and CAPA.

PASS/FAIL is never taken from the browser - it is recomputed from the
tolerance master every time a result is saved.
"""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.core.constants import (
    DefectStatus,
    InspectionStatus,
    NCRStatus,
    RejectionStatus,
    ResultChoice,
    ReworkStatus,
    Severity,
)
from apps.core.models import AuthoredModel, TimeStampedModel, UUIDModel
from apps.core.utils import evaluate_tolerance


class InspectionType(models.TextChoices):
    IN_PROCESS = "IN_PROCESS", "In-Process Inspection"
    FINAL = "FINAL", "Final Inspection"
    CHECKSHEET = "CHECKSHEET", "Operator Checksheet"
    PDI = "PDI", "PDI Inspection"


class Inspection(AuthoredModel, UUIDModel):
    inspection_no = models.CharField(max_length=40, unique=True, db_index=True)
    inspection_type = models.CharField(
        max_length=20, choices=InspectionType.choices, default=InspectionType.IN_PROCESS
    )
    production_order = models.ForeignKey(
        "production.ProductionOrder", on_delete=models.CASCADE, related_name="inspections"
    )
    production_process = models.ForeignKey(
        "production.ProductionProcess", null=True, blank=True,
        on_delete=models.CASCADE, related_name="inspections",
    )
    process = models.ForeignKey(
        "master_data.Process", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="inspections",
    )
    component = models.ForeignKey(
        "master_data.ProductComponent", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="inspections",
    )
    operation = models.ForeignKey(
        "master_data.Operation", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="inspections",
    )
    stage = models.ForeignKey(
        "master_data.OperationStage", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="inspections",
        help_text="The welding stage checked, when the sheet covers a whole stage.",
    )
    inspection_date = models.DateField(default=timezone.localdate, db_index=True)
    inspector = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="inspections",
    )
    sample_size = models.PositiveIntegerField(default=0)
    accepted_quantity = models.PositiveIntegerField(default=0)
    rejected_quantity = models.PositiveIntegerField(default=0)
    status = models.CharField(
        max_length=20, choices=InspectionStatus.choices,
        default=InspectionStatus.PENDING, db_index=True,
    )
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-inspection_date", "-created_at"]

    def __str__(self) -> str:
        return f"{self.inspection_no} ({self.production_order.production_id})"

    @property
    def production_id(self) -> str:
        return self.production_order.production_id

    @property
    def is_pass(self) -> bool:
        return self.status == InspectionStatus.PASS

    def recompute_status(self, commit: bool = True) -> str:
        """Overall status is FAIL if any parameter failed."""
        results = list(self.results.all())
        if not results:
            self.status = InspectionStatus.UNDER_INSPECTION
        elif any(r.result == ResultChoice.FAIL for r in results):
            self.status = InspectionStatus.FAIL
        else:
            self.status = InspectionStatus.PASS
        if commit:
            self.save(update_fields=["status", "updated_at"])
        return self.status


class InspectionResult(models.Model):
    """One measured parameter on an inspection or operator checksheet."""

    inspection = models.ForeignKey(Inspection, on_delete=models.CASCADE, related_name="results")
    parameter = models.ForeignKey(
        "master_data.QualityParameter", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="results",
    )
    sequence = models.PositiveIntegerField(default=1)
    parameter_name = models.CharField(max_length=120)
    specification = models.CharField(max_length=120, blank=True)
    lower_limit = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    upper_limit = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    actual_value = models.CharField(max_length=60, blank=True)
    result = models.CharField(max_length=10, choices=ResultChoice.choices, blank=True)

    class Meta:
        ordering = ["sequence", "id"]

    def __str__(self) -> str:
        return f"{self.parameter_name}: {self.actual_value} -> {self.result}"

    def save(self, *args, **kwargs):
        # The server always decides PASS / FAIL.
        self.result = evaluate_tolerance(self.actual_value, self.lower_limit, self.upper_limit)
        super().save(*args, **kwargs)

    @property
    def limits_label(self) -> str:
        if self.lower_limit is not None and self.upper_limit is not None:
            return f"{self.lower_limit} - {self.upper_limit}"
        if self.upper_limit is not None:
            return f"≤ {self.upper_limit}"
        if self.lower_limit is not None:
            return f"≥ {self.lower_limit}"
        return "-"


class Defect(AuthoredModel):
    """A defect occurrence recorded against a Production ID."""

    defect_type = models.ForeignKey(
        "master_data.DefectType", on_delete=models.PROTECT, related_name="occurrences"
    )
    production_order = models.ForeignKey(
        "production.ProductionOrder", null=True, blank=True,
        on_delete=models.CASCADE, related_name="defects",
    )
    production_process = models.ForeignKey(
        "production.ProductionProcess", null=True, blank=True,
        on_delete=models.CASCADE, related_name="defects",
    )
    inspection = models.ForeignKey(
        Inspection, null=True, blank=True, on_delete=models.SET_NULL, related_name="defects"
    )
    quantity = models.PositiveIntegerField(default=0)
    severity = models.CharField(max_length=20, choices=Severity.choices, default=Severity.MAJOR)
    status = models.CharField(
        max_length=20, choices=DefectStatus.choices, default=DefectStatus.OPEN, db_index=True
    )
    detected_on = models.DateField(default=timezone.localdate)
    description = models.TextField(blank=True)

    class Meta:
        ordering = ["-detected_on", "-created_at"]

    def __str__(self) -> str:
        return f"{self.defect_type.code} x{self.quantity}"

    @property
    def code(self) -> str:
        return self.defect_type.code

    @property
    def name(self) -> str:
        return self.defect_type.name

    @property
    def category(self) -> str:
        return self.defect_type.category


class NCR(AuthoredModel, UUIDModel):
    """Non-Conformance Report."""

    ncr_number = models.CharField(max_length=40, unique=True, db_index=True)
    production_order = models.ForeignKey(
        "production.ProductionOrder", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="ncrs",
    )
    product = models.ForeignKey(
        "master_data.Product", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="ncrs",
    )
    process = models.ForeignKey(
        "master_data.Process", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="ncrs",
    )
    machine = models.ForeignKey(
        "master_data.Machine", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="ncrs",
    )
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="ncrs_raised",
    )
    ncr_type = models.ForeignKey(
        "master_data.NCRType", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="ncrs",
    )
    defect_type = models.ForeignKey(
        "master_data.DefectType", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="ncrs",
    )
    issue = models.CharField(max_length=250)
    quantity = models.PositiveIntegerField(default=0)
    severity = models.CharField(max_length=20, choices=Severity.choices, default=Severity.MAJOR)
    root_cause = models.TextField(blank=True)
    containment_action = models.TextField(blank=True)
    corrective_action = models.TextField(blank=True)
    preventive_action = models.TextField(blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="ncrs_owned",
    )
    due_date = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=NCRStatus.choices, default=NCRStatus.OPEN, db_index=True
    )
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "NCR"
        verbose_name_plural = "NCRs"

    def __str__(self) -> str:
        return self.ncr_number

    @property
    def production_id(self) -> str:
        return self.production_order.production_id if self.production_order else ""

    @property
    def is_open(self) -> bool:
        return self.status != NCRStatus.CLOSED


class Rework(AuthoredModel):
    reference_no = models.CharField(max_length=40, unique=True, db_index=True)
    production_order = models.ForeignKey(
        "production.ProductionOrder", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="reworks",
    )
    process = models.ForeignKey(
        "master_data.Process", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="reworks",
    )
    ncr = models.ForeignKey(
        NCR, null=True, blank=True, on_delete=models.SET_NULL, related_name="reworks"
    )
    quantity = models.PositiveIntegerField(default=0)
    reason = models.CharField(max_length=200)
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="reworks",
    )
    rework_date = models.DateField(default=timezone.localdate)
    status = models.CharField(
        max_length=20, choices=ReworkStatus.choices, default=ReworkStatus.OPEN, db_index=True
    )
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="reworks_verified",
    )
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-rework_date", "-created_at"]

    def __str__(self) -> str:
        return self.reference_no

    @property
    def production_id(self) -> str:
        return self.production_order.production_id if self.production_order else ""


class RejectionReason(TimeStampedModel):
    """Approved rejection reasons - a rejection cannot be filed without one."""

    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=150)
    requires_approval = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]

    def __str__(self) -> str:
        return self.name


class Rejection(AuthoredModel):
    reference_no = models.CharField(max_length=40, unique=True, db_index=True)
    production_order = models.ForeignKey(
        "production.ProductionOrder", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="rejections",
    )
    process = models.ForeignKey(
        "master_data.Process", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="rejections",
    )
    ncr = models.ForeignKey(
        NCR, null=True, blank=True, on_delete=models.SET_NULL, related_name="rejections"
    )
    quantity = models.PositiveIntegerField(default=0)
    reason = models.ForeignKey(
        RejectionReason, on_delete=models.PROTECT, related_name="rejections"
    )
    reason_note = models.CharField(max_length=200, blank=True)
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="rejections",
    )
    rejection_date = models.DateField(default=timezone.localdate)
    status = models.CharField(
        max_length=20, choices=RejectionStatus.choices,
        default=RejectionStatus.PENDING, db_index=True,
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="rejections_approved",
    )

    class Meta:
        ordering = ["-rejection_date", "-created_at"]

    def __str__(self) -> str:
        return self.reference_no

    @property
    def production_id(self) -> str:
        return self.production_order.production_id if self.production_order else ""


class CAPA(AuthoredModel):
    capa_number = models.CharField(max_length=40, unique=True, db_index=True)
    ncr = models.ForeignKey(
        NCR, null=True, blank=True, on_delete=models.SET_NULL, related_name="capas"
    )
    title = models.CharField(max_length=200)
    root_cause = models.TextField(blank=True)
    corrective_action = models.TextField(blank=True)
    preventive_action = models.TextField(blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="capas",
    )
    due_date = models.DateField(null=True, blank=True)
    effectiveness_check = models.TextField(blank=True)
    status = models.CharField(
        max_length=20, choices=NCRStatus.choices, default=NCRStatus.OPEN, db_index=True
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "CAPA"
        verbose_name_plural = "CAPAs"

    def __str__(self) -> str:
        return self.capa_number


class CustomerComplaint(AuthoredModel):
    complaint_no = models.CharField(max_length=40, unique=True, db_index=True)
    customer = models.ForeignKey(
        "master_data.Customer", on_delete=models.PROTECT, related_name="complaints"
    )
    production_order = models.ForeignKey(
        "production.ProductionOrder", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="complaints",
    )
    product = models.ForeignKey(
        "master_data.Product", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="complaints",
    )
    received_on = models.DateField(default=timezone.localdate)
    description = models.TextField()
    quantity = models.PositiveIntegerField(default=0)
    severity = models.CharField(max_length=20, choices=Severity.choices, default=Severity.MAJOR)
    status = models.CharField(max_length=20, choices=NCRStatus.choices, default=NCRStatus.OPEN)
    ncr = models.ForeignKey(
        NCR, null=True, blank=True, on_delete=models.SET_NULL, related_name="complaints"
    )

    class Meta:
        ordering = ["-received_on"]

    def __str__(self) -> str:
        return self.complaint_no
